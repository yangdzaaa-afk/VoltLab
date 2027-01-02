"""Continuous sample controls on a synthetic peer. No serial ports are opened."""

from copy import deepcopy
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from tests.desktop import test_sample_sequence as replay
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_route import Replay
from tests.desktop.test_sample_scan import peer, scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition import trailer
from voltlab.experiments import continuous_pause as pause
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, worklist


def test_pause_modes():
    def eligible(method, mode, rate, interval=0.1):
        return pause.available(
            SimpleNamespace(method=method, mode=mode, step=0.001, interval=interval), dict(v=rate)
        )

    assert eligible("CV", 2, 500) and not eligible("CV", 2, 500.001)
    assert eligible("LSV", 6, 5) and not eligible("LSV", 3, 5000)
    assert eligible("i-t", 2, 0, 0.002) and not eligible("i-t", 2, 0, 0.001999)
    for m in ("BE", "CA", "CC", "DPA", "IMP", "CP", "PSA"):
        assert not eligible(m, 4, 0)


NO_MARKER = {"silent", "silentTail", "wrongVersion", "missingIdle", "badRecheck"}


def peer_for_pause(monkeypatch, tech, fault):
    blocked, release, sent = Event(), Event(), Event()
    writes = []

    def setup(row, _):
        binding = Replay(row, None) if tech == "it" else peer(row, None)
        wire = binding.wire
        group = sample_route.resolve(row)[0].reads
        if fault in NO_MARKER or fault in (
            "stop",
            "trip",
            "noMarker",
            "brokenResume",
            "partial",
            "continued",
        ):
            assert wire.events[wire.finish_at - 2 : wire.finish_at] == [
                (b"\x1b", b""),
                (b"\x1b", trailer.MARKER),
            ]
            wire.events[wire.finish_at - 2 : wire.finish_at] = [
                (b"\x1b", b"" if fault == "noMarker" or fault in NO_MARKER else trailer.MARKER)
            ]
        if fault in NO_MARKER:
            i = wire.finish_at - 1
            wire.events[i:i] = wire.events[:3]
            wire.events.extend(wire.events[:3])
            if fault == "silentTail":
                wire.events[i - 1] = (b"\x1b", b"\x55")
            if fault == "wrongVersion":
                req, fw = wire.events[i + 2]
                wire.events[i + 2] = (req, fw[:17] + b"\xa3" + fw[18:])
            if fault == "missingIdle":
                wire.events[i + 7] = (b"\xaa", b"")
            if fault == "badRecheck":
                wire.events[-1] = (wire.events[-1][0], wire.events[-1][1][:-1])
        original, write = wire.read, wire.write

        def read(count):
            if getattr(wire, "streaming", False) and not wire.data and wire.index == 3 * group:
                blocked.set()
                assert release.wait(5)
            if fault == "partial" and sent.is_set() and not wire.data:
                sleep(0.01)
                return b""
            data = original(count)
            if fault == "partial" and b"\x13" in writes and not sent.is_set():
                sent.set()
            return data

        def output(data):
            if data in (b"\x13", b"\x11", b"\x1b"):
                writes.append(data)
            if data == b"\x13":
                assert wire.index == 4 * group
                if fault == "brokenPause":
                    return 0
                if fault == "trip":
                    wire.data.extend(
                        (40110 * sample_route.resolve(row)[0].timing.low).to_bytes(4, "little")
                    )
                elif fault == "partial":
                    wire.data.extend(wire.words[wire.index][:1])
                elif fault == "continued":
                    wire.data.extend(b"".join(wire.words[wire.index :]))
                    wire.index = len(wire.words)
                else:
                    wire.data.extend(b"".join(wire.words[wire.index : wire.index + group]))
                    wire.index += group
                if fault != "partial":
                    sent.set()
                return 1
            if data == b"\x11":
                return 0 if fault == "brokenResume" else 1
            return write(data)

        wire.read, wire.write = read, output
        return binding

    monkeypatch.setattr(replay, "Replay" if tech == "it" else "peer", setup)
    return blocked, release, sent, writes


