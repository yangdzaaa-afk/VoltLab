"""Charge stops on the sample path retain actual length and the original time budget."""

import pytest

from tests.desktop.test_sample_route import Replay, call, design
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.workflow import sessions


@pytest.mark.parametrize(
    ("sign", "end", "us"),
    [
        (1, 4, 100000),
        (-1, 4, 100000),
        (1, 12, 100000),
        (1, None, 100000),
        (-1, 4, 350),
        (1, 12, 1000),
        (1, 4, 10001),
    ],
)
def test_actual_length_and_endpoint(monkeypatch, tmp_path, sign, end, us):
    row = design()
    row["fields"].update(dt=str(us / 1_000_000), duration=str(us * 12 / 1_000_000))
    native, _, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    words = [
        int((32768 + sign * d) * spec.divider).to_bytes(spec.size, "little")
        for d in [10, -10, 15, 20] + [20] * 8
    ]
    q = 0.0
    qs = []
    for i, b in enumerate(words):
        q = spec.sample(b, i, q).charge
        qs.append(q)
    row["fields"]["charge"] = str(abs(qs[end - 1])) if end else "1"
    peer = Replay(row, None)
    peer.wire.words = words
    api = Api(sample_binding=peer)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    try:
        payload = dict(row=row, scope="sample")
        offer = call(api, "instrumentPlanReview", payload)
        assert offer["maximumSamples"] == 12 and offer["ending"] == "host-it-charge-or-time"
        launch = dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={})
        assert not api.call("instrumentPlanStart", launch)["ok"]
        assert peer.wire.at == 0
        launch.update(
            token=call(api, "instrumentPlanReview", payload)["token"], acceptVariableEndpoint=True
        )
        call(api, "instrumentPlanStart", launch)
        run = api._session
        run.thread.join(7)
        n = end or 12
        assert run.state == "complete", run.error
        assert run.count == n and peer.wire.index == n
        assert run.trace["exit_sequence"] == "sent"
        items, _, state = sessions.load(run.path)
        name, (axis, x, y, _) = items[0]
        assert state == "complete" and len(x) == n and name.metadata["计划点数"] == 12
        assert name.metadata["截止原因"] == ((["charge"] if end else []) + (["time"] if n == 12 else []))
        assert x[-1] == n * us / 1_000_000
        assert name.metadata["截止电量 / C"] == qs[n - 1]
        assert list(name.source["接收累积电量 / C"]) == qs[:n]
    finally:
        api._shutdown()


@pytest.mark.parametrize(
    ("dt", "duration", "n", "host_count", "width"),
    [
        ("0.016", "4096", 256000, 255999, 4),
        ("0.1", "86400", 864000, 863999, 4),
        ("0.25", "65536", 262144, 262144, 5),
        ("0.125", "65536", 524288, 524288, 4),
        ("1", "500000", 500000, 500000, 5),
        ("0.1", "500000", 5000000, 4999999, 4),
        ("0.05", "500000", 10000000, 9999999, 4),
    ],
)
def test_long_duration_request_uses_all_integer_cycles(dt, duration, n, host_count, width):
    from copy import deepcopy
    from struct import unpack_from

    from voltlab.experiments import native_program

    row = design()
    row["fields"].update(dt=dt, duration=duration)
    before = deepcopy(row)
    native, program, audit = sample_route.resolve(row)
    dry = native_program.compile_requests(audit)
    assert row == before and program["previewSetpointV"] == 0.25
    assert program["points"] == dry["points"] == native.timing.count == n
    assert (
        program["timedStorage"]
        == dry["timedStorage"]
        == dict(hostRequestPoints=host_count, hostHistoryRows=256000, sampleBytes=width)
    )
    assert unpack_from("<I", native.request, 34) == (n,)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    assert spec.length == n and spec.size == width


@pytest.mark.parametrize("count", [2**31 - 1, 2**31, 2**32 - 1, 2**32])
def test_it_request_count_is_unsigned_and_never_wraps(count):
    row = design()
    row["fields"].update(dt="0.001", duration=f"{count // 1000}.{count % 1000:03}")
    if count == 2**32:
        with pytest.raises(ValueError, match="点数"):
            sample_route.resolve(row)
        return
    native, program, audit = sample_route.resolve(row)
    assert int.from_bytes(native.request[34:38], "little") == count
    assert audit["nominalPoints"] == program["points"] == count


def test_long_series_still_rejects_partial_period_or_unencodable_count():
    for spacing, duration in (("0.1", "86399.95"), ("0.001", "5000000")):
        row = design()
        row["fields"].update(dt=spacing, duration=duration)
        with pytest.raises(ValueError, match="duration / dt|点数|时长"):
            sample_route.resolve(row)


@pytest.mark.parametrize(
    ("dt", "reason"),
    [("0.0003", "缓冲"), ("0.000351", "50 µs"), ("0.00105", "100 µs"), ("0.009999", "100 µs")],
)
def test_interval_cannot_silently_switch_clock_or_round_up(dt, reason):
    row = design()
    row["fields"].update(dt=dt, duration=f"{float(dt) * 10:.6f}")
    with pytest.raises(ValueError, match=reason):
        sample_route.resolve(row)


