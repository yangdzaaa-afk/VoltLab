"""Statistics use only a synchronized ECN block and its visible, committed prefix."""

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from tests.formats.test_recovery import raw as tmp_raw
from voltlab.acquisition.checks import noise as m
from voltlab.acquisition.framing import header, pack
from voltlab.acquisition.source import Source
from voltlab.data import TraceName, noise
from voltlab.formats.dataio import binary_bundle, bundle
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import portion, prepare
from voltlab.workflow.streaming import Stream

from .test_streaming import append, wait


def traces(i, u, other_x=None, flags=None):
    t = np.arange(len(i), dtype=float)
    items = []
    for k, val in (("t", i), ("U", u)):
        name = TraceName(k)
        name.technique = "ECN"
        name.metadata = {}
        name.source = {"溢出标志": np.array(flags)} if flags is not None else {}
        items.append(
            (name, (k, t if k == "t" or other_x is None else other_x, np.asarray(val, dtype=float), None))
        )
    return noise.pair(items)


def test_exact_and_detrended():
    t = np.arange(7, dtype=float)
    i = np.array([3, 1, 4, 1, 5, 9, 2]) * 1e-9
    u = i * 780 + 4e-4 * t - 0.03
    items = traces(i, u)
    report = prepare(items[:1], dict(mode="raw", area="2")).noise
    assert report == prepare(items[1:], dict(mode="raw")).noise
    assert report["paired"] and report["n"] == 7
    assert report["ratio"] == pytest.approx(np.std(u, ddof=1) / np.std(i, ddof=1))
    assert report["detrendedRatio"] == pytest.approx(780)
    assert report["series"]["i"]["mean"] == pytest.approx(i.mean(), abs=1e-22)
    assert report["series"]["u"]["span"] == pytest.approx(np.ptp(u))
    assert noise.statistics(items) is None
    np.testing.assert_array_equal(items[0][1][2], i)
    np.testing.assert_array_equal(items[1][1][2], u)


def test_no_pair_across_axes_or_invalid_intervals():
    items = traces([1, 2, 3], [3, 2, 1], [1, 2, 3])
    assert not noise.statistics(items[:1])["paired"]
    assert noise.statistics(items[:1])["ratio"] is None
    items = traces([1, 1, 1], [2, 3, 2])
    report = noise.statistics(items[:1])
    assert report["ratio"] is None and report["detrendedRatio"] is None
    assert noise.statistics(traces([1, 2, 3], [2, 3, 2])[:1])["detrendedRatio"] is None
    assert noise.statistics(traces([1, 2], [2, 3])[:1])["detrendedRatio"] is None
    items[0][1][1][1] = 0
    assert "递增" in noise.statistics(items[:1])["issue"]
    items = traces([1, 2, 3, 4], [2, 4, 6, 800], flags=[0, 0, 0, 1])
    assert "溢出" in noise.statistics(items[:1])["issue"]
    assert noise.statistics(portion(items[:1], 75))["ratio"] == 2


def test_single_block_import(tmp_path):
    a = binary_bundle("n.bin", raw_record("ECN", 15, mode=2, cols=2, explicit=True))
    tmp = tmp_path / "n.tmp"
    tmp.write_bytes(tmp_raw("ECN", arr=[[1, 2, 3], [4, 5, 6]]))
    b = bundle(tmp, noise="IV")
    path = tmp_path / "m.txt"
    path.write_text(
        "Electrochemical Noise Measurement\nTime/s, Current/A, Voltage/V\n0,1,2\n1,2,4\n2,3,6\n",
        encoding="utf8",
    )
    c = bundle(path)
    for pair in (a, b, c):
        assert len(pair) == 2
        assert pair[0][0].metadata["ECN 同步"] == noise.PAIRED
        np.testing.assert_array_equal(pair[0][0].source[noise.VOLTAGE], pair[1][1][2])
        np.testing.assert_array_equal(pair[1][0].source[noise.CURRENT], pair[0][1][2])
    assert noise.statistics(c[1:])["ratio"] == 2


def test_live_both_channels_and_bookmark(tmp_path):
    p = m.build(
        "IU",
        1,
        10,
        first=dict(channel=1, span=10, zero=0, gain=1),
        second=dict(channel=2, span=10, zero=0, gain=1),
        reference=[32768 * 50000],
    )

    def row(i):
        return b"".join(
            ((32768 + k) * p.spec.divider).to_bytes(5, "little") for k in (i, 2 * i if i < 4 else 19 * i)
        )

    path = tmp_path / "n.vlrx"
    path.write_bytes(header(p.spec, {}, "external") + pack(b"".join(row(i) for i in range(4))))
    run = Stream(Source(path), dict(mode="raw"), follow=True, folder=tmp_path)
    run.start()
    try:
        wait(run, lambda s: s["points"] == 4)
        assert run.can_switch(0, 1) and not run.can_switch(0, True)
        with pytest.raises(ValueError, match="量纲"):
            run.change(dict(mode="autopeak"), channel=1)
        seq = run.change(dict(mode="raw"), "稳定段", channel=1)
        wait(run, lambda s: s["saved"] == seq)
        selected, _ = run.snapshot()
        assert selected[0][1][0] == "U"
        reference = prepare(selected, dict(mode="raw")).noise
        assert reference["n"] == 4
        append(path, pack(b"".join(row(i) for i in range(4, 10))))
        wait(run, lambda s: s["state"] == "complete")
    finally:
        run.close()
    data, opts, state = sessions.load(run.path, seq, True)
    assert state == "bookmark" and opts["capture"]["channel"] == 1
    assert noise.statistics(data[:1]) == noise.statistics(data[1:]) == reference
    full, opts, state = sessions.load(run.path)
    assert state == "complete"
    assert noise.statistics(full[1:])["ratio"] != reference["ratio"]
    assert len(data[0][0].source[noise.VOLTAGE]) == 4


def test_window_excludes_future_overflow_and_interpolated_edges():
    items = traces([120, 1, 2, 3, -200], [2, 2, 4, 6, 3], flags=[0, 0, 0, 0, 1])
    data = prepare(items[:1], dict(mode="window", fromX="0.5", toX="3.9"))
    assert data.noise["ratio"] == 2 and data.noise["n"] == 3
    assert "区间电量 / C" not in data[1].metrics[0][1]
    assert "不足" in prepare(items[:1], dict(mode="window", fromX="0.5", toX="1.5")).noise["issue"]
    assert "溢出" in prepare(items[:1], dict(mode="raw")).noise["issue"]
