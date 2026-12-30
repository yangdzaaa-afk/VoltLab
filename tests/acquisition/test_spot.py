"""A port with scripted bytes and deliberately broken transaction boundaries."""

import json
import struct
from types import SimpleNamespace

import pytest

from tools.verify.acquisition import link_check
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660, device_gate, link660, spot

ARGS = ["--port", "COM4", "--baud", "115200", "--isolated", "--ocp"]
FW = b"private!".ljust(16, b"\0") + bytes([8, 154, 2, 2, 1, 0, 1, 1, 0, 0])
ADC = struct.pack("<18I", *[round(32768 * 50000 * (1 + x)) for x in [0] * 4 + [0.9, 0.96] * 2 + [0] * 10])


def frame(slot, *words, reply=b""):
    return b"\x55\xaa" + struct.pack("<" + "H" * (2 + len(words)), slot, len(words), *words), reply


def plan(profile=0):
    return [
        frame(62, reply=FW),
        frame(120, 3),
        frame(112, 136, 4, reply=(1 << 31).to_bytes(4, "little")),
        frame(112, 0, 4, reply=ADC[:4]),
        frame(112, 0, 72, reply=ADC),
        frame(11, 32768),
        frame(6, 3, 0, 3),
        frame(63, reply=bytes([profile])),
        frame(93, 0),
        frame(91, 1),
        frame(92, 1),
        frame(48),
        frame(7, 0 if profile == 3 else 9, 50000, reply=(31768 * 50000).to_bytes(4, "little")),
        frame(92, 0),
        frame(91, 0),
        frame(47),
    ]


class Fake(Replies):
    is_open = False

    def __enter__(self):
        assert self.port == "COM4" and not self.dtr and not self.rts
        self.is_open = True
        return self

    def __exit__(self, *_):
        self.is_open = False


@pytest.fixture
def peer(monkeypatch, tmp_path):
    port = Fake(plan())

    def create(**kwargs):
        assert kwargs["baudrate"] == 115200 and kwargs["port"] is None
        return port

    monkeypatch.setattr(chi660.serial, "Serial", create)
    # These transaction tests use a scripted port. A real offline vendor
    # process elsewhere on the desktop must not change their inputs.
    monkeypatch.setattr(chi660, "require_idle", lambda: None)
    monkeypatch.setattr(device_gate, "folder", lambda: tmp_path)
    monkeypatch.setattr(
        chi660.list_ports, "comports", lambda: [SimpleNamespace(device="COM4", vid=0x10C4, pid=0xEA60)]
    )
    for module in (chi660, link660):
        monkeypatch.setattr(module, "sleep", lambda t: None)
    return port


def test_busy_vendor_guard_prevents_the_scripted_port_from_opening(peer, monkeypatch, capsys):
    def busy():
        raise OSError("本机辰华软件正在运行，请先退出再连接工作站")

    monkeypatch.setattr(chi660, "require_idle", busy)
    assert link_check.main(ARGS) == 1
    fields = json.loads(capsys.readouterr().out)
    assert "辰华软件正在运行" in fields["error"]
    assert not peer.is_open and not peer.sent
    assert "spot" not in fields and "closed" not in fields


@pytest.mark.parametrize("profile", range(4))
def test_isolated_result(profile, peer, capsys):
    peer.steps = plan(profile)
    assert link_check.main(ARGS) == 0
    result = capsys.readouterr().out
    assert "private" not in result
    fields = json.loads(result)
    assert fields["closed"] and fields["exit_sequence"] == "sent"
    assert fields["spot"]["potential_V"] == 0.30517578125
    assert fields["spot"]["profile"] == profile
    assert len(fields["steps"]) == 15 and all(s["complete"] for s in fields["steps"])
    assert not peer.is_open and not peer.steps


@pytest.mark.parametrize("step", range(16))
@pytest.mark.parametrize("phase", [0, 1, 2])
def test_loss_stops_at_failing_byte(step, phase, peer, capsys):
    send = peer.write

    def fail(value):
        n = len(peer.sent)
        count = send(value)
        if n == step * 3 + phase:
            if phase == 2:
                return count - 1
            peer.rx[0] ^= 1
        return count

    peer.write = fail
    assert link_check.main(ARGS) == 1
    fields = json.loads(capsys.readouterr().out)
    assert not peer.is_open and fields["closed"] and "spot" not in fields
    assert len(peer.sent) == step * 3 + phase + 1


@pytest.mark.parametrize("step", [0, 2, 3, 4, 7, 12])
@pytest.mark.parametrize("problem", ["short", "extra", "invalid"])
def test_bad_read(peer, capsys, step, problem):
    req, rx = peer.steps[step]
    if problem == "short":
        rx = rx[:-1]
    elif problem == "extra":
        rx += b"?"
    else:
        rx = b"\xff" * len(rx)
    peer.steps[step] = (req, rx)
    assert link_check.main(ARGS) == 1
    fields = json.loads(capsys.readouterr().out)
    assert not peer.is_open and fields["closed"] and "spot" not in fields
    if step == 12 and problem == "invalid":
        assert fields["exit_sequence"] == "sent"
    else:
        assert len(peer.sent) == (step + 1) * 3
        assert fields.get("exit_sequence") != "sent"


def test_unknown_device_or_conflicting_options(peer):
    for args in (
        ARGS[:-2] + ["--ocp"],
        ARGS + ["--adc"],
        ARGS + ["--firmware"],
        [*ARGS[:3], "19200", *ARGS[4:]],
    ):
        with pytest.raises(SystemExit):
            link_check.main(args)
    for port, ok in [("COM4", False), ("COM4", 1), ("COM5", True), ("COM", True)]:
        with pytest.raises(ValueError):
            spot.isolated_spot(port, confirmed=ok, trace={})
    assert not peer.sent and not peer.is_open
