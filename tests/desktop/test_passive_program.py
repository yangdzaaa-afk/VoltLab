"""External route, independent VLT reopen and rejected/torn ADC words."""

from contextlib import contextmanager
from itertools import count

import pytest

from tests.desktop import test_we1_plan as fixture
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import chi660, ocpt_run, trailer
from voltlab.acquisition import passive_program as adapter
from voltlab.desktop.controllers import capture, planned_capture
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = fixture.api
call = fixture.call


def frame(spec, i, high=False):
    f = spec.at(i)[0] if spec.method == "SSF" else spec
    widths = getattr(f, "widths", (f.size,))
    divisors = getattr(f, "divisors", ()) or (f.divider,) * len(widths)
    if spec.method in ("ACV", "SHACV"):
        divisors = (spec.divider * (spec.cycles >> 2),) * 4 + (1, 1)
    if spec.method == "IPAD":
        divisors = (1, 1, f.divider)
    return b"".join(
        ((32768 + (25000 if high else i % 13 + j)) * d).to_bytes(w, "little")
        for j, (w, d) in enumerate(zip(widths, divisors, strict=True))
    )


def install_peer(monkeypatch, t, p, fault=""):
    spec = p.channel(dict(zero=0.0, gain=1.0))
    # Reuse only the calibration & baseline of the known good CV peer.
    wire = fixture.Wire(fixture.dummy.sweep_check("CV", 10, 20, True), fault)
    del wire.steps[10:]
    hdr = b"\x55\xaa"
    ac = fixture.dummy.alternating
    if t == "ftacv":
        from tests.acquisition.test_calibration import full_record
        from tests.acquisition.test_ft_resistor import words

        wire.steps[1] = (wire.steps[1][0], full_record()[:4])
        wire.steps[2] = (wire.steps[2][0], full_record())
        p = fixture.dummy.ft_resistor.calibrated(p, 1.0, words())
    writes = []
    original = wire.write
    wire.write_timeout = 1

    def write(v):
        if v == b"\x00" and t in ("acv", "shacv"):
            writes.append(1)
            return 1
        if wire.phase == 0 and len(v) >= 4 and writes and isinstance(writes[0], bytes):
            assert writes.pop(0) == v
            return len(v)
        if t == "ftacv" and v == b"\x1b":
            wire.stops += 1
            wire.started = False
            if wire.stops == 2:
                if fault == "we1-repeat":
                    wire.rx += ft_tail + bytes.fromhex("55" + "e0" * 15 + "5555")
                elif p.segments == 1 or fault == "single-tail":
                    wire.rx += bytes.fromhex("55" + "e0" * 15 + "5555")
                elif fault != "missing-tail":
                    wire.rx += (b"\xaa\x7f" if fault == "turn-extra" else b"") + trailer.MARKER
            return 1
        return original(v)

    wire.write = write
    packets = [k for k, d in p.setup]
    packets.insert(
        21
        if t == "ftacv"
        else 19
        if t in ("step", "dnpv", "dpa", "ddpa", "tpa", "ipad", "ssf", "acv", "shacv")
        else 17,
        b"\x02\0\0\0",
    )
    for pkt in packets:
        pre = (32768 * 50000).to_bytes(4, "little")
        if pkt == ac.WAVE_QUERY:
            wire.steps.append((hdr + pkt, bytes(2)))
            for request, table in p.native.tables if t == "ftacv" else ac.tables(p):
                wire.steps.append((hdr + request, b"\x01"))
                writes.append(table)
            key = p.native.key if t == "ftacv" else ac.identifier(p)
            wire.steps.append((hdr + pkt, key.to_bytes(2, "little")))
        elif pkt == ac.PROFILE:
            wire.steps.append((hdr + pkt, bytes(1)))
        else:
            wire.steps.append((hdr + pkt, pre if pkt == fixture.dummy.CHECK else b""))
    wire.launch = p.request
    data = b"".join(
        frame(spec, i) for i in range(4 if fault in ("guard", "short", "stop") else spec.length)
    )
    if fault == "we1-repeat":
        from math import sin, tau

        assert t == "ftacv" and len(data) == 16384
        counts = [
            round(32768 + 350 * sin(tau * i / 128) + (1 if p.up else -1) * min(i, 8192 - i) / 12)
            for i in range(8192)
        ]
        # Phase-zero increments differ on the two ramps. A pooled
        # median of 18 incorrectly rejects a valid 15 on the return.
        if not p.up:
            for i in range(128, 8192, 128):
                counts[i] = counts[i - 1] + (19 if i < 4096 else 15 if i == 4096 else 17)
        counts.insert(4096, counts[4095])
        ft_tail = counts.pop().to_bytes(2, "little")
        data = b"".join(w.to_bytes(2, "little") for w in counts)
    if fault == "guard":
        data += frame(spec, 4, True)
    if fault in ("extra", "short", "stop"):
        data += b"\x71"
    if getattr(p, "turnaround", ()) and len(data) >= spec.size * spec.length:
        split = spec.size * spec.length // 2
        wire.two_stage = True
        wire.steps.append((hdr + p.request, data[:split]))
        if fault == "turn-extra":
            wire.late = bytes([1])
        elif fault != "stop-turn":
            wire.steps.extend((hdr + pkt, b"") for pkt, _ in p.turnaround[:-1])
            wire.launch = p.turnaround[-1][0]
            back = data[split:]
            if fault == "stop-return":
                wire.fault = "stop"
                back = back[: 4 * spec.size + 1]
            wire.steps.append((hdr + wire.launch, back))
    else:
        wire.steps.append((hdr + p.request, data))
    wire.steps.extend((hdr + pkt, b"") for pkt, _ in p.finish)

    @contextmanager
    def fake(port, *, confirmed, trace):
        assert confirmed and port == "COM3"
        trace["firmware"] = dict(version="22.02", revision="2022-10-11")
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(adapter, "isolated", fake)
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda t: None)
    clock = count()
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(clock) * 0.001)
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    return wire, writes


