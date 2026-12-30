"""BE editor -> raw wire -> cutoff -> VLT. All bytes are memory-only."""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_live, test_we1_plan
from tests.experiments.test_station import setup_row
from tests.fixtures.we1 import COEFF, word
from voltlab.acquisition.checks import be_endpoint
from voltlab.acquisition.we1_record import verify
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call


def row(*, rhe=False, ratio="50", charge="", preview="0.1"):
    d = setup_row("be")
    d.update(version=2, basis="rhe" if rhe else "raw",
             ref={"kind": "total", "offset": "0.3"} if rhe else {}, area="")
    d["fields"].update(ei=".305" if rhe else ".005", pre=".3" if rhe else "0", preTime="0",
                       dt="0.1", ratio=ratio, charge=charge, duration=preview)
    return d


def wirepoints(monkeypatch, d, values, *, extra=False, fault=""):
    raw = compile_operating_plan(d)["operationalPlan"]
    wire, _, plan = test_we1_plan.substitute(monkeypatch, raw, fault)
    spec = plan.channel(COEFF)
    for i, (packet, data) in enumerate(wire.steps):
        if packet == b"\x55\xaa" + plan.request:
            payload = b"".join(word(spec, v) for v in values)
            if extra:
                payload += b"\x71"
            wire.steps[i] = (packet, payload)
            break
    return wire, spec


def run(api, d):
    assert call(api, "instrumentPlanTargets", {"method": "be"}) == ["external-we1-only"]
    offer = call(api, "instrumentPlanReview", {"row": d})
    assert offer["program"]["points"] is None and offer["ending"] == "host-be-threshold"
    assert offer["endpointGuardPoints"] == 20
    p = dict(token=offer["token"], port="COM3", confirmed=True, paper={},
             scope=offer["scope"], acceptVariableEndpoint=True)
    return call(api, "instrumentPlanStart", p)


@pytest.mark.parametrize("rhe", [False, True])
def test_ratio_exact_equality_then_strict_crossing(api, monkeypatch, tmp_path, rhe):
    d = row(rhe=rhe)
    wire, spec = wirepoints(monkeypatch, d, [8*10/32768*1e-4, -4*10/32768*1e-4, 2*10/32768*1e-4])
    r = run(api, d)
    api._session.thread.join(4)
    done = call(api, "poll")
    assert done["state"] == "complete", done
    assert wire.stops == 2 and not wire.steps
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == 3
    tr = name.metadata["WE1 原始记录"]
    assert verify(tr).trace["series"]["endpoint"]["index"] == 3
    assert tr["series"]["endpoint"]["reasons"] == ["ratio"]
    assert name.metadata["截止证据"] == tr["series"]["endpoint"]
    assert settings["plannedDeviceCheck"]["row"] == d
    assert name.source["接收累积电量 / C"].shape == (3,)
    bad = deepcopy(tr)
    bad["series"]["endpoint"]["index"] = 2
    with pytest.raises(ValueError, match="截止"):
        verify(bad)


def test_charge_uses_original_signed_integral_and_earliest_condition():
    e = be_endpoint.Endpoint(dict(ratio_milli_pct=75_000, charge_pc=150_000))
    for current in (1e-6, -1e-6, 0.5e-6):
        e.feed(current)
    assert e.result["reasons"] == ["ratio"] and e.result["index"] == 3
    e = be_endpoint.Endpoint(dict(ratio_milli_pct=50_000, charge_pc=150_000))
    e.feed(0)
    e.feed(1e-6)
    assert e.result is None
    e.feed(1e-6)
    assert e.result["reasons"] == ["charge"] and e.result["ratio_pct"] is None
    e = be_endpoint.Endpoint(dict(ratio_milli_pct=50_000, charge_pc=150_000))
    e.feed(1e-6)
    e.feed(1e-6)
    assert e.result["reasons"] == ["charge"]
    with pytest.raises(ValueError, match="截止后"):
        e.feed(1e-6)


