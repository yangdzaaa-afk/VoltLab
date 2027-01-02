import copy
import hashlib
import json
import sys

import pytest

from tests.desktop import test_sample_sequence as replay
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from tools.verify.acquisition import cv_usb_batches as audit
from voltlab.acquisition.trailer import MARKER


def fixture(points, before, excess):
    raw = b"".join(i.to_bytes(4, "little") for i in range(points))
    tail = bytes(range(1, excess + 1)) + MARKER
    trace = dict(
        configuration={"method": "CV"},
        closed=True,
        exit_sequence="sent",
        series={
            "received": points,
            "readings": [
                dict(index=i + 1, raw_hex=raw[4 * i : 4 * i + 4].hex(), elapsed_s=(i + 1) * 0.005)
                for i in range(points)
            ],
        },
        stop=dict(
            format=1,
            sent=2,
            trailing_bytes=len(tail),
            excess_bytes=excess,
            marker_bytes=11,
            partial_bytes=0,
            tail_hex=tail.hex(),
            before_esc=before,
            after_esc=[excess, len(tail)],
        ),
    )
    data = dict(
        schema=1,
        vlt_sha256="synthetic",
        esc=[
            dict(payload_hex="1b", submit_ns=100, complete_ns=120, submit_frame=4, complete_frame=6),
            dict(payload_hex="1b", submit_ns=200, complete_ns=220, submit_frame=8, complete_frame=9),
        ],
        in_complete=[
            dict(frame=1, complete_ns=80, payload_hex=raw[:-4].hex()),
            dict(frame=3, complete_ns=90, payload_hex=(raw[-4:] + tail[:before]).hex()),
            dict(frame=7, complete_ns=150, payload_hex=tail[before:excess].hex()),
            dict(frame=10, complete_ns=230, payload_hex=tail[excess:].hex()),
        ],
    )
    return trace, data


@pytest.mark.parametrize("points,before,excess", [(1400, 9, 12), (7800, 0, 6)])
def test_boundary(points, before, excess):
    trace, data = fixture(points, before, excess)
    report = audit.correlate(trace, "incomplete", data, "synthetic")
    assert report["vlt_state"] == "incomplete"
    assert report["points"] == points
    assert report["usb_last_point_batch"]["bytes_after_last_point"] == before
    assert report["usb_excess_completion_counts"] == {
        "before_first_submit": before,
        "overlaps_first_urb": 0,
        "after_first_complete": excess - before,
    }
    assert report["usb_marker_completion_counts"]["after_first_complete"] == 11


def test_same_host_queue_different_usb_completion():
    trace, data = fixture(7800, 0, 6)
    original = audit.correlate(trace, "incomplete", data, "synthetic")
    data["in_complete"][2].update(frame=2, complete_ns=85)
    # Move the tail bytes into the same early IN completion as last planned point.
    data["in_complete"][1]["payload_hex"] += data["in_complete"][2]["payload_hex"]
    del data["in_complete"][2]
    alternative = audit.correlate(trace, "incomplete", data, "synthetic")
    assert original["host_queue"] == alternative["host_queue"]
    assert original["usb_excess_completion_counts"]["after_first_complete"] == 6
    assert alternative["usb_excess_completion_counts"]["before_first_submit"] == 6


def test_overlap_not_called_before_or_after():
    trace, data = fixture(1400, 9, 12)
    data["in_complete"][2].update(frame=5, complete_ns=100)
    result = audit.correlate(trace, "incomplete", data, "synthetic")
    assert result["usb_excess_completion_counts"]["overlaps_first_urb"] == 3


@pytest.mark.parametrize("esc", [1, 2])
def test_queue_snapshot_requires_enough_usb_bytes_by_each_submission(esc):
    trace, data = fixture(8, 2, 3)
    batches = data["in_complete"]
    if esc == 1:
        # The point arrived, but two bytes seen before ESC have no matching IN completion.
        second = batches[1]["payload_hex"]
        batches[1]["payload_hex"] = second[:-4]
        batches[2]["payload_hex"] = second[-4:] + batches[2]["payload_hex"]
    else:
        batches[2].update(frame=10, complete_ns=225)
        batches[3]["frame"] = 11
    with pytest.raises(ValueError, match=f"ESC {esc}"):
        audit.correlate(trace, "incomplete", data, "synthetic")
    # The exact same timestamp cannot establish ordering.
    batches[2]["complete_ns"] = data["esc"][esc - 1]["submit_ns"]
    batches[2]["frame"] = 5 if esc == 1 else 7
    report = audit.correlate(trace, "incomplete", data, "synthetic")
    assert report["usb_tail_batches"][-2]["relative_to_esc"][esc - 1] == "overlaps_urb"


