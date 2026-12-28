import struct
import threading

import numpy as np
import pytest

from voltlab.analysis.impedance.model import (
    ELEMENTS,
    PRESETS,
    Circuit,
    element,
    estimate,
    evaluate,
    fit,
    grid,
    normalize,
    preset,
    selection,
)
from voltlab.formats import imp_file


def data(model, noise=0):
    f = grid()
    z = Circuit(model).solve(f)
    rng = np.random.default_rng(82)
    z += noise * (rng.normal(size=len(z)) + 1j * rng.normal(size=len(z)))
    return "Test", ("Z", z.real, -z.imag, f)


@pytest.mark.parametrize("key", PRESETS)
def test_fit_interchange(key, tmp_path):
    model = preset(key)
    c = Circuit(model)
    item = data(model)
    r = fit(item, c.update(c.p0 + 0.08), dict(starts=2))
    assert r["score"] < 1e-9
    assert np.allclose(Circuit(r["model"]).p0, c.p0, atol=1e-7)
    for ext, writer, rel in [("imp", imp_file.pack, 2e-6), ("json", imp_file.dump, 1e-14)]:
        path = tmp_path / ("test." + ext)
        path.write_bytes(writer(r["model"]))
        with np.errstate(over="raise", invalid="raise"):
            z = Circuit(imp_file.load(path)).solve(grid())
            np.testing.assert_allclose(z, c.solve(grid()), rtol=rel)


@pytest.mark.parametrize("kind", ELEMENTS)
@pytest.mark.parametrize("law", ["ideal", "chi21"])
def test_jacobian(kind, law):
    c = Circuit(dict(law=law, elements=[dict(kind=kind, a=1, b=0, name=kind)]))
    f = grid()
    z, j = c.solve(f, c.p0, True)
    for i in range(len(c.p0)):
        h = np.eye(len(c.p0))[i] * 1e-5
        numeric = (c.solve(f, c.p0 + h) - c.solve(f, c.p0 - h)) / 2e-5
        assert max(abs(numeric - j[:, i]) / abs(z)) < 5e-8


def test_bridge_unbalanced_independent_nodal_solution_and_symmetry():
    model = dict(
        elements=[
            dict(kind="R", a=a, b=b, name="X" + str(i), values=[r])
            for i, (a, b, r) in enumerate([(1, 2, 2), (1, 3, 5), (2, 0, 6), (3, 0, 2), (2, 3, 4)])
        ]
    )
    y = np.array(
        [
            [1 / 2 + 1 / 5, -1 / 2, -1 / 5],
            [-1 / 2, 1 / 2 + 1 / 6 + 1 / 4, -1 / 4],
            [-1 / 5, -1 / 4, 1 / 5 + 1 / 2 + 1 / 4],
        ]
    )
    volt = np.linalg.solve(y, [1, 0, 0])[0]
    np.testing.assert_allclose(Circuit(model).solve(grid()), volt)
    for e in model["elements"]:
        e["a"], e["b"] = e["b"], e["a"]
    np.testing.assert_allclose(Circuit(imp_file.unpack(imp_file.pack(model))).solve(grid()), volt)
    c = Circuit(model)
    z, j = c.solve(grid(), c.p0, True)
    for i in range(5):
        h = np.eye(5)[i] * 1e-6
        np.testing.assert_allclose(
            j[:, i], (c.solve(grid(), c.p0 + h) - c.solve(grid(), c.p0 - h)) / 2e-6, atol=2e-9
        )


def test_cd_tau_and_diffusion_limits():
    w = np.array([4j])
    z = element("CD", w, [0.4, 0.66, 0.3])[0]
    alt = element("CD", w, [0.4, 0.66, 0.3], "chi21")[0]
    np.testing.assert_allclose(z, 0.4 / (1 + 1.2j) ** 0.66)
    np.testing.assert_allclose(alt, 0.13151340186595917 - 0.08582518249750137j)
    w = np.array([1e-9j, 1e6j])
    with np.errstate(over="raise"):
        opened = element("OFD", w, [0.1, 1])[0]
        closed = element("FD", w, [0.1, 1])[0]
        np.testing.assert_allclose(opened[0], 10, atol=1e-7)
        assert closed[0].imag < -1e9
        np.testing.assert_allclose(opened[1], closed[1])


def test_lock_selection_and_rank():
    m = normalize(preset())
    m["elements"][0]["fixed"] = [True]
    x = data(m, noise=0.2)
    opts = dict(weight="unit", starts=2, low=0.1, high=2e4, skip="5, 7-9")
    r = fit(x, m, opts)
    assert r["model"]["elements"][0]["values"] == [8]
    for view in ["nyquist", "bode", "phase", "relative", "residual"]:
        labels, rows, notes = evaluate([x], dict(opts, model=r["model"], view=view, fitted=True))
        d = rows.details[0]
        assert 0 < d["n"] < d["total"] and d["rank"] == 2
        assert d["parameters"][0]["se"] is None and d["parameters"][1]["se"] > 0
        assert len(rows) == len(rows.styles)
    np.testing.assert_array_equal(
        selection(np.arange(1, 10), dict(skip="1,3-5,7")), [0, 1, 0, 0, 0, 1, 0, 1, 1]
    )
    bad = preset()
    bad["elements"][-1]["kind"] = "R"
    bad["elements"][-1]["values"] = [50]
    _, rows, _ = evaluate([x], dict(model=bad, fitted=True))
    assert rows.details[0]["rank"] < 3 and rows.details[0]["warning"]
    assert all(p["se"] is None for p in rows.details[0]["parameters"])


