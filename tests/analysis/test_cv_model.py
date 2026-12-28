import copy
import io
import json
import threading

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.simulation.chemistry import PRESETS, F, Network, mechanism, parse, preset, validate
from voltlab.analysis.simulation.fit import fit, measured, selection, signature
from voltlab.analysis.simulation.model import simulate
from voltlab.analysis.simulation.results import evaluate, graph, trace
from voltlab.formats.cv_file import pack, unpack
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book


@pytest.mark.parametrize("key", list(PRESETS))
def test_reaction_library(key):
    source = preset(key)
    restored = unpack(pack(source))
    assert [s["eq"] for s in restored["steps"]] == [s["eq"] for s in source["steps"]]
    assert len(source["species"]) == len(restored["species"])
    q = simulate(restored)
    assert np.isfinite(q["i"]).all()
    assert q["t"][-1] == pytest.approx(12.0, rel=1e-5)
    assert np.min(q["profiles"]) >= -1e-12


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "A+e=A",
        "A+B+C=D",
        "A=B",
        "A+e+e=B",
        "A+A=B+A",
        "AB+e=C",
        "A+e=B\nB=Z=R",
        "A-e=Z\nX+Y=C+D\nL+M=N+O",
        "X+e=Y\n" * 12,
        "A+e=B\nA+D=E",
        "import numpy",
    ],
)
def test_parser(bad):
    with pytest.raises(ValueError):
        parse(bad)


def test_oxidation_normalization():
    q, n = parse(" a - e = b ; c + c = D ")
    assert q[0]["left"] == "B" and q[0]["right"] == "A" and n == list("ABCD")
    o = preset()
    o.update(mechanism("B-e=A"))
    for x in o["species"]:
        x["c"] = 0.001 if x["name"] == "A" else 0.0
    np.testing.assert_allclose(simulate(o)["i"], simulate(preset())["i"], atol=2.0e-14)


@pytest.mark.parametrize("surface", [False, True])
@pytest.mark.parametrize("rate", [0.02, 0.1, 2.0])
def test_reversible_limit(rate, surface):
    o = preset("E", "surface" if surface else "diffusion")
    o.update(grid="fine", equilibrium=True, rate=rate)
    o["steps"][0]["k"] = 1e6
    q = simulate(o)
    assert max(q["i"]) / q["factor"] == pytest.approx(0.25 if surface else 0.4463, rel=0.0002)
    assert q["e"][np.argmax(q["i"])] == pytest.approx(0 if surface else -0.0285, abs=0.0015)
    assert q["t"][-1] == pytest.approx(1.2 / rate)
    np.testing.assert_allclose(q["profiles"].sum(axis=2), sum(q["initial"]), rtol=1.0e-7)


def test_resistance_and_charge():
    o = preset()
    o.update(cdl=10.0, ru=550.0)
    q = simulate(o)
    np.testing.assert_allclose(q["u"] - q["e"], q["i"] * 550.0, atol=1.0e-10)
    o.update(ru=0.0)
    x = simulate(o)
    np.testing.assert_allclose(x["cap"][:600], 1.0e-6)
    np.testing.assert_allclose(x["cap"][600:], -1.0e-6)
    y = simulate(dict(o, sign="anodic"))
    np.testing.assert_allclose(x["far"], -y["far"])
    np.testing.assert_allclose(x["i"], -y["i"])


def test_total_concentration_and_charge():
    o = preset("E")
    o["species"][1]["d"] = 2.0e-5
    q = simulate(o)
    total = q["profiles"].sum(axis=2) @ q["widths"]
    np.testing.assert_allclose(total, total[0], rtol=2.0e-8)
    s = preset("E", "surface")
    s.update(equilibrium=True, segments=1, grid="fine", step=0.0005)
    s["steps"][0]["k"] = 1e5
    q = simulate(s)
    observed = np.trapezoid(q["i"], q["t"])
    assert observed == pytest.approx(F * s["area"] * 1.0e-10, rel=0.0001)


def test_chemical_stoichiometry():
    o = preset("EC₂")
    q = simulate(o)
    weights = np.array([1.0, 1.0, 2.0])
    balance = (q["profiles"] @ weights) @ q["widths"]
    np.testing.assert_allclose(balance, balance[0], rtol=1.0e-8)
    with pytest.raises(ValueError, match="表面位点"):
        simulate(preset("EC₂", "surface"))