def run(api, monkeypatch, t, fault="", *, fields=None):
    row = design("pulse-" + t)
    if fields:
        row["fields"].update(fields)
    scope = "external-we1-only"
    assert call(api, "instrumentPlanTargets", dict(method=t)) == ["internal-resistor-only", scope]
    offer = call(api, "instrumentPlanReview", dict(row=row, scope=scope))
    p = adapter.resolve(offer["program"]["externalProgram"])
    wire, writes = install_peer(monkeypatch, t, p, fault)
    launch = dict(token=offer["token"], confirmed=True, scope=scope, port="COM3", paper={})
    if fault == "stop-turn":
        original_stop = ocpt_run._stop

        def at_vertex(link):
            original_stop(link)
            api._session.request_stop()

        monkeypatch.setattr(ocpt_run, "_stop", at_vertex)
    call(api, "instrumentPlanStart", launch)
    session = api._session
    if fault in ("stop", "stop-return"):
        assert wire.gate.wait(4)
        session.close()
    session.thread.join(4)
    assert not session.thread.is_alive()
    assert not wire.steps and session.trace.get("closed") and session.trace["exit_sequence"] == "sent", (
        session.error
    )
    assert not api.call("instrumentPlanStart", launch)["ok"]
    if t in ("acv", "shacv"):
        assert writes == [1] * (4 if fault in ("guard", "stop", "short") else p.count), session.error
    return session, wire


