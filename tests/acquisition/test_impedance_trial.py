"""Exercise editable impedance programs, archived windows and their sign conventions."""

import json
from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_sweep_trial import receive
from tests.experiments.test_station import setup_row
from voltlab.acquisition import framing
from voltlab.acquisition.decoders import window_review
from voltlab.acquisition.decoders.fft_adc import twiddles
from voltlab.acquisition.rx_capture import read
from voltlab.analysis.core import extrema_text
from voltlab.data import TraceName
from voltlab.data.impedance_program import biases, legacy_biases
from voltlab.desktop.controllers.trials import create
from voltlab.experiments.station import program, rebase
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def source(key, **fields):
    row = setup_row(key)
    row["fields"].update(fields)
    return create("impedance", row)


@pytest.mark.parametrize(
    ("key", "count", "kind"), [("eis", 61, "Z"), ("impe", 501, "ZE"), ("impt", 30, "ZT")]
)
def test_trials_and_partial_archive(tmp_path, key, count, kind):
    z = source(key)
    assert z.planned == count
    raw = dict(z.design, basis="raw", fields=rebase(z.design, "raw"))
    assert create("impedance", raw).data == z.data
    full = receive(z)
    some = receive(z, True)
    opts = dict(currentSign="record", basis="raw", ref=z.design["ref"], mode="raw")
    assert len(full) == (1 if key == "eis" else 3)
    for (label, data), (name, part) in zip(full, some, strict=True):
        n = len(part[1])
        assert data[0] == kind and len(label.frames) == count
        assert name.frames == label.frames[:n] and all(len(v) == 6144 for v in name.frames)
        assert name.metadata["有效点数"] == n
        for k, v in name.source.items():
            np.testing.assert_array_equal(v, label.source[k][:n])
        assert max(label.source["复阻抗相对偏差 / %"]) < 0.0001
    session = sessions.Session(some, opts, 1, tmp_path)
    session.save_analysis()
    result, options, state = sessions.load(session.path)
    assert state == "complete"
    for item, old in zip(result, some, strict=True):
        name, (_, x, y, _) = item
        assert name.frames == old[0].frames
        re, im = window_review.review(item)
        assert np.all(im < 0)
        if key == "eis":
            np.testing.assert_array_equal(re, x)
            np.testing.assert_array_equal(im, -y)
        elif key == "impe":
            plot = prepare([item], options)[1][0]
            np.testing.assert_allclose(plot[1], program(z.design)["y"][: len(x)], atol=1e-9)
    export = book(prepare(result[:1], options), result[:1], options)
    wb = load_workbook(BytesIO(export), read_only=True, data_only=True)
    rows = list(wb["阻抗复算1"].values)
    assert len(rows) == n + 2 and "逐窗复算一致" in rows[0]
    assert rows[-1][rows[1].index("复算虚部 / Ω")] == pytest.approx(im[-1])
    if key == "impe":
        assert rows[2][rows[1].index("偏置 / V vs. RHE（原方案）")] == pytest.approx(0.2)
    wb.close()


@pytest.mark.parametrize("down", [True, False])
@pytest.mark.parametrize(
    ("step", "n", "n21"),
    [(2, 11, 11), (3, 7, 7), (3.34, 6, 7), (4.01, 5, 6), (6.69, 3, 4), (10.04, 2, 3), (20, 2, 2)],
)
def test_bias_step_is_never_shortened(step, down, n, n21):
    start = 0.01 if down else -0.01
    x = biases(start, -start, step / 1000)
    assert len(legacy_biases(start, -start, step / 1000)) == n21 and len(x) == n
    z = source("impe", ei=start, ef=-start, si=step)
    plan = program(z.design)
    assert z.planned == plan["samples"] == n
    assert any("0.1 mV" in s for s in plan["notes"]) == (n != n21)
    np.testing.assert_allclose(plan["y"], x, atol=1e-12)
    np.testing.assert_allclose(abs(np.diff(x)), step / 1000)
    assert max(abs(x)) <= 0.01000000001


def test_low_frequency_and_time_budget():
    z = source("impt", freq=0.2, zdt=2, zcycles=2, duration=69)
    assert z.design["fields"]["zdt"] == 2 and z.planned == 6
    assert any("10 s" in s for s in program(z.design)["warnings"])
    name, (_, x, y, _) = receive(z)[0]
    np.testing.assert_array_equal(x, [10, 20, 30, 40, 50, 60])
    assert np.all(name.source["目标频点"] == 2)
    assert np.all(np.diff(y) < 0)
    with pytest.raises(ValueError, match="完整的阻抗窗"):
        source("impt", freq=0.01, zdt=2, zcycles=2, duration=69)
    with pytest.raises(ValueError, match="10000"):
        source("impt", zdt=1, duration=10001)
    z = source("impt", freq=10, zdt=1, zcycles=3, duration=10)
    assert z.planned == 10 and np.all(receive(z)[0][0].source["目标频点"] == 1)