@pytest.mark.parametrize("automatic", ["off", "on"])
@pytest.mark.parametrize("fault", ["guard", "extra", "first"])
def test_guard_tail_and_single_point_not_complete(api, monkeypatch, tmp_path, fault, automatic):
    d = row(ratio="20" if fault == "guard" else "50", charge="0.000000001" if fault == "first" else "")
    d["fields"]["auto"] = automatic
    values = [1e-6] * 20 if fault == "guard" else [1e-6] if fault == "first" else [1e-6, 0]
    wire, _ = wirepoints(monkeypatch, d, values, extra=fault == "extra")
    r = run(api, d)
    api._session.thread.join(4)
    done = call(api, "poll")
    assert done["state"] == "error", done
    assert wire.stops == 2
    _, _, state = sessions.load(tmp_path / r["record"], single_input=True)
    assert state == "incomplete"
    assert api._session.trace["series"]["received"] == len(values)


def test_domain_guards_and_explicit_confirmation(api):
    d = row()
    for field, value in [("preTime", "0.1"), ("ei", ".011"), ("dt", ".1251"), ("ratio", "0.0001"),
                         ("charge", "0.001"), ("ratio", "0")]:
        bad = deepcopy(d)
        bad["fields"][field] = value
        assert not api.call("instrumentPlanReview", {"row": bad})["ok"]
    offered = call(api, "instrumentPlanReview", {"row": d})
    assert not api.call("instrumentPlanStart", dict(token=offered["token"], port="COM3", confirmed=True,
                     paper={}, scope=offered["scope"]))["ok"]
    assert not api.call("instrumentPlanReview", {"row": d, "scope": "internal-resistor-only"})["ok"]
    raw = compile_operating_plan(d)["operationalPlan"]
    checked = call(api, "instrumentWe1PlanReview", {"row": raw})
    assert not api.call("instrumentWe1PlanStart", dict(row=raw, token=checked["token"], target="local",
                     port="COM3", we1Connected=True))["ok"]
    assert api._session is None


@pytest.mark.parametrize("initial_zero", [False, True])
def test_charge_actual_wire_and_zero_baseline(api, monkeypatch, tmp_path, initial_zero):
    d = row(ratio="100" if initial_zero else "0", charge="0.00000015", preview="1")
    values = [0 if initial_zero else 1e-6, 1e-6, 1e-6] if initial_zero else [1e-6, 1e-6]
    wire, _ = wirepoints(monkeypatch, d, values)
    r = run(api, d)
    api._session.thread.join(4)
    done = call(api, "poll")
    assert done["state"] == "complete", done
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == len(values) and wire.stops == 2
    endpoint = name.metadata["截止证据"]
    assert endpoint["reasons"] == ["charge"] and endpoint["charge_C"] >= 1.5e-7
    assert (endpoint["ratio_pct"] is None) is initial_zero


@pytest.mark.parametrize("automatic", ["off", "on"])
def test_operator_stop_before_threshold_does_not_claim_cutoff(api, monkeypatch, tmp_path, automatic):
    d = row(ratio="20")
    d["fields"]["auto"] = automatic
    wire, _ = wirepoints(monkeypatch, d, [1e-6] * 3, fault="stop")
    r = run(api, d)
    assert wire.gate.wait(3)
    done = call(api, "end", dict(record=r["record"]))
    assert done["state"] == "stopped", (done.get("error"), api._session.trace)
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "stopped" and len(x) == 3 and "截止证据" not in name.metadata
    assert wire.stops == 2 and not wire.steps
    from voltlab.acquisition.we1_record import verify_stopped
    assert len(verify_stopped(name.metadata["WE1 原始记录"]).samples) == 3


def test_be_native_clock_and_non_preview_guard(api,monkeypatch,tmp_path):
    from hashlib import sha256

    from tools.verify.acquisition.we1_editor import design
    from voltlab.experiments.native_program import describe

    d=design("be-timed-charge")
    d.update(basis="rhe",ref={"kind":"total","offset":".3"},area="2")
    d["fields"]["ei"]=".292"
    assert not api.call("instrumentPlanReview", {"row":dict(d,fields=dict(d["fields"],beGuard=".667"))})["ok"]
    legacy=row()
    legacy["fields"].pop("beGuard",None)
    legacy["fields"].pop("auto",None)
    assert call(api,"instrumentPlanReview",{"row":legacy})["endpointGuardPoints"]==20
    review=call(api,"instrumentPlanReview",{"row":d})
    assert review["program"]["points"] is None
    assert review["endpointGuardPoints"]==60
    assert review["endpointGuardSeconds"]>19.98
    wire,spec=wirepoints(monkeypatch,d,[-7.3e-6]*25)
    assert spec.mode == 5 and spec.length==60
    r=call(api,"instrumentPlanStart",dict(token=review["token"], port="COM3",confirmed=True,paper={},scope=review["scope"],acceptVariableEndpoint=True))
    api._session.thread.join(5)
    assert api._session.state=="complete",api._session.message
    assert wire.stops==2 and not wire.steps
    [(name,(_,x,y,_))],_,state=sessions.load(tmp_path/r["record"])
    trace=name.metadata["WE1 原始记录"]
    end=trace["series"]["endpoint"]
    assert name.source["方案折算电流密度 / (mA/cm²)"]==pytest.approx(y*500)
    assert state=="complete" and len(x)==len(y)==25 and x[-1]==pytest.approx(.333*25)
    assert end["reasons"]==["charge"] and end["charge_C"]<=-.00006
    assert describe(d,coeff={"ratio":trace["ratio"]})["bodySha256"]==sha256(bytes.fromhex(trace["series"]["request_hex"])).hexdigest()


