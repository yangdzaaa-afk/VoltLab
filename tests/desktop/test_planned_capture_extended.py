"""The editor's next bounded acquisition methods exercise actual receive/storage.

Only the USB-facing driver is simulated. No devices, custom frames, real
sample runs or acceptance of outside the previously checked profiles.
"""

from struct import pack
from threading import Event

import numpy as np
import pytest

from tests.acquisition.test_sensitivity import record
from tests.desktop.test_planned_capture import call
from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import dummy, we1_check
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, planned_capture
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions

CASES = {
    "dpv": dict(ei="-0.015", ef="0.015", si="1", amp="5", width="0.05", sample="0.0167", period="0.2"),
    "npv": dict(ei="0.015", ef="-0.015", si="1", width="0.05", sample="0.0167", period="0.2"),
    "dnpv": dict(
        ei="-0.015",
        ef="0.015",
        si="1",
        amp="5",
        width1="0.05",
        width2="0.05",
        sample="0.0167",
        period="0.2",
    ),
    "swv": dict(ei="-0.015", ef="0.015", si="1", amp="5", freq="5"),
    "acv": dict(ei="-0.02", ef="0.02", si="2", amp="5", freq="25", period="0.2"),
    "shacv": dict(ei="0.01", ef="-0.01", si="2", amp="5", freq="50", period="0.2"),
    "dpa": dict(
        ei="0", clean="0", cleanT="0.05", e1="0.01", t1="0.05", e2="-0.01", t2="0.05", repeat="10"
    ),
    "ddpa": dict(
        ei="0",
        clean="0",
        cleanT="0.05",
        e1="0.01",
        t1="0.05",
        e2="-0.01",
        t2="0.05",
        clean2="0",
        cleanT2="0.05",
        e3="-0.01",
        t3="0.05",
        e4="0.01",
        t4="0.05",
        repeat="10",
    ),
    "tpa": dict(
        ei="0",
        e1="0",
        t1="0.05",
        e2="-0.01",
        t2="0.05",
        e3="0.01",
        t3="0.05",
        incr="0",
        ef="0.01",
        repeat="10",
    ),
    "ipad": dict(
        ei="0.005",
        t1="0.054",
        peak="-0.01",
        forward="0.15",
        ret="0",
        backward="0.184",
        stay="0.005",
        stayT="0.137",
        ox="0.01",
        oxT="0.068",
        red="-0.01",
        redT="0.099",
        repeat="6",
    ),
    "ssf": dict(ei="0", sequence="-0.01:0.01:20:0.005:0.15,0.01:-0.006:10:0:0.2", si="4", dt="0.05"),
    "ftacv": dict(ei="0", ef="0.012", segments="1", amp="5", freq="5", total="8192", points="128"),
    "cpcr": dict(current="0", final="-0.01", rate="0.005", el="-0.05", eh="0.05", dt="0.02"),
    "istep": dict(
        currents="0.01:0.5,-0.01:0.5,0:0.5",
        cycles="1",
        el="-0.05",
        eh="0.05",
        dt="0.02",
        controlRange="shared",
    ),
    "hmv": dict(ei="0", ef="0.012", si="1", rpm="0", modfreq="2", modulation="0", cycles="1"),
}


def plan(method):
    f = {key: FIELDS[key][1] for key in METHODS[method][1]}
    f.update({"qt": "0"} if "qt" in f else {})
    f.update(CASES[method])
    return dict(tech=method, name="checked plan", basis="raw", fields=f, ref={})


def setup(monkeypatch, tmp_path, port):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: [port])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    return Api()


