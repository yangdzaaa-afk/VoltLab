"""Exercise packaged readers, numerical analysis and renderers without a window or hardware."""

import io

import numpy as np

from voltlab.analysis.impedance import studio as eis_studio
from voltlab.analysis.quantitation import studio as quant_studio
from voltlab.analysis.simulation import studio as cv_studio
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def check_renderers():
    # Exercise dynamic backends inside the frozen executable without a GUI.
    from voltlab.acquisition.rx_capture import demo, impedance_demo, pulse_demo, read
    from voltlab.formats.dataio import TraceName

    if len(read(io.BytesIO(demo(True)), "check", TraceName)[0][1][1]) != 750:
        raise RuntimeError("Partial packet")
    if len(read(io.BytesIO(pulse_demo()), "check", TraceName)) != 3:
        raise RuntimeError("Pulse components")
    name, (kind, real, neg, f) = read(io.BytesIO(impedance_demo()), "check", TraceName)[0]
    expected = 12 + 180 / (1 + 2j * np.pi * f * 180 * 8.0e-5)
    if kind != "Z" or len(f) != 51 or not np.allclose(real - 1j * neg, expected, rtol=3e-7):
        raise RuntimeError("Impedance windows")
    x = np.array([0.0, 0.1, 0.2])
    items = [("sample", ("E", x, x * 0.01, None))]
    o = dict(mode="raw", basis="raw", ref={"kind": "total", "offset": ".4"})
    result = prepare(items, o)
    for fmt, marker in [("svg", b"<svg"), ("png", b"PNG"), ("pdf", b"%PDF")]:
        if marker not in chart(result, fmt)[:1024]:
            raise RuntimeError(fmt)
    items = [("peak", ("E", x, np.array([0.0, 0.001, 0.0]), None))]
    o = dict(mode="window", fromX=0, toX=0.2)
    measured = prepare(items, o)
    if not measured[1].metrics or not frame(measured, {})[0]:
        raise RuntimeError("Peak measurement")
    xx = np.arange(600) * 0.001
    yy = -1e-5 * np.exp(-(((xx - 0.29) / 0.035) ** 2))
    auto = prepare([("test", ("E", xx, yy, None))], dict(mode="autopeak", peakShape="gaussian"))
    if len(auto[1].metrics) != 1 or not frame(auto, {})[0]:
        raise RuntimeError("Auto peak")
    cy = 1e-7 * (10 ** ((xx - 0.3) * 8) - 10 ** ((0.3 - xx) * 7))
    special = prepare(
        [("test", ("E", xx, cy, None))], dict(mode="special", graphKind="rp", graphWidth=80)
    )
    if not frame(special, {})[-1]["special"]["resistance"]:
        raise RuntimeError("Polarization resistance")
    corr = prepare([("test", ("E", xx, cy, None))], dict(mode="corrosion", corrStyle="fit"))
    if not frame(corr, {})[-1]["corrosion"][0]["icorr"]:
        raise RuntimeError("Corrosion fit")
    model = cv_studio.preset("E")
    cv = cv_studio.evaluate(dict(settings=model), [])
    if not frame(cv_studio.graph(cv, dict(view="profile"), 0.1), {})[0]:
        raise RuntimeError("CV model")
    sheet = quant_studio.compute(
        dict(method="addition", rule="chi21", rows=[dict(x=i, y=i + 2) for i in range(4)])
    )
    if abs(sheet[1].stats["value"] - 2) > 1e-5 or not frame(sheet, {})[0]:
        raise RuntimeError("Standard addition")
    circuit = eis_studio.impedance.preset("rqw")
    simulated = eis_studio.simulate(circuit, {})
    fit = eis_studio.solve(simulated, dict(model=circuit), None, None)
    fitted = eis_studio.evaluate([simulated], fit)
    if not fitted[1].fitted or not frame(fitted, {})[0]:
        raise RuntimeError("Impedance circuit")
    if not book(measured, items, o).startswith(b"PK"):
        raise RuntimeError("Excel")
