"""Detached zero-offset check. No port or mutable calibration in these tests."""

import json
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660
from voltlab.acquisition.checks import offsets as z
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.link660 import VERSION_QUERY, firmware_fields
from voltlab.acquisition.ocpt_run import _packet

FW = bytes(16) + (2202).to_bytes(2, "big") + bytes([2, 2, 1, 0, 1, 1, 0, 0])
COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0)
MID = 32768 * 50000


def word(v):
    return round((32768 + 32768 * v / 10) * 50000).to_bytes(4, "little")


def peer(code=None):
    steps = []

    def send(p, data=b""):
        steps.append((b"\x55\xaa" + p, data))

    def group(pairs):
        for cmd, _ in pairs:
            send(cmd)

    group(z.INITIAL)
    send(chi660.PROFILE_QUERY, bytes([1 if code == "profile" else 0]))
    if code != "profile":
        group(z.FILTER)
        group(z.SETUP)
        send(VERSION_QUERY, FW if code != "firmware" else FW[:16] + b"\x08\x99" + FW[18:])
        if code != "firmware":
            group(z.SWITCH_IN)
            for k in range(1, 7):
                send(_packet(0, k))
                send(z.INPUT)
                if code == "short" and k == 2:
                    send(z.CURRENT, b"\0\0\0")
                    return Replies(steps)
                if code == "invalid" and k == 2:
                    send(z.CURRENT, b"\xff" * 4)
                    break
                if code == "stop" and k == 3:
                    send(z.CURRENT, word(0.2))
                    break
                send(z.CURRENT, word(k * 0.0001 if k != 6 or code != "deviation" else 0.02))
            group(z.SWITCH_OUT)
            if code not in ("invalid", "stop"):
                send(z.INPUT)
                send(z.POTENTIAL, word(-0.005))
                send(_packet(10, 0))
    group(z.RESTORE)
    return Replies(steps)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    trace = dict(firmware=dict(firmware_fields(FW), ms=4.992, received=26))

    def execute(port):
        return z.execute(chi660.Link(port, trace), COEFF)

    return execute, trace


@pytest.mark.parametrize("case", [None, "deviation"])
def test_zero_only(run, case):
    execute, trace = run
    port = peer(case)
    info = execute(port)
    assert not port.steps and not port.rx and trace["exit_sequence"] == "sent"
    assert len(trace["steps"]) == 47
    assert info["passed"] == (case is None)
    assert [s["range"] for s in info["readings"]] == [1, 2, 3, 4, 5, 6, None]
    assert info["readings"][5]["passed"] == (case is None)
    assert info["readings"][-1]["offset_V"] == pytest.approx(-0.005, abs=1e-6)
    assert "offset_prefix" not in trace
    packets = port.sent[2::3]
    for p in packets:
        slot = int.from_bytes(p[:2], "little")
        assert slot in {0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 57, 62, 63, 74, 92, 93, 121, 122, 126}
        if slot in {3, 4, 5, 11}:
            assert int.from_bytes(p[4:6], "little") == 32768
    assert z.summarize([v["raw"] for v in info["readings"]], COEFF) == info


@pytest.mark.parametrize(
    "bad,n", [("firmware", 0), ("profile", 0), ("invalid", 1), ("stop", 3), ("short", 1)]
)
def test_stop_and_restore(run, bad, n):
    execute, trace = run
    port = peer(bad)
    with pytest.raises((ValueError, IOError)):
        execute(port)
    assert not port.steps and "offsets" not in trace
    assert trace["exit_sequence"] == ("pending" if bad == "short" else "sent")
    assert len(trace["offset_prefix"]) == n


@pytest.mark.parametrize(
    "raw",
    [
        MID,
        (MID,) * 7,
        [MID] * 6,
        [MID] * 8,
        [MID] * 6 + [True],
        [MID] * 6 + [-1],
        [MID] * 6 + [65535 * 50000 + 1],
    ],
)
def test_incomplete_or_invalid_response(raw):
    with pytest.raises(ValueError):
        z.summarize(raw, COEFF)


@pytest.mark.parametrize(
    "code,zero,gain,expected",
    [
        (1636237312, -0.0132, 1.016, -7.039918648032994e-11),
        (1657569280, 0.117, 1.04, 1.260867521502007e-09),
    ],
)
def test_cancellation_against_native(code, zero, gain, expected):
    result = z.summarize([code] * 7, dict(COEFF, zero=single(zero), gain=single(gain)))
    assert all(row["offset_V"] == expected for row in result["readings"])


def test_cli_uses_explicit_single_operation(monkeypatch, capsys):
    check = Mock()
    monkeypatch.setattr(z, "check", check)
    opts = ["--port", "COM8", "--baud", "115200", "--offsets"]
    for tail in (
        [],
        ["--isolated", "--imp-check"],
        ["--isolated", "--ocpt"],
        ["--isolated", "--stream"],
        ["--isolated", "--interval", "1"],
        ["--isolated", "--width", "10"],
    ):
        with pytest.raises(SystemExit):
            main(opts + tail)
    check.assert_not_called()
    assert main(opts + ["--isolated"]) == 0
    check.assert_called_once()
    assert check.call_args.args == ("COM8",) and check.call_args.kwargs["confirmed"] is True
    assert json.loads(capsys.readouterr().out)["ok"] is True
