"""Both sides of the remote pipe, including disconnects. No device or network."""

import io
import json
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream as worker
from voltlab.acquisition import chi660, ocpt_run, remote_stream

from .test_ocpt_run import COEFF, GOOD, RATE, Device, N

PORT = "COM8"


def exercise(monkeypatch, stop=None):
    clock = [0.0]
    rows = []
    control = worker.Control()
    port = Device(RATE, N, GOOD * N)
    monkeypatch.setattr(worker, "monotonic", lambda: clock[0])
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda t: None)

    def timer():
        clock[0] += 0.001
        return clock[0]

    monkeypatch.setattr(ocpt_run, "perf_counter", timer)

    def acquire(name, *, confirmed, interval, points, trace, ready, received, cancel):
        assert name == PORT and confirmed is True and (interval, points) == (RATE, N)
        trace["firmware"] = dict(version="22.02", revision="2022-10-11")
        try:
            ocpt_run.execute(
                chi660.Link(port, trace),
                interval,
                ocpt_run.plan(interval, points),
                COEFF,
                ready,
                received,
                cancel,
            )
        finally:
            trace["closed"] = True

    def emit(kind, **fields):
        rows.append(dict(event=kind, **fields))
        if kind == "hello":
            control.consume(b"B" if stop != "hello" else b"S")
        elif kind == "ready":
            control.consume(b"A" if stop != "ready" else b"S")
        elif kind == "point":
            control.consume(b"H")
            if fields["index"] == 3:
                if stop == "heartbeat":
                    clock[0] += 3.1
                elif stop:
                    control.consume({"operator": b"S", "eof": b"", "invalid": b"! "}[stop])

    monkeypatch.setattr(ocpt_run, "acquire", acquire)
    rc = worker.serve(PORT, RATE, N, control, emit)
    assert rc == int(stop in ("heartbeat", "eof", "invalid"))
    if stop in ("hello", "ready"):
        assert port.stops == 0 and len(port.steps) == 39
    else:
        assert not port.steps and port.stops == 2
    return rows


def receive(rows, *, exit_code=0, stop=None, fail=None, internal=None, dt=RATE, count=N):
    trace, samples, specs, keys = {}, [], [], []
    data = b"".join(row if isinstance(row, bytes) else json.dumps(row).encode() + b"\n" for row in rows)
    proc = Mock(stdout=io.BytesIO(data))
    proc.wait.return_value = exit_code
    proc.stdin.write.side_effect = lambda k: keys.append(k) or 1

    def arrived(raw, t):
        if fail:
            raise IOError("磁盘已满")
        samples.append((raw, t))

    try:
        remote_stream.receive(
            proc,
            PORT,
            interval=dt,
            points=count,
            internal=internal,
            trace=trace,
            ready=specs.append,
            received=arrived,
            cancel=lambda: stop is not None and len(samples) >= stop,
        )
    finally:
        proc.stdin.close.assert_called_once()
        assert proc.wait.called
        if fail:
            assert keys[-1] == b"S"
    return trace, samples, specs, keys


def test_success(monkeypatch):
    trace, samples, specs, keys = receive(exercise(monkeypatch))
    assert keys == [b"B", b"A"]
    assert len(specs) == 1 and specs[0].length == N
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    assert trace["series"] == dict(state="complete", received=N)
    assert [x[0] for x in samples] == [GOOD] * N


@pytest.mark.parametrize("stage", ["hello", "ready", "operator", "eof", "heartbeat", "invalid"])
def test_local_shutdown_on_cancel_or_missing_heartbeat(monkeypatch, stage):
    rows = exercise(monkeypatch, stage)
    final = rows[-1]
    before = stage in ("hello", "ready")
    assert final["count"] == (0 if before else 4)
    assert final["closed"] and final["state"] == "cancelled"
    assert final["exit_sequence"] == (None if before else "sent")
    if before or stage == "operator":
        trace, samples, _, keys = receive(rows, stop=final["count"])
        assert keys[-1] == b"S" and len(samples) == final["count"]
        assert trace["remote_stop"] == "operator"
    else:
        with pytest.raises(IOError, match="中断"):
            receive(rows, exit_code=1)


@pytest.mark.parametrize(
    "index,field,value",
    [
        (0, "port", "COM4"),
        (0, "points", 9),
        (0, "version", "obsolete"),
        (1, "spec", {}),
        (1, "firmware", dict(version="22.02")),
        (2, "index", True),
        (3, "index", 0),
        (2, "raw", "ff"),
        (2, "raw", "ffffffff"),
        (3, "elapsed", -1),
        (3, "elapsed", float("nan")),
        (-1, "closed", False),
        (-1, "exit_sequence", None),
        (-1, "state", "cancelled"),
        (-1, "count", 0),
        (-1, "event", "unexpected"),
    ],
)
def test_mismatch_never_completes(monkeypatch, index, field, value):
    rows = exercise(monkeypatch)
    rows[index][field] = value
    with pytest.raises((ValueError, OSError)):
        receive(rows)