@pytest.mark.parametrize("method", sorted(adapter.METHODS))
def test_external(api, monkeypatch, method):
    session, wire = run(api, monkeypatch, method)
    assert not session.error, session.error
    assert wire.stops == (
        2 if method in ("tafel", "dnpv", "dpa", "ddpa", "tpa", "ipad", "acv", "shacv", "ftacv") else 0
    )
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    assert settings["capture"]["origin"] == "we1-program"
    assert len(items[0][1][1]) == session.check.count
    from voltlab.workflow.prefix import visible_name

    cut = [
        (visible_name(title, 2, bookmark=True), (k, x[:2], y[:2], None)) for title, (k, x, y, _) in items
    ]
    verify(cut, settings, "bookmark", prefix=True)
    assert "外接原码 SHA256" not in cut[0][0].metadata
    name = items[-1][0]
    if method == "ftacv":
        stop = name.metadata["停止通信"]
        assert adapter.ft_exit(session.check, "22.02", 8192, stop)
        for bad in [
            dict(stop, quiet_ms=399),
            dict(stop, tail_hex=stop["tail_hex"][:-2] + "56"),
            dict(stop, ft_exit_echo=[]),
            dict(stop, sent=1),
            dict(stop, partial_hex="01", partial_bytes=1),
        ]:
            assert not adapter.ft_exit(session.check, "22.02", 8192, bad)
        assert not adapter.ft_exit(session.check, "22.02", 8191, stop)
    key = next(k for k in name.source if k.startswith("原码"))
    name.source[key] = name.source[key] + 1
    with pytest.raises(ValueError):
        verify(items, settings, state)


@pytest.mark.parametrize("fault", ["short", "guard", "extra", "stop"])
@pytest.mark.parametrize(
    "method,fields",
    [
        ("dpv", None),
        ("dpv", dict(amp="25", si="2")),
        ("dnpv", dict(amp="10", si="2", width1=".04", width2=".06")),
    ],
)
def test_partial(api, monkeypatch, fault, method, fields):
    session, wire = run(api, monkeypatch, method, fault, fields=fields)
    if fault == "stop":
        assert session.trace["stop"]["partial_hex"] == "71" and wire.stops == 2
        assert sessions.load(session.path)[2] == "stopped"
    else:
        assert session.error and sessions.load(session.path)[2] != "complete"
    if fault == "guard":
        assert session.trace["series"]["rejected"]["index"] == 4
    if fault != "extra":
        assert session.count == 4


@pytest.mark.parametrize(
    "tech,fields,key,value",
    [
        ("dnpv", dict(width1=".004", width2=".02", sample=".0011", period=".05"), "脉宽 / ms", 4),
        ("dnpv", dict(amp="10", si="2", width1="0.04", width2="0.06"), "第二脉宽 / ms", 60),
        ("dnpv", dict(ei=".015", ef="-.015", si="3", sample=".0079"), "采样宽度 / ms", 7.9),
        ("dpv", dict(amp="25", si="2"), "脉冲幅度 / mV", 25),
        ("dpv", dict(amp="-25", ei="0.015", ef="-0.015"), "脉冲幅度 / mV", -25),
        ("npv", dict(width="0.04", sample="0.0079", period="0.15"), "脉宽 / ms", 40),
        ("swv", dict(freq="15", ei="-0.012", ef="0.015", si="3"), "频率 / Hz", 15),
    ],
)
def test_variable_pulses(api, monkeypatch, tech, fields, key, value):
    session, wire = run(api, monkeypatch, tech, fields=fields)
    assert not session.error and wire.stops == (2 if tech == "dnpv" else 0)
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    assert len(items) == (3 if tech == "swv" else 1)
    for name, (_, x, y, _) in items:
        assert name.metadata[key] == value
        assert len(x) == len(y) == session.check.count
        assert (x[-1] > x[0]) == session.check.up
    items[-1][0].metadata[key] = value + 1
    with pytest.raises(ValueError, match="脉冲参数"):
        verify(items, settings, state)