@pytest.mark.parametrize(
    ("tech", "fault"),
    [
        ("cv", "resume"),
        ("lsv", "stop"),
        ("it", "resume"),
        ("it", "stop"),
        ("it", "brokenPause"),
        ("it", "brokenResume"),
        ("it", "noMarker"),
        *(("it", name) for name in sorted(NO_MARKER)),
        ("cv", "silent"),
        ("lsv", "silent"),
        ("cv", "trip"),
        ("it", "partial"),
        ("it", "continued"),
        ("it", "charge"),
        ("it", "race"),
    ],
)
def test_continuous_pause(api, sample, monkeypatch, tech, fault):
    wires, rows = sample
    if tech != "it":
        rows[0] = scan(tech)
        rows[0]["fields"]["aux"] = "on"
    if fault == "charge":
        rows[0]["fields"]["charge"] = "0.0001"
    blocked, release, sent, writes = peer_for_pause(monkeypatch, tech, fault)
    group = ok(api, "deviceQueueReview", dict(title="pause", samples=rows))
    permit = (
        confirmed(api, group)
        if fault != "charge"
        else ok(
            api,
            "deviceQueueConfirm",
            dict(
                key=group["key"],
                port="COM3",
                firstScope="sample",
                confirmed=True,
                recoveryConfirmed=False,
                acceptChargeEndpoint=True,
            ),
        )
    )
    start = next_(api, permit)
    stream = api._session
    edit = dict(record=start["record"], revision=0, action="pause")
    cutoff = dict(record=start["record"], revision=0, mode="above", value=0.0008)
    try:
        assert blocked.wait(4), stream.error
        assert not api.call("manualPause", dict(edit, record="stale.vlt"))["ok"]
        if fault in ("charge", "race"):
            if fault == "race":
                ok(api, "operatorStop", cutoff)
            assert not api.call("manualPause", edit)["ok"]
            assert stream.view()[1]["capture"]["manualPause"]["cutoff"]
        else:
            assert ok(api, "manualPause", edit)["phase"] == "pausePending"
            assert not api.call("manualPause", edit)["ok"]
            assert not api.call("operatorStop", cutoff)["ok"]
            assert not api.call("manualReverse", dict(record=edit["record"], revision=0, segment=1))["ok"]
            assert not writes
    finally:
        release.set()
    if fault in NO_MARKER or fault in ("resume", "stop", "partial", "noMarker", "brokenResume"):
        try:
            assert sent.wait(3), stream.error
            until = monotonic() + 1
            while (
                stream.count < 5 and fault != "partial" or stream.manual_pause.phase != "held"
            ) and monotonic() < until:
                sleep(0.005)
            status = stream.view()[1]["capture"]["manualPause"]
            assert status["held"] and status["action"] == "resume"
            assert not api.call("operatorStop", cutoff)["ok"]
            if fault in ("resume", "brokenResume"):
                ok(api, "manualPause", dict(edit, revision=status["revision"], action="resume"))
            else:
                stream.request_stop()
        except BaseException:
            stream.request_stop()
            raise
    info, result = finished(api, permit, start)
    assert len(wires) == 1 and stream.trace["closed"]
    if fault in NO_MARKER - {"silent"}:
        assert result["error"] and result["state"] == "stopped"
        assert stream.trace["exit_sequence"] == "pending"
        assert not api.call("deviceQueueAdvance", permit)["ok"]
        assert ("pause_probe" in stream.trace["stop"]) == (fault != "silentTail")
        assert ("pause_recheck" in stream.trace["stop"]) == (fault == "badRecheck")
        return
    if fault in ("noMarker", "brokenPause", "brokenResume", "trip", "continued"):
        assert result["error"] and result["state"] == "stopped", result
        if fault == "continued":
            assert "未确认暂停" in info["error"] and stream.count == stream.total
            assert not api.call("deviceQueueAdvance", permit)["ok"]
        if fault == "trip":
            assert "电流" in info["error"] and "rejected" in stream.trace["series"]
        if fault == "noMarker":
            assert stream.trace["exit_sequence"] == "pending"
            assert writes == [b"\x13", b"\x1b"]
        return
    assert not result["error"], (stream.error, result)
    assert wires[0].at == len(wires[0].events)
    if fault in ("charge", "race"):
        assert writes == [b"\x1b", b"\x1b"]
        return
    group = worklist.load(group["key"])
    step = group["steps"][0]
    items, _, state = sequence_receipt.inspect(group, step, worklist.record_path(step))
    name, (_, x, _, _) = items[0]
    (event,) = name.metadata[pause.FIELD]
    assert (event["requested"], event["after"], event["command"]) == (3, 4, "13")
    if fault == "resume":
        assert state == "complete" and writes == [b"\x13", b"\x11", b"\x1b", b"\x1b"]
        assert event["resume"]["at"] - event["at"] >= 0.09999
        assert len(x) == name.metadata["计划点数"]
        if tech == "it":
            assert x[5] == pytest.approx(0.6)
    else:
        assert state == "stopped" and writes == [b"\x13", b"\x1b"]
        assert "resume" not in event and "stop" in event
        assert len(x) == (4 if fault == "partial" else 5)
        assert not api.call("deviceQueueAdvance", permit)["ok"]
        if fault == "silent":
            receipt = trailer.inspect_sample(stream.trace)
            assert receipt.pause_verified and receipt.marker == 0 and not receipt.tail
            for invalid in ("pre", "post", "queue", "echo", "body", "tail"):
                copy = deepcopy(items)
                trace = copy[0][0].metadata["样品采集核查"]
                stop = trace["stop"]
                if invalid == "pre":
                    del stop["pause_probe"]
                elif invalid == "post":
                    stop["pause_recheck"]["firmware"]["received"] = 25
                elif invalid == "queue":
                    stop["after_esc"] = [1]
                elif invalid == "echo":
                    trace["steps"][-2]["echo"][0]["rx"] = "AA"
                elif invalid == "body":
                    trace["steps"][-3]["request_hex"] = ""
                else:
                    stop.update(trailing_bytes=1, excess_bytes=1, tail_hex="55")
                with pytest.raises(ValueError):
                    sample_bytes.verify(copy)
        else:
            with pytest.raises(ValueError):
                trailer.inspect(stream.trace["stop"])
        forged = deepcopy(stream.trace)
        forged["stop"]["sent"] = 2
        with pytest.raises(ValueError, match="暂停"):
            trailer.inspect_sample(forged)
        if fault == "partial":
            assert trailer.inspect_sample(stream.trace).interrupted == wires[0].words[4][:1]
    for bad in (dict(command="11"), dict(at=999), dict(after=2)):
        forged = deepcopy(items)
        meta = forged[0][0].metadata
        meta[pause.FIELD][0].update(bad)
        meta["样品采集核查"]["series"]["pauses"][0].update(bad)
        with pytest.raises(ValueError, match="暂停"):
            sample_bytes.verify(forged)
