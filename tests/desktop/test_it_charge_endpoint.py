"""Editor, real Link with synthetic serial bytes, signed Q and durable VLT."""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_live, test_we1_plan
from tests.fixtures.we1 import COEFF, word
from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import it_endpoint
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.experiments import we1_plan
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call
SCOPE = "external-we1-only"


def design(*, voltage=".005", dt=".1", duration="1", charge="", rhe=False):
    row = test_we1_plan.design("it", dt=dt, duration=duration, ei=voltage, charge=charge)
    if rhe:
        row.update(basis="rhe", ref={"kind": "total", "offset": ".3"})
        row["fields"]["ei"] = str(float(voltage) + .3)
    return row


def wirepoints(monkeypatch, row, values, *, fault="", extra=False):
    raw = compile_operating_plan(row)["operationalPlan"]
    wire, _, plan = test_we1_plan.substitute(monkeypatch, raw, fault)
    spec = plan.channel(COEFF)
    for j, (packet, _) in enumerate(wire.steps):
        if packet == b"\x55\xaa" + plan.request:
            payload = b"".join(word(spec, v) for v in values)
            if extra:
                payload += b"\x71"
            wire.steps[j] = (packet, payload)
            break
    return wire, plan


def review(api, d):
    return call(api, "instrumentPlanReview", {"row": d, "scope": SCOPE})


def start(api, q, accepted=None):
    if accepted is None:
        accepted = q.get("ending") == "host-it-charge-or-time"
    return call(api, "instrumentPlanStart", dict(token=q["token"], port="COM3", confirmed=True,
                paper={}, scope=SCOPE, acceptVariableEndpoint=accepted))


@pytest.mark.parametrize("sign,rhe", [(1,False),(-1,True)])
def test_native_charge_signed_and_polarity_cancellation(api, monkeypatch, tmp_path, sign, rhe):
    d = design(voltage=".005" if sign > 0 else "-.005", charge=".00000015", rhe=rhe)
    # The sign reversal must cancel the accumulated charge, not contribute
    # the absolute current. Thus the threshold is first reached at point 4.
    vals = [sign*1e-6, -sign*1e-6, sign*1e-6, sign*1e-6]
    wire, plan = wirepoints(monkeypatch, d, vals)
    q = review(api, d)
    assert q["program"]["points"] is None and q["maximumSamples"] == 10 and q["maximumDurationS"] == 1
    assert q["chargeLimitC"] == 1.5e-7
    r = start(api, q)
    api._session.thread.join(5)
    status = call(api, "poll")
    assert status["state"] == "complete", (status.get("error"), api._session.trace)
    assert wire.stops == 2 and not wire.steps
    [(name, (_,x,y,_))], settings, state = sessions.load(tmp_path/r["record"])
    assert state == "complete" and len(x) == 4
    trace = name.metadata["WE1 原始记录"]
    endpoint = name.metadata["截止证据"]
    assert endpoint["index"] == 4 and endpoint["reasons"] == ["charge"] and endpoint["charge_C"] * sign >= 1.5e-7
    assert y[0] * sign > 0 and y[1] * sign < 0
    qs = name.source["接收累积电量 / C"]
    # Original binary32 store after every interval can retain a tiny
    # cancellation residual; do not silently force physical zero.
    from voltlab.acquisition.decoders.adc import single
    dt32 = single(.1)
    assert qs[1] == single(single(y[0] * dt32) + y[1] * dt32)
    assert abs(qs[1]) < abs(qs[0]) * 1e-6 and qs[-1] == endpoint["charge_C"]
    assert verify(trace).summary()["expected_points"] is None
    assert settings["plannedDeviceCheck"]["row"] == d
    assert call(api, "restore", r["record"])[2] == "complete"
    bad = deepcopy(trace)
    bad["series"]["endpoint"]["index"] = 3
    with pytest.raises(ValueError, match="截止"):
        verify(bad)


def test_zero_first_current_then_charge_reached(api, monkeypatch, tmp_path):
    d = design(voltage="0", charge=".00000025")
    wire, _ = wirepoints(monkeypatch, d, [0, 2e-6, 2e-6])
    q = review(api, d)
    r = start(api, q)
    api._session.thread.join(5)
    assert call(api, "poll")["state"] == "complete"
    [(name, (_,x,y,_))], _, state = sessions.load(tmp_path/r["record"])
    assert state == "complete" and y[0] == 0 and len(x) == 3
    assert name.metadata["截止证据"]["reasons"] == ["charge"] and wire.stops == 2