@pytest.mark.parametrize(
    "tech,fields,levels,times,channels",
    [
        ("dpa", dict(cleanT="0.1", t1="0.077", t2="0.13", e1="0.006"), [0, 6, -10], [100, 77, 130], 3),
        (
            "ddpa",
            dict(t1="0.029", t2="0.25", t3="0.45", t4="0.387", e3="-0.007"),
            [0, 10, -10, 0, -7, 10],
            [50, 29, 250, 50, 450, 387],
            4,
        ),
        ("tpa", dict(t1="0.1", t2="0.47", t3="0.55", e2="0.003"), [0, 3, 10], [100, 470, 550], 1),
    ],
)
def test_programmed_phases(api, monkeypatch, tech, fields, levels, times, channels):
    session, wire = run(api, monkeypatch, tech, fields=dict(fields, repeat="11"))
    assert not session.error and wire.stops == 2
    items, settings, state = sessions.load(session.path)
    assert state == "complete" and len(items) == channels
    verify(items, settings, state)
    for title, (_, x, y, _) in items:
        assert len(x) == len(y) == 11 and x[-1] == pytest.approx(11 * sum(times) / 1000)
        assert title.metadata["每步时长 / ms"] == times
        assert title.metadata["电位序列 / mV"] == levels
        assert title.metadata["周期 / ms"] == sum(times)
    items[-1][0].metadata["各分量累积除数"][0] += 1
    with pytest.raises(ValueError, match="脉冲参数"):
        verify(items, settings, state)


def test_variable_scan_preview_independent_of_load():
    from voltlab.experiments.bench_program import configuration
    from voltlab.experiments.native_program import compile_requests
    from voltlab.experiments.operating_plan import compile_operating_plan

    row = design("pulse-dpv")
    row["fields"].update(ei="-0.3", ef="0.6", amp="25", si="5")
    result = compile_requests(compile_operating_plan(row))
    assert result["primarySlots"] == [19] and result["points"] == 180
    assert result["dispatchable"] is False
    assert result["bodySha256"] == "c4a5c93f670911914c029a402396f29ff18b03d64bf248044200e4d9e909dfa3"
    with pytest.raises(ValueError, match="夹具"):
        adapter.resolve(configuration("dpv", row["fields"]))
    row = design("pulse-dnpv")
    row["fields"].update(
        ei="-0.12", ef="0.08", si="10", amp="40", width1=".01", width2=".011", sample=".005", period=".1"
    )
    result = compile_requests(compile_operating_plan(row))
    assert result["primarySlots"] == [72] and result["points"] == 20
    assert result["dispatchable"] is False
    with pytest.raises(ValueError, match="夹具"):
        adapter.resolve(configuration("dnpv", row["fields"]))
    row["fields"].update(ei="-.015", ef=".015", amp="11")
    with pytest.raises(ValueError, match="电流保护"):
        adapter.resolve(configuration("dnpv", row["fields"]))
    row = design("pulse-swv")
    row["fields"].update(freq="15", amp="25")
    with pytest.raises(ValueError, match="电流保护"):
        adapter.resolve(configuration("swv", row["fields"]))


@pytest.mark.parametrize("fault", ["short", "stop", "guard"])
def test_incomplete_multiwindow_cycle(api, monkeypatch, fault):
    session, wire = run(
        api, monkeypatch, "ddpa", fault, fields=dict(t1="0.029", t2="0.25", t3="0.45", t4="0.387")
    )
    items, _, state = sessions.load(session.path)
    assert session.count == 4 and wire.stops == 2
    assert len(items) == 4 and all(len(d[1]) == 4 for _, d in items)
    if fault == "stop":
        assert state == "stopped" and session.trace["stop"]["partial_hex"] == "71"
    else:
        assert state != "complete" and session.error


def test_sequence_rechecks_physical_envelope_and_bytes():
    from dataclasses import replace

    from voltlab.acquisition import dummy

    cfg = dict(
        method="DDPA", levels_mv=[0, 10, -10, 0, -7, 10], times_ms=[50, 29, 250, 50, 450, 387], cycles=11
    )
    plan = adapter.resolve(cfg)
    assert dummy.resistor.supported(plan) and plan.settings() == cfg
    assert len(set(plan.divisors)) == 4 and max(plan.divisors) > 65535
    with pytest.raises(ValueError):
        dummy.resistor.supported(replace(plan, request=plan.request[:-2] + bytes([1, 0])))
    cfg["levels_mv"][1] = 500
    assert plan.settings()["levels_mv"][1] == 10
    preview = dummy.amperometric.sequence(cfg)
    assert preview.width == 500
    for resolve in (adapter.resolve, dummy.resolve):
        with pytest.raises(ValueError, match="夹具"):
            resolve(cfg)
    with pytest.raises(ValueError, match="夹具"):
        dummy.resistor.supported(preview)
    for bad in [dict(times_ms=[10, 20, 30]), dict(times_ms=[50] * 5 + [True]), dict(cycles=False)]:
        with pytest.raises(ValueError):
            adapter.resolve(dict(plan.settings(), **bad))