@pytest.mark.parametrize("damage", ["byte", "truncated", "duplicate", "identity", "esc", "late", "state"])
def test_reject(damage):
    trace, data = fixture(1400, 9, 12)
    state = "incomplete"
    if damage == "byte":
        data["in_complete"][2]["payload_hex"] = "000000"
    elif damage == "truncated":
        data["in_complete"].pop()
    elif damage == "duplicate":
        data["in_complete"][2]["frame"] = 3
    elif damage == "identity":
        data["vlt_sha256"] = "wrong"
    elif damage == "esc":
        data["esc"][0]["payload_hex"] = "55"
    elif damage == "late":
        data["in_complete"][1]["complete_ns"] = 101
    elif damage == "state":
        state = "completed"
    with pytest.raises(ValueError):
        audit.correlate(trace, state, data, "synthetic")


def test_cli_read_only(tmp_path, monkeypatch, capsys):
    trace, data = fixture(1400, 9, 12)
    vlt, usb = tmp_path / "test.vlt", tmp_path / "usb.json"
    vlt.write_bytes(b"synthetic VLT adapter stub")
    digest = hashlib.sha256(vlt.read_bytes()).hexdigest()
    data["vlt_sha256"] = digest
    usb.write_text(json.dumps(data))
    monkeypatch.setattr(audit, "read_vlt", lambda path: (copy.deepcopy(trace), "incomplete"))
    monkeypatch.setattr(sys, "argv", ["cv_usb_batches", str(vlt), str(usb)])
    audit.main()
    assert json.loads(capsys.readouterr().out)["usb_excess_completion_counts"]["before_first_submit"] == 9
    assert hashlib.sha256(vlt.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("before,exit_sequence", [(2, "pending"), (3, "sent")])
def test_sample_vlt_preserves_exit_status(api, sample, monkeypatch, before, exit_sequence):
    """Use the ordinary sample adapter over the existing in-memory serial fixture."""
    from voltlab.workflow import sessions

    wires, rows = sample
    row = replay.scan("cv")
    row["fields"].update(si="1", v="200")
    rows[:] = [row]
    original = replay.peer

    def residual(row, fault):
        link = original(row, fault)
        wire = link.wire
        extra = b"\x01\x02\x03"
        initial = wire.read

        def read(n):
            previous = wire.index
            data = initial(n)
            if previous < wire.index == len(wire.words):
                wire.data.extend(extra[:before])
            return data

        wire.read = read
        wire.events[wire.finish_at - 2] = (b"\x1b", extra[before:])
        return link

    monkeypatch.setattr(replay, "peer", residual)
    group = ok(api, "deviceQueueReview", dict(title="synthetic CV", samples=rows))
    next_(api, confirmed(api, group))
    run = api._session
    run.thread.join(8)
    assert not run.thread.is_alive() and run.state == "error"
    digest = hashlib.sha256(run.path.read_bytes()).hexdigest()
    trace, state = audit.read_vlt(run.path)
    raw = b"".join(wires[0].words)
    _, capture = fixture(run.count, before, 3)
    capture["vlt_sha256"] = digest
    capture["in_complete"][0]["payload_hex"] = raw[:-4].hex()
    last = capture["in_complete"][1]
    last["payload_hex"] = raw[-4:].hex() + last["payload_hex"][8:]
    if before == 3:
        del capture["in_complete"][2]
    report = audit.correlate(trace, state, capture, digest)
    assert report["vlt_state"] == "incomplete" and report["exit_sequence"] == exit_sequence
    assert report["points"] == run.count and report["excess_bytes"] == 3
    # Damage only copies in memory. Never edit the VLT or claim the lock was released.
    items, settings, state = sessions.load(run.path)
    for field in ("clock", "request", "exit", "raw"):
        damaged = copy.deepcopy(items)
        label = damaged[0][0]
        evidence = label.metadata["样品采集核查"]
        if field == "clock":
            del label.source["主机收到时间 / s"]
        elif field == "request":
            evidence["series"]["request_hex"] = ""
        elif field == "exit":
            evidence["steps"][-1]["complete"] = False
        else:
            label.source["原码字节 1–4 / LE"][0] += 1000
        monkeypatch.setattr(sessions, "load", lambda *args, **kw: (damaged, settings, state))
        with pytest.raises(ValueError):
            audit.read_vlt(run.path)
    assert hashlib.sha256(run.path.read_bytes()).hexdigest() == digest
