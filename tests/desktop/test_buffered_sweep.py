"""Pure slot-13 replay and blocked sample review. No physical port."""

from struct import unpack_from

import pytest

from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_sample_scan import scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import buffered_sweep, native_program, sample_route

COEFF = dict(ratio=1.0, zero=0.0, gain=1.0)


def compile_scan(row):
    audit = sample_route.compile_operating_plan(row)
    return sample_route.adc(audit["operationalPlan"])


@pytest.mark.parametrize("tech", ["cv", "lsv"])
@pytest.mark.parametrize("rate", ["25100", "70000", "500000"])
def test_buffered_preview_only(api, sample, tech, rate):
    calls, rows = sample
    row = scan(tech)
    row["fields"].update(v=rate)
    rows[:] = [row]
    p = native_program.describe(row)
    assert p["encoding"] == "primary" and p["mode"] == 1
    assert p["payloadBytes"] == 2 * p["points"] and p["endByCount"]
    assert not p["liveCurrentProtection"] and not p["dispatchable"]
    if rate == "70000":
        assert p["scanRateVPerS"] == 70.42253112792969
        assert p["intervalS"] == pytest.approx(0.002 / p["scanRateVPerS"], rel=1e-7)
    for method, args in (
        ("deviceQueueReview", dict(title="No output", samples=rows)),
        ("instrumentPlanReview", dict(row=row, scope="sample")),
    ):
        reply = api.call(method, args)
        assert not reply["ok"] and "缓冲回读" in reply["error"]
    assert not calls