def test_reject_wrong_family():
    with pytest.raises(ValueError):
        adapter.resolve(dict(method="CV", width=10, rate=10, up=True))
    with pytest.raises(ValueError):
        planned_capture.passive(dict(tech="ca"))


@pytest.mark.parametrize("tech,slot", [("swv", 39), ("dpa", 47), ("swv", None)])
def test_exit_handshake_keeps_evidence_and_defers_last_plot(api, monkeypatch, tech, slot):
    from threading import Event

    from voltlab.workflow.prefix import visible_name

    row = design("pulse-" + tech)
    if tech == "swv":
        row["fields"].update(freq="15", ei="-0.012", ef="0.015", si="3")
    else:
        row["fields"].update(cleanT="0.1", t1="0.077", t2="0.13", e1="0.006", repeat="11")
    scope = "external-we1-only"
    offer = call(api, "instrumentPlanReview", dict(row=row, scope=scope))
    p = adapter.resolve(offer["program"]["externalProgram"])
    wire, _ = install_peer(monkeypatch, tech, p)
    entered, release = Event(), Event()
    write = wire.write
    at = slot or 39
    seen = []
    tail = bytes(range(36))

    def inject(data):
        if wire.started or wire.stops:
            if wire.steps and wire.steps[0][0][2:] == ocpt_run._packet(at):
                if data == bytes([170]):
                    entered.set()
                    assert release.wait(5)
                    if slot == 39:
                        seen.append(data)
                        wire.rx += bytes([85])
                        return 1
                if data == ocpt_run._packet(47) and slot == 47:
                    seen.append(data)
                    n = write(data)
                    wire.rx += tail
                    return n
        assert not seen, "no command after failed exchange"
        return write(data)

    wire.write = inject
    call(
        api,
        "instrumentPlanStart",
        dict(token=offer["token"], port="COM3", confirmed=True, scope=scope, paper={}),
    )
    run = api._session
    try:
        assert entered.wait(4), run.error
        poll = call(api, "poll")
        assert poll["state"] == "running" and poll["points"] == p.count
        assert "frame" not in poll and run.preview_deferred
        known = dict(points=poll["points"], revision=poll["revision"])
    finally:
        release.set()
        run.thread.join(4)
    assert not run.thread.is_alive() and run.trace["closed"]
    info = call(api, "poll", known)
    assert info.get("frame") and not run.preview_deferred
    items, settings, state = sessions.load(run.path)
    verify(items, settings, state)
    if not slot:
        assert not wire.steps and state == "complete" and not run.error
        return
    assert state == "incomplete" and run.trace["exit_sequence"] == "pending" and len(seen) == 1
    for name, (_, x, _, _) in items:
        failure = name.metadata["外接通信中断"]
        assert len(x) == p.count and name.metadata["退出序列"] == "未确认"
        assert failure["slot"] == slot and failure["body_started"] is (slot == 47)
        assert failure["previous_slot"] == (11 if slot == 39 else 123)
        assert [(e["tx"], e["rx"]) for e in failure["echo"]] == [
            ("55", "55"),
            ("AA", "55" if slot == 39 else "AA"),
        ]
        assert "外接通信中断" not in visible_name(name, 2, bookmark=True).metadata
        if slot == 47:
            assert failure["extra_bytes"] == len(tail)
            assert failure["extra_prefix_hex"] == tail[:32].hex()