@pytest.mark.parametrize(
    ("us", "code", "relay", "gain", "mode"),
    [
        (1, 6, 5, 1, 0),
        (2, 6, 6, 0, 0),
        (8, 7, 6, 1, 0),
        (9, 7, 6, 1, 1),
        (10, 7, 6, 1, 1),
        (15, 7, 7, 0, 1),
        (100, 8, 7, 1, 1),
        (150, 8, 8, 0, 1),
        (300, 12, 9, 1, 1),
    ],
)
def test_buffered_settings_preserve_sensitivity_without_granting_live_execution(
    us, code, relay, gain, mode
):
    from copy import deepcopy
    from struct import unpack_from

    from voltlab.desktop.controllers.plan_status import status
    from voltlab.experiments import native_program

    row = design()
    row["fields"].update(dt=str(us / 1e6), duration=str(us / 1000), sens=f"1e-{code}", charge="0.00001")
    before = deepcopy(row)
    audit = native_program.compile_operating_plan(row)
    review = status(audit, editor=True)
    assert review["encoding"] == "primary" and review["readout"] == "buffered"
    assert review["samplePlan"]["matches"] is False and not review["dispatchable"]
    assert review["points"] == 1000 and review["bufferPoints"] == 262_120
    assert review["mode"] == mode
    native = native_program.adc(audit["operationalPlan"])
    assert unpack_from("<H", native.setup[2][0], 4) == (relay,)
    assert unpack_from("<H", native.setup[3][0], 8) == (gain,)
    assert unpack_from("<H", native.request, 18) == (relay,)
    assert unpack_from("<I", native.request, 34) == (1000,)
    assert row == before
    with pytest.raises(ValueError, match="缓冲"):
        sample_route.resolve(row)


def test_buffer_limit_does_not_silently_double_clock():
    from voltlab.experiments import native_program

    row = design()
    row["fields"].update(dt="0.00001", duration="2.6212")
    report = native_program.compile_requests(native_program.compile_operating_plan(row))
    assert report["points"] == 262120 and report["timedStorage"]["sampleBytes"] == 2
    row["fields"]["duration"] = "2.62121"
    report = native_program.compile_requests(native_program.compile_operating_plan(row))
    assert report["encoding"] == "unmapped" and "262120" in report["reason"]
    assert "bodySha256" not in report


def test_stop_during_sensitive_filter_wait_precedes_electrode_switch(monkeypatch, tmp_path):
    from time import monotonic, sleep

    row = design()
    row["fields"].update(dt="30", duration="90", sens="0.0000001")
    peer = Replay(row, None)
    review = peer.review
    peer.review = lambda r, p: dict(review(r, p), maxCurrentA=0.0000002)
    wire = peer.wire
    at = next(i for i, (p, _) in enumerate(wire.events) if p[:2] == b"\x2e\x00")
    # Expect the complete exit transcript directly after filter settings.
    # No external switch, cell check, stream request or ESC is permitted.
    del wire.events[at + 1 : wire.finish_at]
    api = Api(sample_binding=peer)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    try:
        offer = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        until = monotonic() + 6
        while (
            run.trace.get("series", {}).get("state") != "settling"
            and monotonic() < until
            and run.thread.is_alive()
        ):
            sleep(0.01)
        assert "10 s" in run.view()[1]["waiting"], run.error
        run.request_stop()
        run.thread.join(4)
        assert not run.thread.is_alive() and run.state == "stopped" and not run.error, run.error
        assert wire.at == len(wire.events) and not wire.started and not run.count
        assert run.trace["closed"] and run.trace["exit_sequence"] == "sent"
    finally:
        api._shutdown()


@pytest.mark.parametrize("filter_code", (1, 3, 5, 6, 7))
def test_voltage_check_wait_only_for_slow_disconnected_filter(monkeypatch, filter_code):
    from voltlab.acquisition.checks import common
    from voltlab.acquisition.requests import packet

    waits = []
    monkeypatch.setattr(common, "perf_counter", lambda: sum(waits))
    monkeypatch.setattr(common, "sleep", waits.append)
    setup = ((packet(6, 1, 6, filter_code), 100), (common.CHECK, 0), (packet(2), 18))
    series = {}
    assert common.settle_before_check(setup, series, lambda: False)
    if filter_code in (6, 7):
        assert max(waits) <= 0.025 and sum(waits) == pytest.approx(0.5)
        assert series["preflight_settle_ms"] == 500
    else:
        assert waits == [] and not series
    waits.clear()
    assert common.settle_before_check((setup[2], *setup), {}, lambda: False)
    assert waits == []


@pytest.mark.parametrize("stop", [True, False])
def test_slow_preflight_stop_or_wrong_reading_never_switches_on(monkeypatch, tmp_path, stop):
    from voltlab.acquisition.checks import common

    row = design()
    row["fields"].update(dt="1", duration="5")
    peer = Replay(row, None)
    wire = peer.wire
    at = next(i for i, (pkt, _) in enumerate(wire.events) if pkt == common.CHECK)
    # Stopping before the check omits its handshake. A bad reading must
    # complete exactly once and go directly to the full exit sequence.
    wire.events[at] = common.CHECK, (32768 * 50000).to_bytes(4, "little")
    del wire.events[at - 2 if stop else at + 1 : wire.finish_at]
    api = Api(sample_binding=peer)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    if stop:
        monkeypatch.setattr(common, "sleep", lambda _: api._session.request_stop())
    try:
        offer = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        run.thread.join(6)
        assert not run.thread.is_alive() and wire.at == len(wire.events), run.error
        assert run.trace["series"]["preflight_settle_ms"] == 500
        assert not wire.started and not run.count
        assert run.trace["closed"] and run.trace["exit_sequence"] == "sent"
        if stop:
            assert run.state == "stopped" and "startup_raw_hex" not in run.trace["series"]
        else:
            assert run.state == "error" and "电位核对失败" in run.error
            assert not run.trace["connection_check"]["passed"]
    finally:
        api._shutdown()