@pytest.mark.parametrize("tech", ["cv", "lsv"])
def test_payload_exit_and_overloads_are_independent(tech):
    row = scan(tech)
    row["fields"].update(v="70000")
    p = compile_scan(row)
    n = p.timing.count
    echo = b"\x55\xaa"
    frames = [(echo + body, echo) for body, _ in p.finish]
    raw = b"\x00\x00\xff\xff" + b"\x00\x80" * (n - 2)

    def read(data, ending=frames):
        return buffered_sweep.decode(row, COEFF, p.request, data, exit_frames=ending)

    result = read(raw)
    assert result.state == "payload" and result.exit_frames_match
    assert result.raw == raw and result.overloads == (1, 2)
    assert len(result.points) == len(result.potentials) == n
    assert result.points[-1].index == n and result.points[-1].adc == 32768
    assert result.potentials[0] == pytest.approx(-0.050247 + (0.002 if tech == "cv" else -0.002))
    assert not read(raw, frames[:-1]).exit_frames_match
    assert not read(raw, [*frames[:-1], (frames[-1][0], echo[::-1])]).exit_frames_match
    for cut in (0, 1, 2, len(raw) - 1):
        partial = read(raw[:cut])
        assert partial.state == "partial" and len(partial.points) == cut // 2
        assert partial.remainder == raw[cut // 2 * 2 : cut] and partial.exit_frames_match
    excess = read(raw + echo)
    assert excess.state == "excess" and excess.remainder == echo and excess.points == result.points
    with pytest.raises(ValueError, match="主请求"):
        buffered_sweep.decode(row, COEFF, p.request[:-1], raw)
    row["fields"]["v"] = "6000"
    with pytest.raises(ValueError, match="模式"):
        buffered_sweep.decode(row, COEFF, p.request, raw)


def test_slot_units_range_switch_and_counter():
    row = scan("cv")
    f = row["fields"]
    f.update(v="25099", sens="1e-8")
    assert unpack_from("<6H", compile_scan(row).request, 38) == (40, 140, 1, 10, 2, 1)
    f.update(v="25100")
    assert unpack_from("<6H", compile_scan(row).request, 38) == (400, 1400, 1, 20, 1, 0)
    for rate, relay, gain in (("58999", 8, 0), ("59000", 7, 1)):
        f.update(v=rate)
        p = compile_scan(row)
        assert unpack_from("<H", p.request, 18) == (relay,)
        assert p.setup[2][0][-2:] == bytes([relay, 0])
        assert p.setup[3][0][-2:] == bytes([gain, 0])
    row["ref"]["offset"] = "0"
    f.update(ei="0", el="0", eh="1.024", cl="64", si="1", v="50000")
    assert unpack_from("<2H", compile_scan(row).request, 34) == (0, 1)
    f.update(v="500001")
    assert native_program.describe(row)["encoding"] == "unmapped"
    f.update(v="50000", eh="6.55", el="-6.55", cl="1", si="50")
    assert unpack_from("<6H", compile_scan(row).request, 38) == (32750, 65500, 1, 250, 1, 0)


@pytest.mark.parametrize("tech", ["cv", "lsv"])
def test_design_details(tech):
    from voltlab.desktop.controllers import planning

    row = scan(tech)
    row["fields"].update(v="70000")
    report = planning.preview_wave(None, None, dict(row, paper={}))
    p = report["nativeProgram"]
    assert p["bufferPoints"] and not p["samplePlan"]["matches"]
    assert report["samplePreparation"]["sampleCount"] == p["points"]
    text = p["samplePlan"]["reason"]
    assert "70.422531 V/s" in text and "保护" in text
    assert compile_scan(row).request == bytes.fromhex(text.split("十六进制） ")[1])


@pytest.mark.parametrize("fault", ["complete", "stop", "half", "extra", "exit", "waiting", "timeout"])
@pytest.mark.parametrize("tech", ["cv", "lsv"])
def test_link_to_offline_vlt(tech, fault, tmp_path, monkeypatch):
    from tests.desktop.test_sample_route import Wire
    from voltlab.acquisition import chi660, ocpt_run
    from voltlab.workflow import sessions

    row = scan(tech)
    row["fields"].update(v="70000")
    p = compile_scan(row)
    audit = sample_route.compile_operating_plan(row)
    spec = sample_route.channel(p, audit, COEFF)
    wire = Wire(p, 0, None)
    # Begin at the main exchange. No identification, preconditioning, device
    # selection or rerouting. The synthetic wire is the only transport here.
    wire.at = wire.finish_at - 5
    abort = fault in ("stop", "half", "waiting", "timeout")
    if abort:
        wire.events[wire.finish_at - 1] = (b"\x1b", b"")
    else:
        del wire.events[wire.finish_at - 2 : wire.finish_at]
    if fault == "exit":
        wire.events[-2] = (b"\xaa", b"\x00")
    trace = dict(
        series=dict(load="sample", external=True, spec=dict(method=spec.method, mode=1), received=0)
    )
    link = chi660.Link(wire, trace)
    link.request(p.request, stream=True)
    data = b"\xff\xff" + b"\x00\x80" * (spec.length - 1)
    wire.words = [b"", b""] + [bytes([x]) for x in data]
    raw = bytearray()

    def collect():
        return ocpt_run._collect(
            link,
            spec,
            lambda word, elapsed: raw.extend(word),
            lambda: wire.index == {"half": 9, "stop": 8, "waiting": 1}.get(fault),
        )

    if fault == "timeout":
        wire.words = wire.words[:9]
        with pytest.raises(TimeoutError):
            collect()
        done = False
    else:
        done = collect()
    assert done != abort
    if fault == "extra":
        wire.data.extend(b"\x55\xaa")
    # Exercise the unmodified stop and quiet-line checks using a virtual clock.
    clock = [0.0]
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(ocpt_run, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    ocpt_run._stop(link, abort=not done)
    assert trace["stop"]["sent"] == (2 if abort else 0)
    for packet, delay in p.finish:
        if fault == "exit" and packet == p.finish[-1][0]:
            with pytest.raises(OSError, match="回显"):
                link.request(packet, wait_ms=delay)
            assert not link.aligned
            break
        link.request(packet, wait_ms=delay)
    result = buffered_sweep.decode_link_trace(row, COEFF, trace, bytes(raw))
    assert result.state == ("partial" if abort else "payload")
    assert result.exit_frames_match == (fault != "exit")
    if fault == "waiting":
        assert not result.points and not result.raw
        with pytest.raises(ValueError, match="不足两点"):
            result.traces(synthetic=True)
        return
    assert result.remainder == (b"\x00" if fault in ("half", "timeout") else b"")
    assert result.stop_tail == (b"\x55\xaa" if fault == "extra" else b"")
    assert result.overloads == (1,)
    if fault == "complete":
        trace["steps"][-1]["echo"][1]["rx"] = "55"
        assert not buffered_sweep.decode_link_trace(row, COEFF, trace, raw).exit_frames_match
    items = result.traces(synthetic=True)
    session = sessions.Session(items, {}, 1, folder=tmp_path)
    session.save_analysis()
    restored, _, state = sessions.load(session.path)
    assert state == "complete"
    [(name, (_, x, y, _))] = restored
    assert name.metadata == items[0][0].metadata
    assert name.metadata["设备结束"] == "没有设备确认"
    assert tuple(x) == result.potentials and tuple(y) == tuple(p.value for p in result.points)
    assert name.source["原码字节 1–2 / LE"].astype("<u2").tobytes() == raw
    assert tuple(name.source["接收累积电量 / C"]) == tuple(p.charge for p in result.points)
    trace["series"]["received"] += 1
    with pytest.raises(ValueError, match="已收点数"):
        buffered_sweep.decode_link_trace(row, COEFF, trace, bytes(raw))