def test_equilibrium_detects_inconsistent_cycle():
    o = preset("Square")
    o["resolve"] = False
    with pytest.raises(ValueError, match="矛盾"):
        Network(o)
    o["resolve"] = True
    network = Network(o)
    assert len(network.derived) == 2
    c = network.at_equilibrium(0.1)
    assert sum(c) == pytest.approx(0.001)
    for a, b, k, p, j in network.mass:
        assert k * np.prod(c[list(a)]) == pytest.approx(p * np.prod(c[list(b)]), rel=1e-6)
    for a, b, _, e0, _, _ in network.et:
        assert c[b] / c[a] == pytest.approx(np.exp(network.f * (e0 - 0.1)))
    with pytest.raises(ValueError, match="单向"):
        Network(preset("EC′")).at_equilibrium(0.1)


def test_kinetics_recovery_and_traceability():
    o = preset()
    o.update(step=0.003, cdl=2.7)
    o["steps"][0].update(k=0.015, p=0.044, alpha=0.46)
    q = simulate(o)
    items = [trace(q)]
    data = measured(items, 0.44)
    guess = copy.deepcopy(o)
    guess["steps"][0].update(k=0.022, p=0.018, alpha=0.52)
    guess["cdl"] = 1.0
    guess["fit"].update(vary=["r0.k", "r0.p", "r0.alpha", "cdl"], skip=3, low=-0.14, high=0.19)
    stats = fit(guess, data)
    assert stats["rank"] == 4 and stats["converged"]
    assert stats["error"] < 1.0e-13
    np.testing.assert_allclose(
        [v["estimate"] for v in stats["parameters"]], [0.015, 0.044, 0.46, 2.7], rtol=1.0e-5
    )
    assert stats["match"] == signature(stats["settings"], data)
    changed = copy.deepcopy(stats["settings"])
    changed["cdl"] += 1
    assert signature(changed, data) != stats["match"]
    out = evaluate(dict(stats=stats, settings=stats["settings"]), data)
    assert out["stats"]
    new = evaluate(dict(settings=changed, stats=stats), data)
    assert new["stats"] is None
    for view in ["current", "profile", "surface", "residual", "potential", "components"]:
        result = graph(out, dict(view=view, sample=10), 0.44)
        json.dumps(frame(result, {}), allow_nan=False)
    wb = load_workbook(io.BytesIO(book(result, items, {})), read_only=True)
    assert {"CV 模型", "CV 数值1", "CV 剖面1", "原始1"} <= set(wb.sheetnames)
    wb.close()


def test_multirate():
    o = preset()
    o.update(step=0.004)
    data = measured([trace(simulate(dict(o, rate=v))) for v in [0.1, 0.5]], 0)
    guess = copy.deepcopy(o)
    guess["steps"][0].update(k=0.035, p=0.004)
    stats = fit(guess, data)
    assert stats["converged"] and stats["rmse"] < 1e-11
    assert stats["n"] == 600
    with pytest.raises(ValueError, match="多扫速"):
        measured([trace(simulate(o))] * 2, 0, override=0.005)
    with pytest.raises(ValueError):
        selection(data, dict(low=-10, high=-8))


def test_interrupt_and_threshold():
    cfg = preset()
    flag = threading.Event()
    flag.set()
    with pytest.raises(InterruptedError):
        simulate(cfg, cancel=flag)
    data = measured([trace(simulate(cfg))], 0)
    cfg["fit"]["target"] = 1e-10
    out = fit(cfg, data)
    assert out["calls"] == 1 and out["rank"] is None
    cfg["fit"]["bounds"] = {"r0.k": [1.0, 2.0]}
    with pytest.raises(ValueError):
        fit(cfg, data)


def test_file_validation():
    raw = bytearray(pack(preset()))
    with pytest.raises(ValueError):
        unpack(raw[:-1])
    raw[12:14] = b"\x00\x01"
    assert unpack(raw)["legacy"]["delay"] == 256
    raw[8] = 60
    with pytest.raises(ValueError):
        unpack(raw)
    with pytest.raises(ValueError):
        validate(dict(preset(), fit=[]))
    with pytest.raises(ValueError, match="重合"):
        simulate(preset(), [0.3, 0.3, 0.31], 0.1)
