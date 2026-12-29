"""The only live sensitivity path is the first pair, never a full gain sequence."""

from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660
from voltlab.acquisition.calibration import converter_fields
from voltlab.acquisition.checks import offsets, sensitivity
from voltlab.acquisition.link660 import firmware_fields
from voltlab.acquisition.ocpt_run import _packet

from .test_calibration import full_record
from .test_offsets import COEFF, FW, peer, word


def record():
    data = full_record()
    return converter_fields(data[:4], data)


def steps(left=8.1, right=0.1):
    data = peer().steps
    end = data[-5:]
    out = data[:-5]
    echo = b"\x55\xaa"
    out.extend((echo + p, b"") for p in (_packet(6, 2, 0, 2), _packet(0, 6), _packet(74, 3)))
    for code, value in zip((30113, 32735), (left, right)):
        out.extend(
            [
                (echo + _packet(3, code), b""),
                (echo + offsets.INPUT, b""),
                (echo + offsets.CURRENT, word(value) if isinstance(value, (int, float)) else value),
            ]
        )
        if isinstance(value, bytes) or abs(value) > 9.45:
            break
    out.extend([(echo + _packet(3, 32768), b""), (echo + _packet(74, 1), b"")])
    return out + end


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(chi660, "sleep", lambda t: None)

    def make(data):
        trace = dict(firmware=firmware_fields(FW))
        link = chi660.Link(Replies(data), trace)
        link.calibration = record()
        return link

    return make


@pytest.mark.parametrize(
    "left,right,state",
    [
        (8.1, 0.1, "ok"),
        (-8.1, -0.1, "ok"),
        (5.0, -0.2, "deviation"),
        (9.7, 0.1, "clipped"),
        (1.6, 9.6, "clipped"),
    ],
)
def test_only_two_fixed_levels_with_native_cleanup(run, left, right, state):
    link = run(steps(left, right))
    info = offsets.execute(link, COEFF, low_pair=True)
    assert info["passed"] and not link.port.steps and link.trace["exit_sequence"] == "sent"
    result = link.trace["sensitivity"]
    assert result["state"] == state and result["passed"] == (state == "ok")
    assert len(result["samples"]) == (1 if left > 9.45 else 2)
    assert result == sensitivity.summarize([s["raw"] for s in result["samples"]], record(), info)
    assert link.port.sent[2::3][-7:] == [p for p, _ in (*sensitivity.RESTORE, *offsets.RESTORE)]
    assert 2 not in [s["slot"] for s in link.steps]


def test_offset_deviation_blocks_pair_without_extra_action(run):
    link = run(peer("deviation").steps)
    info = offsets.execute(link, COEFF, low_pair=True)
    assert not info["passed"] and link.trace["exit_sequence"] == "sent" and not link.port.steps
    assert link.trace["sensitivity"] == dict(state="offset", passed=False, result=None, samples=[])


@pytest.mark.parametrize("slot", range(42, 58))
def test_bad_echo_never_retries_or_appends_cleanup_to_unknown_boundary(run, slot):
    link = run(steps())
    original = link.port.read

    def read(n):
        if len(link.steps) - 1 == slot and link.port.phase == 1:
            return b""
        return original(n)

    link.port.read = read
    with pytest.raises((OSError, RuntimeError)):
        offsets.execute(link, COEFF, low_pair=True)
    assert not link.aligned and link.trace["exit_sequence"] == "pending"
    assert len(link.port.sent) == slot * 3 + 1


@pytest.mark.parametrize("data", [b"", bytes(3), b"\xff" * 4])
def test_invalid_accumulator_restores_only_on_intact_response(run, data):
    link = run(steps(data))
    with pytest.raises((ValueError, IOError)):
        offsets.execute(link, COEFF, low_pair=True)
    assert link.aligned == (len(data) == 4)
    assert (link.trace["exit_sequence"] == "sent") == link.aligned
    assert len(link.port.steps) == (0 if link.aligned else 7)


@pytest.mark.parametrize("bad", ["absent", "span", "gain", "raw", "bool", "mismatch"])
def test_bad_calibration_stops_before_setup(run, bad):
    link = run([])
    coeff = dict(COEFF)
    if bad == "absent":
        link.calibration = None
    if bad == "gain":
        link.calibration["dac"][1]["factor"] = 1.1
    if bad == "raw":
        data = bytearray(full_record())
        data[48:56] = bytes(8)
        link.calibration = converter_fields(data[:4], data)
    if bad == "span":
        link.calibration["dac"][1]["span"] = 0.01
    if bad == "mismatch":
        coeff["zero"] = 0.005
    with pytest.raises(ValueError):
        offsets.execute(link, coeff, low_pair=1 if bad == "bool" else True)
    assert not link.port.sent


def test_cli_sensitivity_is_mutually_exclusive_and_requires_isolation(monkeypatch):
    check = Mock()
    monkeypatch.setattr(offsets, "check", check)
    opts = ["--port", "COM8", "--baud", "115200", "--sensitivity"]
    for tail in (
        [],
        ["--isolated", "--offsets"],
        ["--isolated", "--adc"],
        ["--isolated", "--stream"],
        ["--isolated", "--millivolts", "0"],
        ["--isolated", "--points", "3"],
    ):
        with pytest.raises(SystemExit):
            main(opts + tail)
    check.assert_not_called()
    assert main(opts + ["--isolated"]) == 0
    assert check.call_count == 1 and check.call_args.kwargs["low_pair"] is True
