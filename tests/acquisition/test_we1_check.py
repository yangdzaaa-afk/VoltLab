"""Exercise the external driver against bytes, without a serial port."""

import json
import struct
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from voltlab.acquisition import we1_check as w
from voltlab.acquisition.calibration import converter_fields
from voltlab.acquisition.we1_record import verify
from voltlab.workflow import sessions
from voltlab.workflow.we1_import import convert

COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0, hold_gain=1.02564)


def word(spec, value=0.0):
    scale = getattr(spec, "amplification", 1)
    v = -value * scale if spec.method not in ("i-t", "BE", "HMV") else value / 1e-4
    n = int((32768 + v * 32768 / spec.full_scale) * spec.divider)
    raw = n.to_bytes(max(2, spec.mode), "little")
    if spec.method == "HMV":
        return raw * 2 + b"\0"
    return b"\0" + raw if spec.method in ("CP", "PSA") else raw


@pytest.fixture
def simulated(monkeypatch):
    now = 0.0

    def clock():
        nonlocal now
        now += 0.001
        return now

    monkeypatch.setattr(w, "perf_counter", clock)
    monkeypatch.setattr(w, "sleep", lambda n: None)
    stops = []

    def stop(link, *, abort):
        stops.append(abort)
        link.trace["stop"] = {"excess_bytes": len(link.port.data)}
        link.port.data.clear()

    monkeypatch.setattr(w.ocpt_run, "_stop", stop)

    def make(payload, short=False):
        class Port:
            data = deque(payload)
            timeout = None

            def read(self, n):
                return bytes(
                    self.data.popleft() for _ in range(min(n, 1 if short else n, len(self.data)))
                )

        requests = []

        def request(packet, **kwargs):
            requests.append((packet, kwargs))
            if packet == w.hmv_resistor.UPLOAD:
                assert kwargs["table"] == b"\x00\x80" * 200
                return b"\x80"
            if packet == w.CHECK:
                return (32768 * 50000).to_bytes(4, "little")
            if int.from_bytes(packet[:2], "little") == 7:
                return (32768 * 9999).to_bytes(4, "little")
            return b""

        return SimpleNamespace(port=Port(), trace={}, aligned=True, request=request), requests

    return make, stops


@pytest.mark.parametrize("method", w.METHODS)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("short", [False, True])
def test_complete_and_shutdown_keep_all_raw_words(simulated, method, reverse, short):
    make, stops = simulated
    p = w.program(method, reverse=reverse)
    spec = p.channel(COEFF)
    n = 8 if method == "PSA" else spec.length
    body = word(spec) * n
    if method == "CP":
        body = b"".join(bytes([tag]) + word(spec)[1:] for tag in w.cp_tags(p))
    data = body + (b"\x63" if method in ("CP", "PSA") else b"")
    link, requests = make(data, short)
    w.execute(link, p, COEFF, rde_disconnected=method == "HMV")
    report = link.trace["series"]
    assert report["state"] == "complete" and report["received"] == n
    assert b"".join(bytes.fromhex(r["raw_hex"]) for r in report["readings"]) == body
    assert link.trace["exit_sequence"] == "sent"
    assert stops == [method in ("i-t", "CPCR", "BE")]
    slots = [int.from_bytes(packet[:2], "little") for packet, _ in requests]
    assert slots.count(2) == int(method in ("i-t", "PSA", "HMV"))
    if method == "HMV":
        assert slots.index(50) + 1 == slots.index(2) < slots.index(51)
        assert slots[-2:] == [84, 145]
    else:
        assert not any(s in slots for s in (50, 51, 53))
    for packet, options in requests:
        if int.from_bytes(packet[:2], "little") == 40:
            assert options["wait_ms"] >= 200
    if method in ("CP", "PSA"):
        assert report["terminal_hex"] == "63"
    if method == "CP":
        factory = bytes.fromhex(report["factory_request_hex"])
        request = bytes.fromhex(report["request_hex"])
        assert request[:34] == factory[:34] and request[36:] == factory[36:]
        assert request[34:36] == b"\x02\x00" and factory[34:36] == b"\x01\x00"
    if method == "PSA":
        assert report["monitor"] and all(r["current_A"] == 0 for r in report["monitor"])