@pytest.mark.parametrize("charge", ["", ".00001"])
def test_finite_time_wins_or_blank_cutoff(api, monkeypatch, tmp_path, charge):
    d = design(voltage=".005", dt=".125", duration=".875", charge=charge)
    wire, _ = wirepoints(monkeypatch, d, [1e-6]*7)
    q = review(api, d)
    if charge:
        assert q["maximumSamples"] == 7 and q["program"]["points"] is None
    else:
        assert q["program"]["points"] == 7 and "ending" not in q
    r = start(api, q)
    api._session.thread.join(5)
    st = call(api, "poll")
    assert st["state"] == "complete", st
    [(name, (_,x,_,_))], _, state = sessions.load(tmp_path/r["record"])
    assert state == "complete" and len(x) == 7
    assert name.metadata["截止证据"]["reasons"] == ["time"]
    assert name.source["接收累积电量 / C"][-1] == name.metadata["截止证据"]["charge_C"]
    assert wire.stops == 2 and not wire.steps


def test_macro_absolute_charge_inclusive_and_simultaneous():
    cfg = dict(ms=100, count=2, mv=5, charge_pc=100_000)
    for sign in (-1,1):
        endpoint = it_endpoint.Endpoint(cfg)
        endpoint.feed(0.0)
        endpoint.feed(sign*1e-6)
        assert endpoint.result["reasons"] == ["charge","time"]
        assert endpoint.result["index"] == 2
    endpoint = it_endpoint.Endpoint(dict(cfg, count=3))
    endpoint.feed(1e-6)
    assert endpoint.result["reasons"] == ["charge"]
    assert endpoint.result["charge_C"] == pytest.approx(1e-7)
    with pytest.raises(ValueError):
        endpoint.feed(0)


@pytest.mark.parametrize("fault", ["first", "extra", "operator"])
def test_no_false_completion_for_stop_or_partial(api, monkeypatch, tmp_path, fault):
    d = design(charge=".000000001" if fault == "first" else ".00000015" if fault == "extra" else ".00001")
    values = [1e-6] if fault == "first" else [1e-6,1e-6] if fault == "extra" else [1e-6]*3
    wire, _ = wirepoints(monkeypatch, d, values, fault="stop" if fault == "operator" else "",
                         extra=fault == "extra")
    r = start(api, review(api, d))
    if fault == "operator":
        assert wire.gate.wait(4)
        status = call(api, "end", dict(record=r["record"]))
    else:
        api._session.thread.join(5)
        status = call(api, "poll")
    assert status["state"] == ("stopped" if fault == "operator" else "error"), status
    [(name, (_,x,_,_))], _, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert state == ("stopped" if fault == "operator" else "incomplete")
    assert len(x) == len(values) and wire.stops == 2
    if fault == "operator":
        assert "截止证据" not in name.metadata
        verify_stopped(name.metadata["WE1 原始记录"])


def test_bounds_and_legacy_identity(api, monkeypatch):
    old = test_we1_plan.design("it")
    assert we1_check.configuration(we1_plan.resolve(old)[0])["profile"] == {"ms":20,"count":100}
    for vals in (dict(voltage=".01"),dict(voltage=".0051"),dict(dt=".03"),
                 dict(duration="2.1"),dict(charge=".001"),dict(charge=".0000000000001")):
        d = design(**vals)
        assert not api.call("instrumentPlanReview", {"row": d, "scope": SCOPE})["ok"]
    q = review(api, design(charge=".00001"))
    monkeypatch.setattr("voltlab.desktop.controllers.capture.candidates", lambda: pytest.fail("not yet authorized"))
    assert not api.call("instrumentPlanStart", dict(token=q["token"], port="COM3", confirmed=True,
                       scope=SCOPE, paper={}))["ok"]
    assert not api.call("instrumentPlanReview", {"row": design(charge=".00001"),"scope":"internal-resistor-only"})["ok"]