def words(checked, spec, n):
    method = checked.method
    if method in dummy.pulses.PERIODS:
        return [
            b"".join(
                ((32768 + 5 * i - 120 * j) * spec.divider + 3 + i + j).to_bytes(w, "little")
                for j, w in enumerate(spec.widths)
            )
            for i in range(n)
        ]
    if method in dummy.alternating.WAVE_COUNTS:
        d = spec.divider * (spec.cycles >> 2)
        return [
            b"".join((d * (32768 + 11 * i + j) + i).to_bytes(5, "little") for j in (15, 26, -5, -27))
            + (32868 + i).to_bytes(2, "little")
            + (32668 + i).to_bytes(2, "little")
            for i in range(n)
        ]
    if method in dummy.amperometric.MEASURED:
        return [
            b"".join(
                (d * (32750 + 3 * i + q) + 1).to_bytes(5, "little") for q, d in enumerate(spec.divisors)
            )
            for i in range(n)
        ]
    if method == "IPAD":
        return [pack("<HHI", 32910 + i, 32710 - i, (32780 + i) * spec.divider + i) for i in range(n)]
    if method == "SSF":
        return [
            b"".join(pack("<I", (32780 + j + i) * z.divider + i) for j in range(z.reads))
            for i, z in enumerate(checked.positions[:n])
        ]
    if method == "FTACV":
        return [
            int(v).to_bytes(2, "little")
            for v in np.round(32768 + 164 * np.sin(np.arange(n) * 2 * np.pi / 128))
        ]
    raise AssertionError(method)


@pytest.mark.parametrize(
    "method,fields",
    [(m, {}) for m in sorted(set(CASES) - {"cpcr", "istep", "hmv"})]
    + [
        ("dpv", dict(amp="25", si="2")),
        ("dnpv", dict(amp="10", si="2", width1="0.04", width2="0.06")),
        ("npv", dict(width="0.04", sample="0.0079")),
        ("swv", dict(freq="15")),
        ("dpa", dict(cleanT="0.1", t1="0.077", t2="0.13", repeat="11")),
        ("ddpa", dict(t1="0.029", t2="0.25", t3="0.45", t4="0.387")),
        ("tpa", dict(t1="0.1", t2="0.47", t3="0.55")),
    ],
)
def test_real_editor_route_new_internal_profiles(monkeypatch, tmp_path, method, fields):
    api = setup(monkeypatch, tmp_path, "COM8")
    row = plan(method)
    row["fields"].update(fields)
    offer = call(api, "instrumentPlanReview", {"row": row})
    checked = dummy.resolve(offer["program"]["internal"])
    ft = method == "ftacv"
    mid = 32768 * 50000
    check = dict(passed=True, potential_V=0.0)
    dac = None
    if ft:
        cal = record()
        coeff = cal["rows"][0]
        checked = dummy.ft_resistor.calibrated(checked, 1.0, cal["words"])
        check = dummy.resistor.assess(
            cal["words"], [mid] * 7, [round(mid * 0.19), round(mid * 0.99)], mid, coeff
        )
        dac = dummy.ft_resistor.verification(checked)
        assert check["passed"]
    else:
        coeff = dict(zero=0.0, gain=1.0)
    spec = checked.channel(coeff)
    raw = words(checked, spec, checked.count)
    pause, release = Event(), Event()
    visible = 64 if ft else 2

    def driver(port, *, internal, interval, points, trace, ready, received, cancel, **kw):
        assert port == "COM8" and points == checked.count and internal == offer["program"]["internal"]
        trace.update(firmware=dict(version="22.02"), connection_check=check)
        if ft:
            trace.update(dac=dac, wave=dict(selected=100, verified=100, previous=0, replies=[0, 0]))
        elif method in ("acv", "shacv"):
            trace.update(wave=dict(selected=dummy.alternating.identifier(checked)))
        ready(spec)
        for i, frame in enumerate(raw):
            if i == visible:
                pause.set()
                assert release.wait(8)
            t = checked.positions[i].elapsed_ms / 1000 if method == "ssf" else (i + 1) * checked.interval
            received(frame, t)
        trace.update(closed=True, exit_sequence="sent", series=dict(state="complete"))

    monkeypatch.setattr(dummy, "acquire", driver)
    try:
        start = call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], port="COM8", confirmed=True, paper={}, scope=offer["scope"]),
        )
        run = api._session
        assert pause.wait(8), run.error
        live = call(api, "poll")
        assert live["points"] == visible and live["frame"] and not live["capture"]["issue"]
        release.set()
        run.thread.join(15)
        terminal = call(api, "poll")
        assert terminal["state"] == "complete" and terminal["points"] == checked.count, {
            k: terminal.get(k) for k in ("state", "error", "capture", "points")
        }
        items, opts, state = sessions.load(run.path)
        assert state == "complete" and opts["plannedDeviceCheck"]["row"] == row
        for name, data in items:
            assert name.metadata["核对的实验方案"]["row"] == row and len(data[1]) == checked.count
        assert call(api, "restore", start["record"])[2] == state
    finally:
        release.set()
        api._shutdown()