@pytest.mark.parametrize("method", w.METHODS)
def test_guard_keeps_offending_word_and_restores(simulated, method):
    make, stops = simulated
    p = w.program(method)
    spec = p.channel(COEFF)
    invalid = word(spec, 200e-6 if method in ("i-t", "BE", "HMV") else 0.06)
    link, _ = make(invalid)
    with pytest.raises(IOError, match="窗口"):
        w.execute(link, p, COEFF, rde_disconnected=method == "HMV")
    report = link.trace["series"]
    assert report["state"] == "interrupted"
    assert report["readings"][0]["raw_hex"] == invalid.hex()
    assert link.trace["exit_sequence"] == "sent" and stops == [True]


@pytest.mark.parametrize("method", ["CP", "PSA"])
def test_missing_terminal_is_not_accepted_as_complete(simulated, method):
    make, stops = simulated
    p = w.program(method)
    raw = word(p.channel(COEFF))
    link, _ = make(raw + raw[:2])
    with pytest.raises(TimeoutError):
        w.execute(link, p, COEFF, rde_disconnected=method == "HMV")
    report = link.trace["series"]
    assert report["received"] == 1 and report["state"] == "interrupted"
    assert report["pending_tag_hex"] == "00" and report["partial_hex"] == raw[1:2].hex()
    assert link.trace["exit_sequence"] == "sent" and stops == [True]


def test_startup_cancel_and_unknown_method_never_launch(simulated, monkeypatch):
    make, stops = simulated
    link, requests = make(b"")
    with pytest.raises(InterruptedError):
        w.execute(link, w.program("CPCR"), COEFF, cancel=lambda: True)
    assert not any(kw.get("stream") for _, kw in requests) and not stops
    monkeypatch.setattr(w, "isolated", lambda *a, **kw: pytest.fail("device opened"))
    for method, connected in (("HMV", True), ("CP", False), ("i-t", 1)):
        with pytest.raises(ValueError):
            w.acquire("COM3", method, we1_connected=connected, trace={})


def test_short_reversed_and_invalid_prefix_are_rejected():
    s = w.program("CP").channel(COEFF)
    with pytest.raises(ValueError):
        w._guard(s, b"\xff" * s.size, 1)
    s = replace(s, channel="I", amplification=1, positive="anodic", codes=(5, 5))
    with pytest.raises(ValueError):
        w._guard(s, word(s), 1)


def test_no_arguments_never_opens_a_port(monkeypatch, capsys):
    monkeypatch.setattr(w, "acquire", lambda *a, **kw: pytest.fail("device opened"))
    assert w.main([]) == 0 and '"opened": false' in capsys.readouterr().out


def test_cp_early_terminal_requires_review_after_shutdown(simulated):
    make, stops = simulated
    spec = w.program("CP").channel(COEFF)
    link, _ = make(word(spec) * 25 + b"\x63")
    with pytest.raises(IOError, match="段数"):
        w.execute(link, w.program("CP"), COEFF)
    assert link.trace["series"]["state"] == "review"
    assert link.trace["series"]["expected_points"] == 50
    assert link.trace["series"]["received"] == 25
    assert link.trace["exit_sequence"] == "sent" and stops == [False]