def test_cancel_and_invalid_fit():
    item = data(preset())
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        fit(item, preset(), cancel=cancel)
    for opt in [
        dict(skip="1-85"),
        dict(skip="86"),
        dict(skip="1-0"),
        dict(weight="bad"),
        dict(low=0),
        dict(starts=999),
        dict(high=-1),
    ]:
        with pytest.raises(ValueError):
            fit(item, preset(), opt)
    for prop, v in [
        ("a", 2),
        ("b", 1),
        ("a", 95),
        ("kind", "autopilot"),
        ("values", [-1]),
        ("values", [float("nan")]),
    ]:
        m = preset()
        m["elements"][0][prop] = v
        with pytest.raises(ValueError):
            Circuit(m)
    m = preset()
    m["elements"].append(dict(name="xx", a=2, b=4, kind="L"))
    with pytest.raises(ValueError, match="悬空"):
        Circuit(m)


def test_bad_wire_headers_and_legacy():
    m = preset("one")
    m["elements"][0]["fixed"] = [True]
    raw = imp_file.pack(m)
    n = struct.unpack_from("<i", raw, 11)[0]
    start = 15 + n * 180
    assert raw[:11] == b"CHI_imp_sim" and n == 2 and len(raw) == start + 4 + 3 * 276
    for change in [
        b"",
        raw[:-1],
        raw + b"x",
        raw[:15] + bytes(16) + raw[31:],
        raw[:start] + struct.pack("<i", 2003) + raw[start + 4 :],
        raw[: start + 4 + 192] + bytes(8) + raw[start + 4 + 200 :],
    ]:
        with pytest.raises(ValueError):
            imp_file.unpack(change)
    old = raw[:start] + struct.pack("<i", 3)
    for i in range(3):
        rec = raw[start + 4 + i * 276 : start + 4 + (i + 1) * 276]
        old += rec[:10] + b"T" + rec[11:24] + rec[28:36] + bytes(16) + rec[108:]
    part = imp_file.unpack(old)["elements"][0]
    assert part["name"] == "R1" and part["fixed"] == [True] and part["values"] == [100.0]


def test_fit_matches_only_exact_input(tmp_path):
    import io

    import openpyxl

    from voltlab.desktop.app import Api
    from voltlab.reporting.preview import frame
    from voltlab.reporting.workbook import book
    from voltlab.workflow import sessions
    from voltlab.workflow.pipeline import prepare

    api = Api()
    source = data(preset(), 0.01)
    api._add([source])
    config = dict(model=estimate(source), weight="modulus", skip="3", view="nyquist")
    assert api.call("eisStart", dict(id=0, circuit=config))["ok"]
    api._eis.job.thread.join(5)
    answer = api.call("eisPoll", {})["value"]
    assert not answer["active"] and not answer["error"]
    config.update(answer["result"])
    o = dict(mode="circuit", circuit=config)
    result = prepare([source], o)
    assert result[1].fitted
    assert frame(result, o)[-1]["fitted"]
    filename = sessions.Session([source], o, 1, folder=tmp_path).save_analysis()
    items, recovered, _ = sessions.load(tmp_path / filename)
    assert prepare(items, recovered)[1].fitted
    for key, value in [("skip", "4"), ("high", 500), ("weight", "unit"), ("model", preset())]:
        alt = prepare(items, dict(mode="circuit", circuit=dict(config, **{key: value})))
        assert not alt[1].fitted and all(p["se"] is None for p in alt[1].details[0]["parameters"])
    assert not prepare([source, source], o)[1].fitted
    assert not prepare([data(preset())], o)[1].fitted
    f = io.BytesIO(book(result, [source], o))
    sheets = openpyxl.load_workbook(f, read_only=True)
    assert sheets["阻抗残差1"]["C5"].value is False
    assert sheets["电路参数"]["M2"].value == "已拟合"
    assert sheets["电路参数"]["L2"].value > 0
    sheets.close()


def test_simulator_and_sign():
    from voltlab.desktop.app import Api
    from voltlab.workflow.pipeline import prepare

    a = Api()
    o = dict(model=preset(), grid=dict(high=1e5, low=0.01, density=10))
    assert a.call("eisGenerate", o)["ok"]
    assert "模拟" in a._items[0][0].metadata["数据来源"]
    _, (_, x, y, f) = a._items[0]
    assert len(f) == 71
    old = prepare(a._items, dict(mode="phase"))
    neg = prepare(a._items, dict(mode="negative"))
    plot = prepare(a._items, dict(mode="circuit", circuit=dict(model=preset(), view="phase")))
    np.testing.assert_allclose(old[1][0][2], -neg[1][0][2])
    np.testing.assert_allclose(neg[1][0][2], plot[1][0][2])
    assert neg[0][1] == "−Phase angle (°)"


def test_safe_cancel():
    from voltlab.analysis.fitting import FitJob

    def worker(*, notify, cancel):
        notify({"count": 1})
        cancel.wait(1)
        return {"discard": True}

    job = FitJob(worker)
    job.status(True)
    job.thread.join(2)
    snapshot = job.status()
    assert snapshot["cancelled"] and not snapshot["active"] and not snapshot["result"]