@pytest.mark.parametrize(
    "field,value", [("adc_gain", 0.9), ("adc_zero", 0.13), ("divider", 1), ("length", 11)]
)
def test_spec_mismatch(monkeypatch, field, value):
    rows = exercise(monkeypatch)
    rows[1]["spec"][field] = value
    with pytest.raises(ValueError):
        receive(rows)


def test_reject_missing_trailer_extra_events_disk_errors_and_nonzero_exit(monkeypatch):
    rows = exercise(monkeypatch)
    for attempt in (rows[:-1], rows + [rows[-1]], [b"!\n"], [b"!" * 9000], [b"null\n"]):
        with pytest.raises((ValueError, OSError)):
            receive(attempt)
    with pytest.raises(IOError):
        receive(rows, exit_code=1)
    with pytest.raises(IOError, match="磁盘"):
        receive(rows, fail=True)


@pytest.mark.parametrize(
    "args",
    [[], ["--ocp"], ["--ocpt", "--stop-after", "2"], ["--ocpt", "--interval", ".1", "--points", "3001"]],
)
def test_invalid_cli_mode(args):
    with pytest.raises(SystemExit):
        main(["--isolated", "--port", PORT, "--baud", "115200", "--stream", *args])


INTERNAL = dict(method="i-t", mv=5)


def internal_rows(monkeypatch, request=INTERNAL, dt=RATE, count=N, raw=GOOD):
    from dataclasses import asdict

    from voltlab.acquisition import dummy

    control, rows = worker.Control(), []

    def acquire(
        port, *, interval, points, internal, trace, ready, received, confirmed, cancel, load_gate=None
    ):
        assert port == PORT and confirmed is True and internal == request
        check = dummy.resolve(internal, interval, points)
        if dummy.resistor.supported(check):
            from .test_sensitivity import record

            mid = 32768 * 50000
            info = record()
            coeff = info["rows"][0]
            proof = dummy.resistor.assess(
                info["words"], [mid] * 7, [round(mid * 0.19), round(mid * 0.99)], mid, coeff
            )
            assert load_gate is not None and proof["passed"]
        else:
            assert load_gate is None
            coeff = COEFF
            proof = dummy.preflight(
                (32768 * 50000).to_bytes(4, "little"), dict(channel=1, span=10.0, **COEFF), check.mv
            )
        spec = check.channel(coeff)
        trace.update(
            firmware=dict(version="22.02", revision="2022-10-11"), series=dict(spec=asdict(spec))
        )
        ready(spec)
        assert not cancel()
        trace["connection_check"] = proof
        if load_gate is not None:
            assert load_gate(proof) is True
        for i in range(points):
            received(raw, i * interval)
        trace["series"]["state"] = "complete"
        trace.update(closed=True, exit_sequence="sent")

    def emit(kind, **fields):
        rows.append(dict(event=kind, **fields))
        control.consume({"hello": b"B", "ready": b"A", "load": b"L"}.get(kind, b"H"))

    monkeypatch.setattr(dummy, "acquire", acquire)
    assert worker.serve(PORT, dt, count, control, emit, internal=request) == 0
    return rows


def test_internal_header_ready_and_preflight_must_agree(monkeypatch):
    rows = internal_rows(monkeypatch)
    trace, samples, specs, keys = receive(rows, internal=INTERNAL)
    assert keys == [b"B", b"A"] and len(samples) == N and specs[0].method == "i-t"
    assert trace["closed"] and trace["connection_check"]["passed"]
    for choice in (None, dict(method="i-t", mv=-5)):
        with pytest.raises(ValueError, match="条件"):
            receive(rows, internal=choice)
    rows[1]["spec"]["sensitivity"] *= 10
    with pytest.raises(ValueError, match="灵敏度"):
        receive(rows, internal=INTERNAL)
    for value in (None, {"raw": True}, {"raw": -1}, dict(rows[-1]["connection_check"], passed=False)):
        trial = internal_rows(monkeypatch)
        trial[-1]["connection_check"] = value
        with pytest.raises(ValueError, match="启动检查"):
            receive(trial, internal=INTERNAL)


