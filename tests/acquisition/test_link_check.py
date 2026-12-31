"""A fake serial adapter tests all exits without opening a real COM device."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.verify.acquisition import link_check
from voltlab.acquisition import device_gate, link660


@pytest.fixture
def adapter(monkeypatch, tmp_path):
    monkeypatch.setattr(device_gate, "folder", lambda: tmp_path)
    ports = [SimpleNamespace(device="COM8", vid=0x10C4, pid=0xEA60)]
    monkeypatch.setattr(link660.list_ports, "comports", lambda: ports)
    monkeypatch.setattr(link660, "sleep", lambda _: None)
    monkeypatch.setattr(link660, "perf_counter", lambda: 0.0)
    factory = Mock()
    monkeypatch.setattr(link660.serial, "Serial", factory)

    class Fake:
        is_open = False
        queue = iter([0, 0, 0])
        rx = iter([b"\x55", b"\xaa"])
        sent = []
        written = 1

        def __enter__(self):
            assert self.port == "COM8" and not self.dtr and not self.rts
            self.is_open = True
            return self

        def __exit__(self, *_):
            self.is_open = False

        @property
        def in_waiting(self):
            return next(self.queue)

        def write(self, value):
            self.sent.append(value)
            if len(value) == 4:
                return getattr(self, "payload_written", 4)
            return self.written

        def read(self, count):
            if count == 26:
                return self.payload
            assert count == 1
            return next(self.rx)

    factory.return_value = Fake()
    return factory


ARGS = ["--port", "COM8", "--baud", "115200", "--isolated"]
PAYLOAD = b"private-example" + bytes([1]) + bytes.fromhex("089A") + bytes([2, 2, 1, 0, 1, 1, 31, 37])


def test_explicit_firmware_read(adapter, capsys):
    serial = adapter.return_value
    serial.queue = iter([0] * 5)
    serial.payload = PAYLOAD
    assert link_check.main([*ARGS, "--firmware"]) == 0
    result = capsys.readouterr().out
    assert "private" not in result
    assert json.loads(result)["firmware"] == dict(
        version="22.02", revision="2022-10-11", received=26, ms=0
    )
    assert serial.sent == [b"\x55", b"\xaa", bytes([62, 0, 0, 0])] and not serial.is_open


@pytest.mark.parametrize(
    "bad",
    [
        PAYLOAD[:24],
        PAYLOAD[:25],
        PAYLOAD + b"x",
        bytes(26),
        PAYLOAD[:20] + bytes([1, 3]) + PAYLOAD[22:],
        PAYLOAD[:22] + bytes([5, 5]) + PAYLOAD[24:],
        PAYLOAD[:22] + bytes([0, 11]) + PAYLOAD[24:],
    ],
)
def test_firmware_rejects_short_extra_and_invalid_data(adapter, bad, capsys):
    serial = adapter.return_value
    serial.payload = bad
    serial.queue = iter([0] * 5)
    assert link_check.main([*ARGS, "--firmware"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["ok"] and "firmware" not in result and result["closed"]
    assert len(serial.sent) == 3


def test_firmware_never_runs_after_bad_echo(adapter):
    with pytest.raises(SystemExit):
        link_check.main(["--firmware"])
    adapter.assert_not_called()
    serial = adapter.return_value
    serial.rx = iter([b"\x55", b""])
    assert link_check.main([*ARGS, "--firmware"]) == 1
    assert len(serial.sent) == 2 and not serial.is_open


def test_partial_request_is_not_retried(adapter):
    serial = adapter.return_value
    serial.queue = iter([0] * 4)
    serial.payload_written = 2
    assert link_check.main([*ARGS, "--firmware"]) == 1
    assert len(serial.sent) == 3 and not serial.is_open


@pytest.mark.parametrize("queued", [[0, 0, 0, 1], [0, 0, 0, 0, 1]])
def test_duplicate_bytes_cancel_version(adapter, queued):
    serial = adapter.return_value
    serial.queue = iter(queued)
    serial.payload = PAYLOAD
    assert link_check.main([*ARGS, "--firmware"]) == 1
    assert len(serial.sent) == len(queued) - 2 and not serial.is_open


def test_list_and_missing_confirmation_never_open(adapter, capsys):
    assert link_check.main([]) == 0
    assert json.loads(capsys.readouterr().out) == {"candidates": ["COM8"], "opened": False}
    for args in (ARGS[:-1], ["--isolated"], ["--port", "COM8", "--baud", "9600", "--isolated"]):
        with pytest.raises(SystemExit):
            link_check.main(args)
    assert link_check.main(["--port", "COM9", *ARGS[2:]]) == 1
    adapter.assert_not_called()


@pytest.mark.skipif(link660.os.name != "nt", reason="Windows client check")
@pytest.mark.parametrize("state", ["running", "empty", "exit", "timeout"])
def test_process_check_failures_prevent_all_port_opening(adapter, monkeypatch, state):
    from voltlab.acquisition import chi660

    def tasklist(args, **kw):
        assert args[-1] == "IMAGENAME eq chi660*" and kw["timeout"] == 5
        if state == "timeout":
            raise subprocess.TimeoutExpired(args, 5)
        return SimpleNamespace(
            returncode=1 if state == "exit" else 0,
            stdout=b'"CHI660E.exe","1234","Console","1","100 K"' if state == "running" else b"",
        )

    monkeypatch.setattr(link660.subprocess, "run", tasklist)
    with pytest.raises(OSError, match="辰华软件"):
        link660.probe(dict(port="COM8", baud=115200, confirmed=True))
    with pytest.raises(OSError, match="辰华软件"), chi660.isolated("COM8", confirmed=True, trace={}):
        pytest.fail("opened port")
    adapter.assert_not_called()


def test_desktop_probe_includes_actual_timings(adapter, monkeypatch):
    from voltlab.desktop.controllers.planning import probe_port

    monkeypatch.setattr(link660, "perf_counter", iter([0.0, 0.002, 1.0, 1.004]).__next__)
    result = probe_port(None, None, dict(port="COM8", baud=115200, confirmed=True))
    assert result["closed"] and result["port"] == "COM8" and result["baud"] == 115200
    assert result["frames"] == [dict(tx="55", rx="55", ms=2.0), dict(tx="AA", rx="AA", ms=4.0)]


def test_complete(adapter, capsys):
    assert link_check.main(ARGS) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["closed"]
    assert [(f["tx"], f["rx"]) for f in report["frames"]] == [("55", "55"), ("AA", "AA")]
    adapter.assert_called_once_with(port=None, baudrate=115200, timeout=0.110, write_timeout=0.110)


@pytest.mark.skipif(link660.os.name != "nt", reason="Windows port lease")
def test_firmware_probe_cannot_bypass_pending_exit(adapter):
    with device_gate.hold("COM8", dict(closed=True, exit_sequence="pending")):
        pass
    assert device_gate.blocked("COM8")
    assert link_check.main([*ARGS, "--firmware"]) == 1
    assert not adapter.return_value.is_open and not adapter.return_value.sent
    assert device_gate.blocked("COM8")


@pytest.mark.skipif(link660.os.name != "nt", reason="Windows port lease")
def test_stale_we1_recovery_never_opens_or_writes(adapter, monkeypatch):
    from voltlab.acquisition import chi660, we1_check

    monkeypatch.setattr(chi660, "require_idle", lambda: None)
    monkeypatch.setattr(type(adapter.return_value), "__enter__", lambda self: pytest.fail("opened"))
    trace = {"opened": False}
    with pytest.raises(OSError, match="未打开串口"):
        we1_check.recover("COM8", trace=trace)
    assert trace == {"opened": False} and not adapter.return_value.sent


@pytest.mark.parametrize(
    "queue,rx,written,count",
    [
        ([1], [], 1, 0),
        ([0, 1], [b"\x55"], 1, 1),
        ([0, 0, 1], [b"\x55", b"\xaa"], 1, 2),
        ([0], [b"\x54"], 1, 1),
        ([0], [b""], 1, 1),
        ([0], [], 0, 1),
        ([0, 0], [b"\x55", b""], 1, 2),
    ],
)
def test_exit_on_bad_reply_or_queue(adapter, capsys, queue, rx, written, count):
    device = adapter.return_value
    device.queue, device.rx, device.written = iter(queue), iter(rx), written
    assert link_check.main(ARGS) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["ok"] and report["closed"] and report["error"]
    assert not device.is_open and len(device.sent) == count
    adapter.assert_called_once()


def test_late_first_reply(adapter, monkeypatch):
    monkeypatch.setattr(link660, "perf_counter", iter([0.0, 0.111]).__next__)
    assert link_check.main(ARGS) == 1
    assert adapter.return_value.sent == [b"\x55"]
    assert not adapter.return_value.is_open


@pytest.mark.parametrize("mode", ["normal", "other", "psa", "late", "extra"])
def test_only_psa_polls_can_wait_for_a_single_duplicate_before_aa(monkeypatch, mode):
    clock = [0.0]
    monkeypatch.setattr(link660, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(link660, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    class Wire:
        def __init__(self):
            self.tx, self.buf = [], bytearray()
            self.after = None

        @property
        def in_waiting(self):
            if self.after is not None and clock[0] >= self.after:
                self.buf += b"\xaa"
                if mode == "extra":
                    self.buf += b"\xab"
                self.after = None
            return len(self.buf)

        def write(self, value):
            self.tx.append(value)
            if value == b"\x55" or mode == "normal":
                self.buf += value
            else:
                self.buf += b"\x55"
                self.after = 0.2 if mode == "late" else 0.003
            return len(value)

        def read(self, count):
            assert count == 1
            return bytes([self.buf.pop(0)])

    wire = Wire()
    frames = []
    options = dict(frames=frames, psa_monitor=mode not in ("normal", "other"))
    if mode in ("normal", "psa"):
        link660.exchange(wire, **options)
        assert frames[-1]["rx"] == ("55AA" if mode == "psa" else "AA")
    else:
        with pytest.raises((OSError, RuntimeError)):
            link660.exchange(wire, **options)
    assert wire.tx == [b"\x55", b"\xaa"] and clock[0] <= link660.TIMEOUT + 0.002
    if mode == "extra":
        assert wire.buf == b"\xab"


@pytest.mark.parametrize("fault", ["ok", "mismatch", "partial", "caller_disabled", "ordinary"])
def test_monitor_defers_gc_only_until_body_and_restores_on_error(fault):
    import gc

    from voltlab.acquisition import chi660, sample_psa

    before = gc.isenabled()
    try:
        if fault == "caller_disabled":
            gc.disable()
        else:
            gc.enable()
        original = gc.isenabled()
        status = []

        class Wire:
            timeout = link660.TIMEOUT
            data = bytearray()

            @property
            def in_waiting(self):
                return len(self.data)

            def write(self, packet):
                status.append((packet, gc.isenabled()))
                if packet == sample_psa.MONITOR:
                    if fault == "partial":
                        return len(packet) - 1
                    self.data.extend(b"data")
                elif packet == b"\xaa" and fault == "mismatch":
                    self.data.extend(b"\x55\xe0")
                else:
                    self.data.extend(packet)
                return len(packet)

            def read(self, n):
                if n == 4:
                    assert gc.isenabled() is original
                out = bytes(self.data[:n])
                del self.data[:n]
                return out

        s = dict(
            load="sample",
            external=True,
            state="depositing",
            spec=dict(method="i-t" if fault == "ordinary" else "PSA"),
        )
        link = chi660.Link(Wire(), dict(series=s, quiet={}))
        if fault in ("mismatch", "partial"):
            with pytest.raises(OSError):
                link.request(sample_psa.MONITOR, size=4)
            assert s["failed_transaction"]["body_started"] == (fault == "partial")
        else:
            assert link.request(sample_psa.MONITOR, size=4) == b"data"
        assert gc.isenabled() is original
        assert [a for a, _ in status] == [b"\x55", b"\xaa"] + (
            [] if fault == "mismatch" else [sample_psa.MONITOR]
        )
        assert all(active == (fault == "ordinary") for _, active in status)
    finally:
        (gc.enable if before else gc.disable)()