@pytest.mark.parametrize("segments", [1, 2, 3, 4])
@pytest.mark.parametrize("reverse", [False, True])
def test_cp_segments_and_polarity(simulated, segments, reverse):
    make, _ = simulated
    plan = w.program("CP", reverse=reverse, cp_segments=segments)
    spec = plan.channel(COEFF)
    tags = [(int(reverse) + i // 25) % 2 for i in range(25 * segments)]
    assert w.cp_tags(plan) == tags
    raw = b"".join(bytes([tag]) + word(spec)[1:] for tag in tags)
    link, _ = make(raw + b"\x63", short=True)
    w.execute(link, plan, COEFF)
    series = link.trace["series"]
    assert series["received"] == 25 * segments
    assert int.from_bytes(bytes.fromhex(series["request_hex"])[34:36], "little") == segments


def test_cp_wrong_phase_rejected_even_with_correct_count(simulated):
    make, _ = simulated
    plan = w.program("CP")
    link, _ = make(word(plan.channel(COEFF)) * 50 + b"\x63")
    with pytest.raises(IOError, match="极性"):
        w.execute(link, plan, COEFF)
    assert link.trace["series"]["state"] == "review"
    assert link.trace["exit_sequence"] == "sent"


def test_recovery_only_sends_native_idle_sequence(simulated, monkeypatch, capsys):
    make, _ = simulated
    link, requests = make(b"")

    @contextmanager
    def isolated(port, *, confirmed, trace):
        assert port == "COM3" and confirmed is True
        trace["closed"] = False
        yield link
        trace["closed"] = True

    monkeypatch.setattr(w, "isolated", isolated)
    assert w.main(["--recover", "--we1-connected"]) == 0
    assert [p for p, _ in requests] == [p for p, _ in w.galvanostatic.finish()]
    assert '"exit_sequence": "sent"' in capsys.readouterr().out


@pytest.mark.parametrize("extra", [[], ["--method", "CP"], ["--reverse"]])
def test_recovery_rejects_missing_confirmation_or_measurement(extra, monkeypatch, capsys):
    monkeypatch.setattr(w, "recover", lambda *a, **kw: pytest.fail("device opened"))
    assert w.main(["--recover", *extra]) == 1
    assert '"opened": false' in capsys.readouterr().out


def synthetic(simulated, method="CP", reverse=False):
    make, _ = simulated
    plan = w.program(method, reverse=reverse)
    values = [0.0] * 4 + [9.0, -2.4, -9.0, 2.4] + [0.0] * 10
    raw = struct.pack(
        "<18I", *[round(32768 * 50000 * (1 + x / s)) for x, s in zip(values, (10, 2.5) * 9)]
    )
    cal = converter_fields(raw[:4], raw)
    coeff = dict(cal["rows"][0], hold_gain=w.dac.scale(1.0))
    spec = plan.channel(coeff)
    if method == "CP":
        payload = b"".join(bytes([tag]) + word(spec)[1:] for tag in w.cp_tags(plan)) + b"\x63"
    elif method == "PSA":
        payload = word(spec) * 8 + b"\x63"
    else:
        payload = word(spec) * spec.length
    link, sent = make(payload, short=True)
    w.execute(link, plan, coeff, rde_disconnected=method == "HMV")
    trace = link.trace
    trace.update(
        method=method,
        reverse=reverse,
        ratio=1.0,
        calibration=cal,
        opened=True,
        closed=True,
        schema=w.TRACE_SCHEMA,
        driver_revision=w.DRIVER_REVISION,
        configuration=dict(method=method, reverse=reverse, cp_segments=2),
        firmware=dict(version="22.02", revision="2022-10-11"),
        steps=[
            dict(slot=s, complete=True)
            for s in [112, 112, 112, 63] + [int.from_bytes(p[:2], "little") for p, _ in sent]
        ],
        stop=dict(sent=2 if method in ("i-t", "CPCR", "BE") else 0, excess_bytes=0, trailing_bytes=0),
    )
    return json.loads(json.dumps(trace))


@pytest.mark.parametrize("method", w.METHODS)
@pytest.mark.parametrize("reverse", [False, True])
def test_verify_convert_and_reopen(simulated, tmp_path, method, reverse):
    trace = synthetic(simulated, method, reverse)
    verified = verify(trace)
    path = tmp_path / "run.json"
    path.write_text(json.dumps(trace), encoding="utf-8")
    dst = tmp_path / "run.vlt"
    assert convert(path, dst) == verified.summary()
    data, settings, state = sessions.load(dst)
    assert state == "complete" and settings["basis"] == "original"
    assert settings["capture"]["origin"] == "we1" and not sessions.describe(dst)["internal"]
    assert len(data) == (2 if method == "PSA" else 1)
    name, (_, x, y, _) = data[0]
    assert name.metadata["WE1 原始记录"] == trace
    if method == "HMV":
        assert x.tolist() == list(verified.plan.coordinates())
        for i, sample in enumerate(verified.samples):
            raw = b"".join(
                int(name.source[key][i]).to_bytes(5, "little")
                for key in ("原码字节 1–5 / LE", "原码字节 6–10 / LE")
            )
            assert raw + bytes([int(name.source["状态字节"][i])]) == sample.raw
    else:
        assert x.tolist() == [r.time for r in verified.samples]
    assert y.tolist() == [r.value for r in verified.samples]
    if method == "CPCR":
        assert name.source["设定电流 / mA"][-1] == (-0.01 if reverse else 0.01)
        assert verified.plan.anodic is False
    if method == "PSA":
        assert data[1][1][1].tolist() == [p.time for p in verified.monitor]
    with pytest.raises(FileExistsError):
        convert(path, dst)


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: t.update(closed=False),
        lambda t: t.update(exit_sequence="pending"),
        lambda t: t["steps"].pop(),
        lambda t: t["stop"].update(excess_bytes=1),
        lambda t: t["series"].update(partial_hex="ab"),
        lambda t: t["series"].update(terminal_hex=""),
        lambda t: t["series"].update(pending_tag_hex="01"),
        lambda t: t["series"].update(request_hex="0000"),
        lambda t: t["series"]["readings"][0].update(value=1),
        lambda t: t["series"]["readings"][0].update(tag=1),
        lambda t: t["series"]["readings"][2].update(elapsed_s=0),
        lambda t: t["series"]["readings"].pop(),
        lambda t: t["series"]["spec"].update(divider=1),
        lambda t: t["calibration"]["rows"][0].update(gain=0.5),
        lambda t: t["configuration"].update(cp_segments=3),
        lambda t: t.update(driver_revision=99),
        lambda t: t.update(driver_revision=True),
    ],
)
def test_damaged_record_never_published(simulated, tmp_path, edit):
    trace = synthetic(simulated)
    edit(trace)
    path, dst = tmp_path / "bad.json", tmp_path / "bad.vlt"
    path.write_text(json.dumps(trace), encoding="utf-8")
    with pytest.raises(ValueError):
        convert(path, dst)
    assert not dst.exists()