@pytest.mark.parametrize("method", ["cpcr", "istep", "hmv"])
def test_real_editor_route_fixed_we1_methods(monkeypatch, tmp_path, method):
    api = setup(monkeypatch, tmp_path, "COM3")
    row = plan(method)
    offer = call(api, "instrumentPlanReview", {"row": row})
    cfg = offer["program"]["we1"]
    trace = synthetic(simulate(monkeypatch), cfg["method"], cfg["reverse"])
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace))
    try:
        if method == "hmv":
            assert not api.call(
                "instrumentPlanStart",
                dict(token=offer["token"], port="COM3", confirmed=True, paper={}, scope=offer["scope"]),
            )["ok"]
            assert api._session is None
            offer = call(api, "instrumentPlanReview", {"row": row})
        start = call(
            api,
            "instrumentPlanStart",
            dict(
                token=offer["token"],
                port="COM3",
                confirmed=True,
                paper={},
                scope=offer["scope"],
                acceptRdeDisconnected=method == "hmv",
            ),
        )
        api._session.thread.join(5)
        terminal = call(api, "poll")
        assert (
            terminal["state"] == "complete"
            and terminal["frame"]
            and terminal["points"] == offer["program"]["points"]
        )
        [(name, data)], opts, state = sessions.load(api._session.path)
        assert name.metadata["WE1 原始记录"] == trace and opts["plannedDeviceCheck"]["row"] == row
        assert state == "complete" and call(api, "restore", start["record"])[2] == state
    finally:
        api._shutdown()


@pytest.mark.parametrize(
    "method,fields",
    [
        ("dpv", {"amp": "45"}),
        ("npv", {"sample": "0.01995"}),
        ("dnpv", {"width1": "0.0495"}),
        ("dnpv", {"width2": "0.11", "period": "0.3"}),
        ("dnpv", {"width1": "0.10", "width2": "0.099"}),
        ("dnpv", {"open1": "on"}),
        ("swv", {"freq": "15.5"}),
        ("acv", {"bias": "on"}),
        ("shacv", {"period": "0.100"}),
        ("dpa", {"cleanT": "0.1005"}),
        ("ddpa", {"clean2": "0.001"}),
        ("tpa", {"incr": "1"}),
        ("ipad", {"peak": "0.021"}),
        ("ssf", {"sequence": "-0.01:0.009:20:0.005:0.15"}),
        ("ftacv", {"total": "16384"}),
        ("cpcr", {"final": "0.06"}),
        ("istep", {"cycles": "200"}),
        ("hmv", {"rpm": "100"}),
    ],
)
def test_new_parameter_mismatch_rejected_without_enumerating(monkeypatch, method, fields):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("must not enumerate"))
    row = plan(method)
    row["fields"].update(fields)
    api = Api()
    assert not api.call("instrumentPlanReview", {"row": row})["ok"] and api._session is None


def test_coverage_no_implicit_mapping_of_remaining_methods():
    assert set(METHODS) == planned_capture.SUPPORTED
