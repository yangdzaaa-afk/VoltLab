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
        row["fields"]["ei"] = str(float(voltage) + 0.3)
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
    return call(
        api,
        "instrumentPlanStart",
        dict(
            token=q["token"],
            port="COM3",
            confirmed=True,
            paper={},
            scope=SCOPE,
            acceptVariableEndpoint=accepted,
        ),
    )


@pytest.mark.parametrize("sign,rhe", [(1, False), (-1, True)])
def test_native_charge_signed_and_polarity_cancellation(api, monkeypatch, tmp_path, sign, rhe):
    d = design(voltage=".005" if sign > 0 else "-.005", charge=".00000015", rhe=rhe)
    # The sign reversal must cancel the accumulated charge, not contribute
    # the absolute current. Thus the threshold is first reached at point 4.
    vals = [sign * 1e-6, -sign * 1e-6, sign * 1e-6, sign * 1e-6]
    wire, plan = wirepoints(monkeypatch, d, vals)
    q = review(api, d)
    assert q["program"]["points"] is None and q["maximumSamples"] == 10 and q["maximumDurationS"] == 1
    assert q["chargeLimitC"] == 1.5e-7
    r = start(api, q)
    api._session.thread.join(5)
    status = call(api, "poll")
    assert status["state"] == "complete", (status.get("error"), api._session.trace)
    assert wire.stops == 2 and not wire.steps
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == 4
    trace = name.metadata["WE1 原始记录"]
    endpoint = name.metadata["截止证据"]
    assert (
        endpoint["index"] == 4
        and endpoint["reasons"] == ["charge"]
        and endpoint["charge_C"] * sign >= 1.5e-7
    )
    assert y[0] * sign > 0 and y[1] * sign < 0
    qs = name.source["接收累积电量 / C"]
    # Original binary32 store after every interval can retain a tiny
    # cancellation residual; do not silently force physical zero.
    from voltlab.acquisition.decoders.adc import single

    dt32 = single(0.1)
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
    [(name, (_, x, y, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and y[0] == 0 and len(x) == 3
    assert name.metadata["截止证据"]["reasons"] == ["charge"] and wire.stops == 2


@pytest.mark.parametrize("charge", ["", ".00001"])
def test_finite_time_wins_or_blank_cutoff(api, monkeypatch, tmp_path, charge):
    d = design(voltage=".005", dt=".125", duration=".875", charge=charge)
    wire, _ = wirepoints(monkeypatch, d, [1e-6] * 7)
    q = review(api, d)
    if charge:
        assert q["maximumSamples"] == 7 and q["program"]["points"] is None
    else:
        assert q["program"]["points"] == 7 and "ending" not in q
    r = start(api, q)
    api._session.thread.join(5)
    st = call(api, "poll")
    assert st["state"] == "complete", st
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == 7
    assert name.metadata["截止证据"]["reasons"] == ["time"]
    assert name.source["接收累积电量 / C"][-1] == name.metadata["截止证据"]["charge_C"]
    assert wire.stops == 2 and not wire.steps


def test_macro_absolute_charge_inclusive_and_simultaneous():
    cfg = dict(ms=100, count=2, mv=5, charge_pc=100_000)
    for sign in (-1, 1):
        endpoint = it_endpoint.Endpoint(cfg)
        endpoint.feed(0.0)
        endpoint.feed(sign * 1e-6)
        assert endpoint.result["reasons"] == ["charge", "time"]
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
    values = [1e-6] if fault == "first" else [1e-6, 1e-6] if fault == "extra" else [1e-6] * 3
    wire, _ = wirepoints(
        monkeypatch, d, values, fault="stop" if fault == "operator" else "", extra=fault == "extra"
    )
    r = start(api, review(api, d))
    if fault == "operator":
        assert wire.gate.wait(4)
        status = call(api, "end", dict(record=r["record"]))
    else:
        api._session.thread.join(5)
        status = call(api, "poll")
    assert status["state"] == ("stopped" if fault == "operator" else "error"), status
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"], single_input=True)
    assert state == ("stopped" if fault == "operator" else "incomplete")
    assert len(x) == len(values) and wire.stops == 2
    if fault == "operator":
        assert "截止证据" not in name.metadata
        verify_stopped(name.metadata["WE1 原始记录"])


def test_bounds_and_legacy_identity(api, monkeypatch):
    old = test_we1_plan.design("it")
    assert we1_check.configuration(we1_plan.resolve(old)[0])["profile"] == {"ms": 20, "count": 100}
    for vals in (
        dict(voltage=".011"),
        dict(voltage=".0051"),
        dict(dt=".03"),
        dict(duration="25600.1"),
        dict(charge="100001"),
        dict(charge=".0000000000001"),
    ):
        d = design(**vals)
        assert not api.call("instrumentPlanReview", {"row": d, "scope": SCOPE})["ok"]
    q = review(api, design(charge=".00001"))
    monkeypatch.setattr(
        "voltlab.desktop.controllers.capture.candidates", lambda: pytest.fail("not yet authorized")
    )
    assert not api.call(
        "instrumentPlanStart", dict(token=q["token"], port="COM3", confirmed=True, scope=SCOPE, paper={})
    )["ok"]
    assert not api.call(
        "instrumentPlanReview", {"row": design(charge=".00001"), "scope": "internal-resistor-only"}
    )["ok"]


@pytest.mark.parametrize("dt,seconds,n", [(".1", "2.1", 21), (".5", "180", 360), ("2", "6000", 3000)])
def test_we1_long_clock_roundtrip(api, monkeypatch, tmp_path, dt, seconds, n):
    d = design(voltage=".01", dt=dt, duration=seconds)
    wire, plan = wirepoints(monkeypatch, d, [4e-6] * n)
    r = start(api, review(api, d))
    api._session.thread.join(15)
    done = call(api, "poll")
    assert done["state"] == "complete", done.get("error")
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == n and x[-1] == pytest.approx(float(seconds))
    trace = deepcopy(name.metadata["WE1 原始记录"])
    assert trace["series"]["endpoint"]["reasons"] == ["time"]
    for j, row in enumerate(trace["series"]["readings"], 1):
        row["elapsed_s"] = float(dt) * j
    assert len(verify(trace).samples) == n
    trace["series"]["readings"][-1]["elapsed_s"] += 120
    with pytest.raises(ValueError, match="接收时间"):
        verify(trace)
    assert plan.count == n and wire.stops == 2 and not wire.steps


def test_long_it_has_an_independent_stall_deadline(monkeypatch):
    # Waiting for the first two-second reading may take nearly four seconds.
    # An absent reading must not block until the requested hour ends.
    budget = it_endpoint.receive_budget(2, 1800)
    assert 3604 <= budget < 3650
    assert it_endpoint.receive_budget(0.02, 100) == 4
    assert it_endpoint.word_budget(2, 0) == 6
    assert it_endpoint.word_budget(2, 1) == 4
    assert it_endpoint.word_budget(0.5, 0) == 4

    class Stalled:
        def read(self, n):
            return b""

    counter = iter([0.0, 3.988, 6.001])
    monkeypatch.setattr(we1_check, "perf_counter", lambda: next(counter))
    partial = {}
    with pytest.raises(TimeoutError, match="收数超时"):
        we1_check._read(Stalled(), 5, it_endpoint.word_budget(2, 0), partial, lambda: False)
    assert partial == {"partial_hex": "", "expected_bytes": 5}


@pytest.mark.parametrize("dt,n", [(0.5, 20), (1, 10), (2, 5)])
def test_extended_mode5_matches_frozen_native_primary(dt, n):
    import struct
    from decimal import Decimal
    from hashlib import sha256

    from voltlab.experiments.long_it_evidence import OBSERVED

    count, _, _, _, divider, digest = OBSERVED[Decimal(str(dt))]
    cfg = dict(ms=int(dt * 1000), count=n, mv=5, charge_pc=200000000)
    plan = it_endpoint.program(cfg)
    assert plan.timing.mode == 5 and plan.channel(COEFF).divider == divider
    # The independently captured full-length vendor packet must be exactly
    # reproduced by restoring only the sample-count words.
    restored = bytearray(plan.request)
    struct.pack_into("<I", restored, 34, count)
    assert sha256(restored).hexdigest() == digest


@pytest.mark.parametrize(
    "charge,values,reasons",
    [
        (".0002", [1e-6] * 20, ["time"]),
        (".000005", [2e-6] * 5, ["charge"]),
    ],
)
def test_extended_mode5_paced_live_receipt(api, monkeypatch, tmp_path, charge, values, reasons):
    d = design(dt=".5", duration="10", charge=charge)
    wire, plan = wirepoints(monkeypatch, d, values)
    assert plan.timing.mode == 5 and plan.channel(COEFF).size == 5
    clock = [0.0]
    read = wire.read

    def paced(n):
        chunk = read(n)
        if wire.started:
            clock[0] += 0.1 * len(chunk)
        return chunk

    monkeypatch.setattr(wire, "read", paced)
    monkeypatch.setattr(we1_check, "perf_counter", lambda: clock[0])
    r = start(api, review(api, d))
    api._session.thread.join(5)
    st = call(api, "poll")
    assert st["state"] == "complete", st
    [(name, (_, x, _, _))], settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and x[-1] == len(values) * 0.5
    trace = name.metadata["WE1 原始记录"]
    assert trace["series"]["endpoint"]["reasons"] == reasons
    assert trace["series"]["readings"][-1]["elapsed_s"] >= len(values) * 0.5 - 0.2
    assert wire.stops == 2 and not wire.steps
    assert settings["plannedDeviceCheck"]["row"] == d
    assert verify(trace).summary()["expected_points"] is None


@pytest.mark.parametrize(
    "ms,digest",
    [
        (11, "7b9311ac6fa9e74151"),
        (29, "975c5ff28833093ed7"),
        (30, "3f061d3276dab63483"),
        (99, "92b1d6c0313f9d216c"),
        (100, "d29d81d68ad8e3c89c"),
        (140, "9beacc39b2e8ec9826"),
        (141, "07cd09d448c39b3dcf"),
        (299, "fd984dcb7b97d8aeef"),
        (300, "3b28827d3b821b4d2e"),
        (999, "75c3d47789ab9fea27"),
        (1000, "136eda300c68057660"),
        (2999, "fa9eb5af182d4d1930"),
        (3000, "c59368b39109a53f78"),
        (9997, "b80e5cdefe7a9bdf13"),
        (9998, "b0903b998b48ef1678"),
        (29993, "a0664a009bd907425f"),
        (29994, "17b53719ca745e6e09"),
        (50000, "17b78f44dad820d75f"),
    ],
)
def test_external_timer_2102_transcript(ms, digest):
    # Native memory replay up to and including slot 26. Range 9 leaves
    # bandwidth differences visible instead of saturating at 6.
    from hashlib import sha256

    p = it_endpoint.native_adc.timed(100, ms, 60000, 9)
    setup = [packet for packet, _ in p.setup]
    setup.insert(17, bytes.fromhex("02000000"))
    assert sha256(b"".join(setup) + p.request).hexdigest().startswith(digest)
    assert p.timing.mode == (4 if ms <= 140 else 5)


def test_it_review_non_preset_time_and_charge(api):
    assert review(api, design(duration="300.1", charge=".1"))["maximumSamples"] == 3001
    assert review(api, design(dt=".333", duration="16.65", charge=".001"))["chargeLimitC"] == 0.001
    assert review(api, design(dt="2", duration="86400"))["program"]["points"] == 43200
    for dt in (0.01, 0.0115, 0.0140001, 50.001, float("nan"), True):
        assert not it_endpoint.valid_interval(dt)


def test_new_fractional_axis_preserves_native_counter_and_legacy(api, monkeypatch, tmp_path):
    import numpy as np

    from voltlab.acquisition.decoders.adc import timed
    from voltlab.workflow import we1_data

    d = design(dt=".333", duration="40.959")
    wire, plan = wirepoints(monkeypatch, d, [4e-6] * 123)
    started = start(api, review(api, d))
    api._session.thread.join(8)
    assert not wire.steps and api._session.state == "complete"
    [(name, (_, x, y, _))], _, _ = sessions.load(tmp_path / started["record"])
    axis = np.arange(1, 124) * 333 / 1000
    native = np.array(list(timed(plan.channel(COEFF))))
    assert native[-1] != axis[-1]
    np.testing.assert_array_equal(x, axis)
    np.testing.assert_array_equal(name.source["原厂累加时间 / s"], native)
    np.testing.assert_array_equal(name.source["按设定间隔积分电量 / C"], np.cumsum(y * 0.333))
    trace = deepcopy(name.metadata["WE1 原始记录"])
    trace.pop("time_axis")
    [(legacy, (_, axis, _, _))] = we1_data.items(verify(trace))
    np.testing.assert_array_equal(axis, native)
    assert "原厂累加时间 / s" not in legacy.source
    trace["time_axis"] = "invalid"
    with pytest.raises(ValueError, match="时间轴"):
        we1_data.items(verify(trace))


@pytest.mark.parametrize("mv", range(-10, 11))
def test_review_every_integer_mv_in_existing_fixed_range(api, monkeypatch, mv):
    from voltlab.acquisition.checks import common, native_adc

    row = design(voltage=f"{mv / 1000:.3f}", dt=".125")
    monkeypatch.setattr(
        "voltlab.desktop.controllers.capture.candidates", lambda: pytest.fail("review opened serial")
    )
    q = review(api, row)
    cfg, _ = we1_plan.resolve(row)
    assert cfg["profile"]["mv"] == mv and cfg["reverse"] == (mv < 0)
    p = we1_check.program(**we1_check.configuration(cfg))
    native = native_adc.timed(mv, 125, 8, common.RANGE)
    assert p.range_code == common.RANGE and p.sensitivity == common.SENSITIVITY
    assert (p.setup, p.request, p.finish) == (native.setup, native.request, native.finish)
    assert int.from_bytes(p.request[4:6], "little") == 32768 + 10 * mv
    assert p.setup[9][0] == bytes.fromhex("03000100") + (32768 + 10 * mv).to_bytes(2, "little")
    assert q["program"]["points"] == 8 and "loadLimits" not in q


@pytest.mark.parametrize("voltage", ["-.011", ".011", "-.0061", ".0061", ".0001"])
def test_fixed_range_rejects_outside_or_off_grid_before_open(api, monkeypatch, voltage):
    monkeypatch.setattr(
        "voltlab.desktop.controllers.capture.candidates",
        lambda: pytest.fail("invalid input opened serial"),
    )
    row = design(voltage=voltage)
    assert not api.call("instrumentPlanReview", {"row": row, "scope": SCOPE})["ok"]


@pytest.mark.parametrize("mv", [-6, 6])
def test_new_grid_capture_vlt_and_restore(api, monkeypatch, tmp_path, mv):
    row = design(voltage=f"{mv / 1000:.3f}")
    wire, plan = wirepoints(monkeypatch, row, [mv * 1e-6] * 10)
    r = start(api, review(api, row))
    api._session.thread.join(5)
    status = call(api, "poll")
    assert status["state"] == "complete", status
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(x) == 10 and x[-1] == pytest.approx(1)
    assert all(v * mv > 0 for v in y)
    trace = name.metadata["WE1 原始记录"]
    assert trace["configuration"]["profile"]["mv"] == mv
    assert verify(trace).plan.request == plan.request
    assert settings["plannedDeviceCheck"]["row"] == row
    (_, ids), use, restored = call(api, "restore", r["record"])
    assert restored == "complete" and ids
    assert call(api, "preview", dict(ids=ids, o=use))
    assert wire.stops == 2 and not wire.steps