@pytest.mark.parametrize("dt", [".1", ".2"])
def test_automatic_be_ranges_raw_charge_and_integrity(api, monkeypatch, tmp_path, dt):
    from hashlib import sha256

    from voltlab.experiments.native_program import describe

    d = row(rhe=True, ratio="0", charge=str(8e-6 * float(dt)), preview="1")
    d["fields"].update(dt=dt, auto="on")
    d.update(area="2")
    wire, spec = wirepoints(monkeypatch, d, [0]*3)
    assert spec.size == (5 if dt == ".1" else 6)
    # 3, 4, 5 µA across three distinct range tags. Threshold at point 3.
    levels = [(3, .003), (4, .04), (5, .5)]
    raw = b"".join(bytes([code]) + int((32768 + v*32768/10) * spec.divider).to_bytes(
        spec.mode, "little") for code, v in levels)
    i = next(i for i, (p, _) in enumerate(wire.steps) if p[2:] == wire.launch)
    wire.steps[i] = wire.steps[i][0], raw
    offer = call(api, "instrumentPlanReview", {"row": d})
    assert offer["automaticRange"] and offer["initialRangeCode"] == 3
    result = call(api, "instrumentPlanStart", dict(token=offer["token"], port="COM3", confirmed=True,
                  paper={}, scope=offer["scope"], acceptVariableEndpoint=True))
    api._session.thread.join(6)
    assert api._session.state == "complete", api._session.message
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / result["record"])
    trace = name.metadata["WE1 原始记录"]
    assert state == "complete" and len(x) == 3 and wire.stops == 2 and not wire.steps
    assert settings["plannedDeviceCheck"]["row"] == d
    assert name.source["量程码"].tolist() == [3,4,5]
    assert name.source["实际灵敏度 / (A/V)"] == pytest.approx([1e-3,1e-4,1e-5])
    assert y == pytest.approx([3e-6,4e-6,5e-6],abs=2e-10)
    assert name.source["接收累积电量 / C"][-1] == pytest.approx(12e-6*float(dt),rel=1e-4)
    assert name.source["方案折算电流密度 / (mA/cm²)"] == pytest.approx(y*500)
    assert name.metadata["截止证据"]["reasons"] == ["charge"]
    assert b"".join(s.raw for s in verify(trace).samples) == raw
    native = describe(d,coeff={"ratio":trace["ratio"]})
    assert native["automatic"] and native["rangePrefixBytes"] == 1
    assert native["bodySha256"] == sha256(wire.launch).hexdigest()
    bad = deepcopy(trace)
    bad["series"]["readings"][0]["raw_hex"] = "0d" + raw[1:spec.size].hex()
    with pytest.raises(ValueError):
        verify(bad)


def test_be_auto_rejects_saturation_and_bad_headers():
    from voltlab.acquisition import we1_check as w
    from voltlab.acquisition.checks import electrolysis

    spec = electrolysis.continuous(5,200,20,ratio=1.0,automatic=True).channel(COEFF)
    full = (65534 * spec.divider).to_bytes(spec.mode,"little")
    with pytest.raises(IOError,match="饱和"):
        w._guard(spec,b"\x06"+full,1)
    with pytest.raises(ValueError,match="量程"):
        w._guard(spec,b"\xff"+full,1)
    for bad in (0,2,True):
        with pytest.raises(ValueError):
            be_endpoint.settings(dict(ratio_milli_pct=100,charge_pc=0,auto=bad))