def test_psa_monitor_and_early_cp_terminal(simulated):
    trace = synthetic(simulated, "PSA")
    trace["series"]["monitor"][0]["current_A"] = 0.01
    with pytest.raises(ValueError, match="沉积"):
        verify(trace)
    trace = synthetic(simulated, "CP")
    trace["series"]["readings"] = trace["series"]["readings"][:25]
    trace["series"]["received"] = 25
    with pytest.raises(ValueError, match="段数"):
        verify(trace)


def test_suite_is_fixed_fail_fast_and_preserves_failed_trace(monkeypatch):
    calls = []
    output = []

    def acquire(port, *, trace, **config):
        calls.append(config)
        trace.update(closed=True, exit_sequence="sent", series={"state": "complete"})
        if len(calls) == 3:
            trace["series"]["state"] = "interrupted"
            raise IOError("broken")

    monkeypatch.setattr(w, "acquire", acquire)
    assert w.run_suite("COM3", we1_connected=True, rde_disconnected=True, emit=output.append) == 1
    assert len(output) == len(calls) == 3 and output[-1]["error"] == "broken"
    assert all(c["rde_disconnected"] is False for c in calls)
    cases = w.suite_cases(include_hmv=True)
    assert len(cases) == 14 and cases[-1]["method"] == "HMV" and cases[-1]["reverse"] is True
    assert len(w.suite_cases()) == 12


def test_suite_cli_never_opens_without_load_confirmation(monkeypatch, capsys):
    monkeypatch.setattr(w, "acquire", lambda *a, **kw: pytest.fail("device opened"))
    assert w.main(["--suite"]) == 1
    assert json.loads(capsys.readouterr().out)["opened"] is False
    assert w.main(["--suite", "--method", "CP", "--we1-connected"]) == 1
    assert json.loads(capsys.readouterr().out)["opened"] is False