def test_mode5_10s_pilot_native_request_proof_and_bounds(api):
    from hashlib import sha256
    from voltlab.acquisition.ocpt import Timing
    from voltlab.acquisition.ocpt_run import _series
    from voltlab.experiments.long_it_evidence import OBSERVED
    from voltlab.acquisition.decoders.adc import single

    # Independently captured vendor 24h primary body is exactly the model
    # using the same clock, ADC mode and excitation, with only the count changed.
    n, reload, prescale, factor, divider, digest = OBSERVED[0.5]
    timing = Timing(single(0.5), n, 5, reload, prescale, factor, divider % 65536, divider // 65536)
    assert sha256(_series(timing, dac=32818, range_code=4)).hexdigest() == digest
    q = review(api, design(dt='.5', duration='10', charge='.0002'))
    assert q['maximumSamples'] == 20 and q['maximumDurationS'] == 10
    p = we1_check.program('i-t', profile=dict(ms=500, count=20, mv=5, charge_pc=200000000))
    assert p.timing.mode == 5 and p.count == 20
    restored = bytearray(p.request)
    # Count words in the native packet are at indices 17 and 18, after
    # the slot and argument-count header. Restoring the original count
    # must reproduce the exact captured packet, not only its timing fields.
    import struct
    struct.pack_into('<I', restored, 34, n)
    assert sha256(restored).hexdigest() == digest
    for delta in (dict(duration='11'), dict(charge=''), dict(voltage='-.005'), dict(dt='1'), dict(charge='.00021')):
        fields = dict(dt='.5', duration='10', charge='.0002')
        fields.update(delta)
        assert not api.call('instrumentPlanReview', {'row': design(**fields), 'scope': SCOPE})['ok']


@pytest.mark.parametrize('charge,values,reasons', [
    ('.0002', [1e-6] * 20, ['time']),
    ('.000005', [2e-6] * 5, ['charge']),
])
def test_mode5_10s_pilot_files(api, monkeypatch, tmp_path, charge, values, reasons):
    d = design(dt='.5', duration='10', charge=charge)
    wire, plan = wirepoints(monkeypatch, d, values)
    assert plan.timing.mode == 5 and plan.channel(COEFF).size == 5
    # Feed each five-byte word over half a second of simulated elapsed
    # time, so the old four-second global limit would abort the 10s run.
    clock = [0.0]
    read = wire.read
    def paced(n):
        chunk = read(n)
        if wire.started:
            clock[0] += 0.1 * len(chunk)
        return chunk
    monkeypatch.setattr(wire, 'read', paced)
    monkeypatch.setattr(we1_check, 'perf_counter', lambda: clock[0])
    r = start(api, review(api, d))
    api._session.thread.join(5)
    st = call(api, 'poll')
    assert st['state'] == 'complete', (st.get('error'), api._session.error, api._session.trace)
    [(name, (_, x, _, _))], settings, state = sessions.load(tmp_path / r['record'])
    assert state == 'complete' and x[-1] == len(values) * .5
    assert name.metadata['截止证据']['reasons'] == reasons
    assert wire.stops == 2 and not wire.steps
    assert settings['plannedDeviceCheck']['row'] == d
    trace = name.metadata['WE1 原始记录']
    assert verify(trace).summary()['expected_points'] is None
    assert trace['series']['readings'][-1]['elapsed_s'] >= len(values)*.5 - .2


def test_mode5_10s_pilot_not_queued_and_stall_is_bounded(api, monkeypatch, tmp_path):
    d = design(dt='.5', duration='10', charge='.0002')
    q = api.call('deviceQueueReview', dict(port='COM3', title='pilot', steps=[dict(row=d, scope=SCOPE)]))
    assert not q['ok']
    wire, _ = wirepoints(monkeypatch, d, [1e-6] * 3, fault='short')
    clock = [0.0]
    read = wire.read
    def paced(n):
        chunk = read(n)
        if wire.started:
            clock[0] += 0.1 * max(1, len(chunk))
        return chunk
    monkeypatch.setattr(wire, 'read', paced)
    monkeypatch.setattr(we1_check, 'perf_counter', lambda: clock[0])
    r = start(api, review(api, d))
    api._session.thread.join(5)
    st = call(api, 'poll')
    assert st['state'] == 'error' and '超时' in api._session.error
    [(name, (_,x,_,_))], _, state = sessions.load(tmp_path/r['record'], single_input=True)
    assert state == 'incomplete' and len(x) == 3 and clock[0] < 5
    assert wire.stops == 2
