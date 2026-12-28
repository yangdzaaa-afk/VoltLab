"""A fake serial adapter tests all exits without opening a real COM device."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.verify.acquisition import link_check
from voltlab.acquisition import link660


@pytest.fixture
def adapter(monkeypatch):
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
            return self.written

        def read(self, count):
            assert count == 1
            return next(self.rx)

    factory.return_value = Fake()
    return factory


ARGS = ["--port", "COM8", "--baud", "115200", "--isolated"]


def test_list_and_missing_confirmation_never_open(adapter, capsys):
    assert link_check.main([]) == 0
    assert json.loads(capsys.readouterr().out) == {"candidates": ["COM8"], "opened": False}
    for args in (ARGS[:-1], ["--isolated"], ["--port", "COM8", "--baud", "9600", "--isolated"]):
        with pytest.raises(SystemExit):
            link_check.main(args)
    assert link_check.main(["--port", "COM9", *ARGS[2:]]) == 1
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
