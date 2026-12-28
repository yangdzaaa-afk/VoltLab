import time

import numpy as np
import pytest

from voltlab.data.units import scale_current
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName
from voltlab.reporting.paper import chart, get_bounds, limits, nice_step
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


@pytest.mark.parametrize(
    "lo,hi,step",
    [
        (0, 0.5, 0.1),
        (-0.8, 0.2, 0.2),
        (0, 1, 0.2),
        (-0.8, 0, 0.2),
        (0, 50, 10),
        (-90, 135, 50),
        (0, 400, 100),
        (-400, 400, 200),
    ],
)
def test_nice_steps(lo, hi, step):
    assert nice_step(lo, hi) == pytest.approx(step)
    a, b, _ = limits(lo, hi)
    assert a <= lo + 1e-12 and b >= hi - 1e-12


def test_units_and_export():
    cfg = {}
    y = np.array([0.0, 0.1, 0.4])
    d = scale_current(
        (
            ("Potential (V vs. RHE)", "Current (A)"),
            [("test", np.array([-0.8, -0.1, 0.2]), y, None)],
            [""],
        ),
        cfg,
    )
    assert cfg["unit"] == "mA"
    np.testing.assert_allclose(y, [0, 0.1, 0.4])
    np.testing.assert_allclose(d[1][0][2], [0, 100, 400])
    assert get_bounds(d)[1][2] == 100
    svg = chart(d, "svg", cfg)
    assert b"Current (mA)" in svg and b"<!-- 400 -->" in svg
    with pytest.raises(ValueError):
        chart(d, "svg", dict(ystep=-1))


def test_archive(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    n = TraceName("test.bin")
    n.scan = 50
    x = np.linspace(-0.4, 0.4, 800)
    y = x * 0.0001
    a._items = [(n, ("E", x, y, None))]
    opts = dict(basis="raw", ref=dict(kind="total", offset=".55"), mode="raw", area="", paper={})
    rec = a._dispatch("begin", dict(ids=[0], seconds=1, o=opts))
    a._session.thread.join(4)
    info = a._dispatch("poll", 0)
    assert info["state"] == "complete" and info["points"] == 800
    assert info["frame"][4][1] == "Current (µA)"
    _, o, state = a._dispatch("restore", rec)
    name, (_, u, v, _) = a._items[1]
    assert name.scan == 50 and state == "complete" and o["shift"] == "0.55"
    np.testing.assert_array_equal(x, u)
    np.testing.assert_array_equal(y, v)
    assert prepare(a._items[1:], o)[1][0][1][0] == pytest.approx(0.15)


def test_partial_record(tmp_path):
    f = np.geomspace(1000, 1, 500)
    s = sessions.Session([("z", ("Z", f * 2, f * 3, f))], {}, 10, tmp_path)
    s.start()
    try:
        deadline = time.monotonic() + 3
        while s.counts[0] < 4 and time.monotonic() < deadline:
            time.sleep(0.02)
        s.paused.set()
        time.sleep(0.15)
        n = s.counts[0]
        time.sleep(0.15)
        assert s.counts[0] == n
    finally:
        s.close()
    items, _, state = sessions.load(s.path)
    assert state == "stopped" and 2 <= n < 500
    np.testing.assert_array_equal(items[0][1][3], f[:n])


def test_cursor_uses_plotted_units():
    a = Api()
    a._items = [("sample", ("E", np.array([0.0, 0.5, 1.0]), np.array([0.0, 0.1, 0.4]), None))]
    *_, geom = a._dispatch("preview", dict(ids=[0], o={}))

    def normalized(val, key):
        lo, hi = geom[key]
        return (val - lo) / (hi - lo)

    result = a._dispatch("point", dict(x=normalized(0.5, "x"), y=normalized(100, "y"), w=1000, h=500))
    assert result[1:5] == [1, 2, 0.5, 100.0]


@pytest.mark.parametrize("lo,hi", [(-10.000002, 9.999999), (-9.999999, 10.000002)])
def test_roundoff_keeps_symmetric_padding_at_sweep_limits(lo, hi):
    rows = [("IMPE", np.array([lo, hi]), np.array([1.1, 1.2]), None)]
    x, _ = get_bounds((("Applied potential (mV)", "Z″ (Ω)"), rows, []))
    assert x[0] < lo < hi < x[1]
    assert x == pytest.approx((-10.6, 10.6, 5))