@pytest.mark.parametrize("method", ["DPV", "DNPV", "NPV", "SWV", "DPA", "TPA", "DDPA"])
def test_independent_pulse_words_survive_serialization(monkeypatch, method):
    from voltlab.acquisition import dummy

    request = dict(method=method, width=15, up=False, period_ms=200)
    if method in dummy.amperometric.MEASURED:
        request = dict(method=method, width=10, phase_ms=100, cycles=10, up=False)
    plan = dummy.resolve(request)
    gated = method in dummy.amperometric.MEASURED
    assert dummy.resistor.supported(plan) is gated
    spec = plan.channel(dict(zero=0.0, gain=1.0) if gated else COEFF)
    raw = b"".join(
        (32768 * (spec.divisors[j] if spec.divisors else spec.divider) + 1 + j).to_bytes(width, "little")
        for j, width in enumerate(spec.widths)
    )
    rows = internal_rows(monkeypatch, request, plan.interval, plan.count, raw)
    opts = dict(internal=request, dt=plan.interval, count=plan.count)
    trace, samples, specs, _ = receive(rows, **opts)
    assert specs == [spec] and len(samples) == plan.count
    assert all(buf == raw for buf, _ in samples) and trace["closed"]
    if gated:
        assert rows[2]["event"] == "load" and trace["connection_check"]["kind"] == "internal-1k"
    first = rows[3 if gated else 2]
    first["raw"] = raw.hex()[:-2]
    with pytest.raises(ValueError, match="原码长度"):
        receive(rows, **opts)
    first["raw"] = raw[:-4].hex() + "ffffffff"
    with pytest.raises(ValueError, match="累加范围"):
        receive(rows, **opts)


@pytest.mark.parametrize("method", ["ACV", "SHACV"])
def test_ac_phase_groups_and_cache_verified_on_both_hosts(monkeypatch, method):
    from voltlab.acquisition import dummy

    request = dict(method=method, width=10, frequency=50, up=False)
    p = dummy.resolve(request)
    spec = p.channel(COEFF)
    key = dummy.alternating.identifier(p)
    d = spec.divider * (spec.cycles >> 2)
    raw = (32768 * d + 1).to_bytes(5, "little") * 4 + b"\x00\x80" * 2
    rows = internal_rows(monkeypatch, request, p.interval, p.count, raw)
    opts = dict(internal=request, dt=p.interval, count=p.count)
    with pytest.raises(ValueError, match="参考系数"):
        receive(rows, **opts)
    rows[1]["dac"] = dict(ratio=1.0, dc=[1, 2, 3, 4])
    with pytest.raises(ValueError, match="电位字"):
        receive(rows, **opts)
    from voltlab.acquisition.decoders.adc import single

    ratio = single(1.00016)
    rows[1]["dac"] = dummy.alternating.verification(dummy.alternating.calibrated(p, ratio), ratio)
    for wave in (None, dict(previous=key, selected=99), dict(previous=0, selected=key, verified=key + 1)):
        rows[-1]["wave"] = wave
        with pytest.raises(ValueError, match="波形编号"):
            receive(rows, **opts)
    for wave in (
        dict(previous=key, selected=key, replies=[]),
        dict(previous=0, selected=key, verified=key, replies=[87, 87]),
    ):
        rows[-1]["wave"] = wave
        trace, points, specs, _ = receive(rows, **opts)
        assert trace["wave"] == wave and len(points) == p.count and specs == [spec]
    rows[2]["raw"] = (raw[:15] + b"\xff" * 5 + raw[20:]).hex()
    with pytest.raises(ValueError, match="累加范围"):
        receive(rows, **opts)


@pytest.mark.parametrize("tamper", [False, True])
def test_retain_verified_startup_after_error(monkeypatch, tamper):
    from voltlab.acquisition import dummy

    rows = internal_rows(monkeypatch)
    check = dummy.preflight((30100 * 50000).to_bytes(4, "little"), dict(channel=1, span=10.0, **COEFF), 0)
    assert not check["passed"]
    done = dict(
        rows[-1], error="启动前电位核对未通过", count=0, state="interrupted", connection_check=check
    )
    if tamper:
        check["potential_V"] = 0.01
    trace = {}
    data = b"".join(json.dumps(event).encode() + b"\n" for event in (rows[0], rows[1], done))
    proc = Mock(stdout=io.BytesIO(data))
    proc.wait.return_value = 1
    proc.stdin.write.side_effect = lambda b: len(b)
    with pytest.raises(IOError, match="启动前电位核对"):
        remote_stream.receive(
            proc,
            PORT,
            interval=RATE,
            points=N,
            trace=trace,
            ready=lambda _: None,
            received=lambda *_: pytest.fail("unexpected point"),
            cancel=lambda: False,
            internal=INTERNAL,
        )
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    if tamper:
        assert "connection_check" not in trace
    else:
        assert trace["connection_check"] == check