@pytest.mark.parametrize("mode", ["ft", "single", "galv"])
def test_frequency_model_bins_mode_and_correction(mode):
    z = source(
        "eis",
        impedance=mode,
        auto="on",
        avgHigh=4,
        avgLow=256,
        high=1e6,
        low=1e-5,
        ppd=2,
        bias="on",
        n1=5,
        n2=4,
        n3=3,
        n4=2,
        n5=1,
    )
    name, (_, x, y, f) = receive(z)[0]
    s = name.source
    assert np.all(np.diff(f) < 0) and f[0] == 1e6 and f[-1] == 1e-5
    assert s["目标频点"][0] == (128 if mode == "ft" else 40)
    assert s["目标频点"][-1] == 1 and s["目标频点"][-3] == 2
    assert s["目标频点"][10] == 256
    assert s["幅值修正系数"][0] > 0 and s["幅值修正系数"][-1] == 0
    np.testing.assert_allclose(
        x - 1j * y, (12 + 180 / (1 + 2j * np.pi * f * 180 * 80e-6)) * (1 + s["幅值修正系数"]), rtol=1e-5
    )
    np.testing.assert_array_equal(s["模型直流背景 / A"], s["模型直流补偿 / A"])
    if mode == "galv":
        np.testing.assert_allclose(s["模型交流电流峰值 / A"][f > 100], 0.005 / 192)
    else:
        np.testing.assert_allclose(s["模型交流电压峰值 / V"], 0.005)


def test_high_resolution_descriptor_preserves_manual_range():
    v = 0.0001234567890123
    z = source("eis", high=2e6, low=1e-5, ppd=100, sens=v)
    assert len(z.descriptor) < 65536 and z.planned == 1132
    stream = BytesIO(z.descriptor)
    spec, _, _ = framing.descriptor(stream)
    assert spec.settings[-1][3] == v and spec.settings[-1][0] == 1e-5
    stream.seek(len(framing.MAGIC))
    bad = json.loads(framing.frame(stream, 65536))
    bad["channel"]["settings"]["columns"][0].pop()
    with pytest.raises(ValueError, match="逐窗条件"):
        framing.descriptor(BytesIO(framing.MAGIC + framing.pack(json.dumps(bad).encode())))


@pytest.mark.parametrize(
    ("key", "opts"),
    [
        ("impt", dict(time_step=True)),
        ("impt", dict(time_step=0)),
        ("impe", dict(bias=[-1, 0])),
        ("impe", dict(bias=[-1, 0, 0.05])),
        ("impe", dict(bias=[-1, 0, False])),
    ],
)
def test_bad_axes(key, opts):
    z = source(key)
    spec, _, _ = framing.descriptor(BytesIO(z.data))
    with pytest.raises(ValueError):
        framing.coordinates(spec, opts)


def test_adc_range_and_background():
    with pytest.raises(ValueError, match="超量程"):
        source("eis", amp=700, sens=1e-6)
    with pytest.raises(ValueError, match="交流电流过小"):
        source("impt", amp=0.1, sens=0.1)
    for key in ("eis", "impe", "impt"):
        z = source(key, amp=500, auto="on")
        label = receive(z)[0][0]
        assert max(label.source["最大电流通道电压 / V"]) < 10
    name = receive(source("impt", amp=0.1, bias="range", auto="on"))[0][0]
    assert name.source["模型直流补偿 / A"][0] != 0


def test_split_frame_breaks_across_partial_current_and_voltage():
    z = source("eis")
    data = z.data
    fp = BytesIO(data)
    spec, _, _ = framing.descriptor(fp)
    pair = b"".join(framing.frame(fp, framing.CAP) for _ in range(4))
    # Three complete windows, one truncated voltage channel, no invented end point.
    cuts = (0, 13, spec.size // 2 + 5, 3 * spec.size + 17, len(pair) - 1)
    chunks = b"".join(framing.pack(pair[i:j]) for i, j in zip(cuts, cuts[1:]))
    item = read(BytesIO(z.descriptor + chunks), "切分", TraceName)[0]
    name, _ = item
    assert len(name.frames) == 3 and b"".join(name.frames) == pair[: spec.size * 3]
    assert window_review.review(item).shape == (2, 3)
    name.frames = (name.frames[1], *name.frames[1:])
    with pytest.raises(ValueError, match="复算结果"):
        window_review.review(item)


def test_close_extrema_and_extended_twiddle():
    assert extrema_text(1.0, 2.0) == ("1", "2")
    assert extrema_text(1.0, 1.0) == ("1", "1")
    a, b = extrema_text(142.60054, 142.60091)
    assert a != b
    # One rounded binary64 pair from the 21.02 x87 rotation sequence.
    _, stages = twiddles(1024)
    assert stages[-1][1][0] == 1 and stages[-1][2][0] == 0
    z = source(
        "eis", high=2e6, low=1e-5, ppd=2, avgHigh=1.3, avgLow=21, n1=4, n2=5, n3=3, n4=2, auto="on"
    )
    assert receive(z)[0][0].source["电压虚分量"][17] == 5.817152093356981e-09
