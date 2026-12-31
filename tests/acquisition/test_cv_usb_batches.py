import copy
import hashlib
import json
import sys

import pytest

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