def test_hmv_status_and_individual_components_cannot_hide_in_difference():
    spec = w.program("HMV").channel(COEFF)
    raw = word(spec)
    with pytest.raises(IOError):
        w._guard(spec, raw[:-1] + b"\x01", 1)
    # Large equal components have a zero difference and must still fail.
    n = int((32768 + 2 * 32768 / 10) * spec.divider)
    with pytest.raises(IOError):
        w._guard(spec, n.to_bytes(5, "little") * 2 + b"\x00", 1)
    for reply in (0, 87, 129):
        with pytest.raises(ValueError):
            w.check_zero_table(dict(bytes=400, level=32768, reply=reply))


def test_offline_export_reopens_every_psa_channel_and_rejects_damage(simulated, tmp_path, capsys):
    from tools.verify.acquisition.we1_records import main

    source = tmp_path / "run.1.json"
    source.write_text(json.dumps(synthetic(simulated, "PSA")), encoding="utf-8")
    out = tmp_path / "result"
    assert main([str(source), "--output", str(out), "--vlt", "--preview"]) == 0
    row = json.loads((out / "audit.json").read_bytes())[0]
    assert row["csv_roundtrip"] is True and row["preview_channels"] == 2
    assert len(list(out.glob("*.csv"))) == 2
    assert len(list(out.glob("*.vlt"))) == 1
    damaged = json.loads(source.read_bytes())
    damaged["series"]["readings"][0]["value"] = 1
    source.write_text(json.dumps(damaged), encoding="utf-8")
    assert main([str(source), "--output", str(tmp_path / "bad"), "--vlt"]) == 1
    assert not list((tmp_path / "bad").glob("*.vlt"))


def test_complete_pairs_checks_methods_directions_and_cp_segments(simulated, tmp_path, capsys):
    from tools.verify.acquisition.we1_records import main

    source = tmp_path / "run.json"
    source.write_text(json.dumps(synthetic(simulated, "CP")), encoding="utf8")
    assert (
        main([str(source), "--output", str(tmp_path / "result"), "--audit-only", "--require-pairs"]) == 1
    )
    rows = json.loads((tmp_path / "result/audit.json").read_bytes())
    missing = {(r["method"], r["reverse"]) for r in rows if r["status"] == "missing"}
    assert len(missing) == 13 and ("CP", False) not in missing
    assert ("CP", True) in missing and ("HMV", False) in missing


def test_suite_log_is_consumed_without_splitting_or_losing_failed_records(simulated, tmp_path, capsys):
    from tools.verify.acquisition.we1_records import main

    good = synthetic(simulated, "i-t")
    second = synthetic(simulated, "i-t", True)
    bad = dict(opened=False, error="port lost")
    source = tmp_path / "suite.jsonl"
    raw = b"\n".join(json.dumps(x).encode("utf8") for x in (good, second, bad)) + b"\n"
    source.write_bytes(raw)
    out = tmp_path / "export"
    assert main([str(source), "--output", str(out), "--vlt"]) == 1
    rows = json.loads((out / "audit.json").read_bytes())
    assert [r["status"] for r in rows] == ["verified", "verified", "review"]
    assert rows[-1]["device_error"] == "port lost"
    assert len(list(out.glob("*.vlt"))) == 2
    assert source.read_bytes() == raw
    for row in rows[:2]:
        records = list(out.glob(Path(row["file"]).stem + "-*.vlt"))
        data, _, _ = sessions.load(records[0])
        assert data[0][0].metadata["输入文件"] == row["file"]
        assert data[0][0].metadata["原始 JSON SHA-256"] == row["sha256"]


def test_packaging_never_supplies_connection_confirmation(monkeypatch, tmp_path):
    from tools import build_we1_check as build

    calls = []

    def run(command, **options):
        calls.append(command)
        if "PyInstaller" in command:
            folder = Path(options["cwd"]) / "dist"
            folder.mkdir()
            (folder / "VoltLab-WE1.exe").write_bytes(b"fake packaged bytes")
            return SimpleNamespace(returncode=0, stdout=b"")
        return SimpleNamespace(returncode=1 if len(command) > 1 else 0, stdout=b'{"opened":false}')

    monkeypatch.setattr(build.sys, "platform", "win32")
    monkeypatch.setattr(build.subprocess, "run", run)
    result = build.build(tmp_path)
    assert result.is_file() and len(calls) == 4
    assert not any("--we1-connected" in command for command in calls)
    assert not list((tmp_path / "work").iterdir())
