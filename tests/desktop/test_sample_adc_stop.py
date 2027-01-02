"""A manual stop never hands unfinished ADC words to a curve or the next step."""

import json
from threading import Event

import pytest

from tests.desktop import sample_steps_peer
from tests.desktop import test_sample_sequence as sequence
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_route import Replay, design
from tests.desktop.test_sample_scan import peer, scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sample_receipt, sessions, worklist


def install(monkeypatch, tech, words, tail, *, read_error=False):
    seen = Event()
    step_transcript = sample_steps_peer.transcript
    steps = tech in ("ca", "cc", "step")

    def start(row, fault):
        transport = (
            step_transcript(row, "stop")
            if steps
            else Replay(row, None)
            if tech == "it"
            else peer(row, None)
        )
        wire = transport.wire
        read = wire.read

        def interrupt(size):
            if getattr(wire, "streaming", False) and wire.index == words and not wire.data:
                if not seen.is_set():
                    seen.set()
                    return wire.words[words][:tail]
                if read_error:
                    raise OSError("synthetic partial ADC read failure")
                wire.release.wait(0.01)
                return b""
            return read(size)

        wire.read = interrupt
        return transport

    if steps:
        monkeypatch.setattr(sample_steps_peer, "transcript", start)
    else:
        monkeypatch.setattr(sequence, "Replay" if tech == "it" else "peer", start)
    return seen


@pytest.mark.parametrize(
    "tech,points,spare,tail",
    [
        ("cv", 0, 3, 1),
        ("cv", 1, 2, 3),
        ("lsv", 2, 1, 1),
        ("cv", 2, 0, 0),
        ("it", 0, 0, 1),
        ("it", 1, 0, 2),
        ("ca", 0, 0, 4),
        ("ca", 1, 0, 7),
        ("cc", 1, 0, 1),
        ("step", 1, 0, 3),
    ],
)
def test_stop_keeps_only_full_windows(api, sample, monkeypatch, tech, points, spare, tail):
    calls, rows = sample
    if tech in ("ca", "cc", "step"):
        row = sample_steps_peer.experiment(tech, **({"aux": "on"} if tech == "ca" else {}))
    else:
        row = design() if tech == "it" else scan(tech, tech == "lsv")
    if tech == "cv":
        row["fields"].update(v=".65")
    native, _, _ = sample_route.resolve(row)
    words = points * native.reads + spare
    ready = install(monkeypatch, tech, words, tail)
    rows[:] = [row, design()]
    g = ok(api, "deviceQueueReview", dict(title="Interrupt", samples=rows))
    p = confirmed(api, g)
    launched = next_(api, p)
    assert ready.wait(6), api._session.error
    api._session.request_stop()
    view, result = finished(api, p, launched, stop=True)
    assert not result["error"] and result["state"] == "stopped" and result["done"] == 0, result
    (wire,) = calls
    assert wire.at == len(wire.events) and api._session.trace["closed"]
    assert not api.call("deviceQueueAdvance", p)["ok"]
    stored = worklist.load(g["key"])
    current, pending = stored["steps"]
    assert current["state"] == "stopped" and current["points"] == points and pending["state"] == "pending"
    if points:
        path = worklist.record_path(current)
        items, opt, state = sessions.load(path, single_input=True)
        assert state == "stopped" and opt["conditionsFrom"] == row and len(items[0][1][1]) == points
        trace = items[0][0].metadata["样品采集核查"]
        assert not path.with_suffix(".sample-usb.json").exists()
    else:
        assert not current["file"] and view["capture"]["adcEmpty"]
        diagnostic = api._session.path.with_suffix(".sample-usb.json")
        trace = json.loads(diagnostic.read_text(encoding="utf8"))["trace"]
    series = trace["series"]
    assert series["conversions"] == words
    assert (
        series.get("window_prefix_hex", "") == b"".join(wire.words[points * native.reads : words]).hex()
    )
    assert series["partial_hex"] == wire.words[words][:tail].hex()
    assert trace["exit_sequence"] == "sent"
    assert view["capture"].get("unfinishedBytes", 0) == spare * len(wire.words[0]) + tail
    if points and spare:
        summary = sessions.describe(path)
        original = series["window_prefix_hex"]
        for bad in (
            original[:-2],
            original[:-2] + f"{int(original[-2:], 16) ^ 1:02x}",
            original + wire.words[words].hex() * native.reads,
        ):
            series["window_prefix_hex"] = bad
            with pytest.raises(ValueError, match="采样窗"):
                sample_receipt.inspect(stored, current, items, opt, state, summary)
        series["window_prefix_hex"] = original
        series["conversions"] -= 1
        with pytest.raises(ValueError, match="采样窗"):
            sample_receipt.inspect(stored, current, items, opt, state, summary)


@pytest.mark.parametrize("step,spare", [("1", 0), ("2", 1)])
def test_cv_failed_read_retains_partial_before_escape(api, sample, monkeypatch, step, spare):
    from hashlib import sha256

    calls, rows = sample
    row = scan("cv")
    row["fields"].update(v="200", si=step)
    native = sample_route.resolve(row)[0]
    assert native.timing.mode == 4 and native.reads == 1 + spare
    words = 3 * native.reads + spare
    install(monkeypatch, "cv", words, 2, read_error=True)
    rows[:] = [row, design()]
    g = ok(api, "deviceQueueReview", dict(title="read failure", samples=rows))
    p = confirmed(api, g)
    _, result = finished(api, p, next_(api, p))
    assert result["state"] == "stopped" and "synthetic partial ADC read failure" in result["error"]
    assert result["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]
    (wire,) = calls
    items, _, state = sessions.load(api._session.path)
    assert state == "incomplete" and len(items[0][1][1]) == 3
    trace = items[0][0].metadata["样品采集核查"]
    series = trace["series"]
    assert trace["closed"] and wire.at == len(wire.events)
    assert series["failure"]["message"] == "synthetic partial ADC read failure"
    prefix = b"".join(wire.words[words - spare : words])
    split = wire.words[words][:2]
    assert series.get("window_prefix_hex", "") == prefix.hex()
    assert series["partial_bytes"] == trace["stop"]["partial_bytes"] == len(split)
    assert series["partial_hex"] == trace["stop"]["partial_hex"] == split.hex()
    assert series["unfinished_sha256"] == sha256(prefix + split).hexdigest()
    assert series["conversions"] == words and series["received"] == 3
