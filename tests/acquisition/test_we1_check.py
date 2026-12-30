"""Exercise the external driver against bytes, without a serial port."""

import json
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.fixtures.we1 import COEFF, simulate, synthetic, word
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660
from voltlab.acquisition import we1_check as w
from voltlab.acquisition.we1_record import verify
from voltlab.workflow import sessions
from voltlab.workflow.we1_import import convert


@pytest.fixture
def simulated(monkeypatch):
    return simulate(monkeypatch)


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


@pytest.mark.parametrize("tail", [b"", b"\xe0" * 36])
def test_psa_monitor_keeps_port_configuration_and_retains_bad_reply(monkeypatch, tail):
    request = w.ocpt_run._packet(7, 0, 9999)
    body = (32768 * 9999).to_bytes(4, "little")

    class FixedDcb(Replies):
        @property
        def timeout(self):
            return chi660.TIMEOUT

        @timeout.setter
        def timeout(self, _):
            pytest.fail("SetCommState during PSA monitor exchange")

        def __init__(self):
            self.steps = [(b"\x55\xaa" + request, body + tail)]
            self.sent, self.rx, self.phase = [], bytearray(), 0

        def read(self, n):
            return super().read(1 if n <= 4 else n)

    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    port = FixedDcb()
    link = chi660.Link(port, {"series": {"external": True, "spec": {"method": "PSA"}}})

    def read():
        return link.request(request, size=4, wait_ms=1, timeout=0.55)

    if tail:
        with pytest.raises(OSError, match="额外数据"):
            read()
        assert not link.aligned
        with pytest.raises(OSError, match="边界"):
            link.request(w.ocpt_run._packet(1))
        assert link.steps[0]["extra_bytes"] == len(tail)
        assert link.steps[0]["extra_prefix_hex"] == tail[:32].hex()
    else:
        assert read() == body and link.aligned
    assert port.sent == [b"\x55", b"\xaa", request]
    assert link.steps[0]["chunks"] == 4
    assert link.steps[0]["reply_hex"] == body.hex()
    assert [r["rx"] for r in link.steps[0]["echo"]] == ["55", "AA"]


@pytest.mark.parametrize("field", ["echo", "reply_hex", "bytes", "extra_bytes"])
def test_psa_monitor_wire_evidence_is_checked(simulated, field):
    trace = synthetic(simulated, "PSA")
    verify(trace)
    monitor = next(s for s in trace["steps"] if s["slot"] == 7)
    monitor[field] = [] if field == "echo" else 0
    with pytest.raises(ValueError, match="实际传输"):
        verify(trace)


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
    def isolated(port, *, confirmed, trace, recover):
        assert port == "COM3" and confirmed is True and recover is True
        trace["closed"] = False
        yield link
        trace["closed"] = True

    monkeypatch.setattr(w, "isolated", isolated)
    assert w.main(["--recover-after-power-cycle", "--port", "COM3", "--we1-connected"]) == 0
    assert [p for p, _ in requests] == [p for p, _ in w.galvanostatic.finish()]
    assert '"exit_sequence": "sent"' in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        ["--recover", "--we1-connected", "--port", "COM3"],
        ["--recover-after-power-cycle", "--port", "COM3"],
        ["--recover-after-power-cycle", "--we1-connected"],
        ["--recover-after-power-cycle", "--we1-connected", "--port", "COM0"],
        *(
            ["--recover-after-power-cycle", "--port", "COM3", "--we1-connected", *extra]
            for extra in (
                ["--method", "CP"],
                ["--reverse"],
                ["--cp-segments", "2"],
                ["--suite"],
                ["--firmware"],
                ["--rde-disconnected"],
            )
        ),
    ],
)
def test_recovery_rejects_missing_confirmation_or_measurement(args, monkeypatch, capsys):
    monkeypatch.setattr(w, "recover", lambda *a, **kw: pytest.fail("device opened"))
    monkeypatch.setattr(w, "acquire", lambda *a, **kw: pytest.fail("measurement"))
    monkeypatch.setattr(w, "probe", lambda *a, **kw: pytest.fail("probe"))
    assert w.main(args) == 1
    assert '"opened": false' in capsys.readouterr().out


def test_recovery_requires_full_flags(monkeypatch):
    monkeypatch.setattr(w, "recover", lambda *a, **kw: pytest.fail("device opened"))
    with pytest.raises(SystemExit) as exc:
        w.main(["--rec", "--we1", "--port", "COM3"])
    assert exc.value.code == 2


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


def test_we1_read_only_firmware_check(monkeypatch, capsys):
    calls = []

    def probe(options, *, trace):
        calls.append(options)
        trace["closed"] = True
        trace["firmware"] = {"version": "22.02"}

    monkeypatch.setattr(w, "probe", probe)
    for extra in ([], ["--we1-connected", "--suite"], ["--we1-connected", "--method", "i-t"]):
        assert w.main(["--firmware", *extra]) == 1
        assert json.loads(capsys.readouterr().out)["opened"] is False
    assert calls == []
    assert w.main(["--we1-connected", "--firmware", "--port", "COM8"]) == 0
    assert calls == [dict(port="COM8", baud=115200, confirmed=True, firmware=True)]
    assert json.loads(capsys.readouterr().out) == {
        "closed": True,
        "firmware": {"version": "22.02"},
        "ok": True,
    }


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
