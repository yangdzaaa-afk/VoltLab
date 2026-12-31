"""Read-only correlation of a fixed-range CV VLT with normalized USB URB evidence."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from voltlab.acquisition import trailer


def require(ok, message):
    if not ok:
        raise ValueError(message)


def hex_bytes(value):
    require(type(value) is str, "invalid payload")
    try:
        data = bytes.fromhex(value)
    except ValueError:
        raise ValueError("invalid payload") from None
    require(data.hex() == value and bool(data), "noncanonical or empty payload")
    return data


def correlate(trace, state, capture, digest):
    """Exact byte-offset mapping; timings are host USB observations, not firmware clocks."""
    cfg, series, stop = (trace[k] for k in ("configuration", "series", "stop"))
    require(state == "incomplete" and cfg["method"] == "CV", "not a rejected CV")
    require(trace["closed"] is True and trace["exit_sequence"] == "sent", "exit not confirmed")
    require(capture["schema"] == 1 and capture["vlt_sha256"] == digest, "wrong capture/VLT identity")
    receipt = trailer.inspect(stop)
    require(
        receipt.marker and receipt.excess and not receipt.missing and not receipt.interrupted,
        "missing complete observed tail",
    )
    before, (mid, end) = stop["before_esc"], stop["after_esc"]
    require(
        all(type(x) is int for x in (before, mid, end))
        and 0 <= before <= mid == receipt.excess < end == len(receipt.tail),
        "unsupported queue snapshot",
    )
    rows = series["readings"]
    require(type(series["received"]) is int and len(rows) == series["received"] > 0, "row count mismatch")
    raw = bytearray()
    times = []
    for i, row in enumerate(rows, 1):
        data = hex_bytes(row["raw_hex"])
        elapsed = row["elapsed_s"]
        require(row["index"] == i and len(data) == 4, "not one four-byte conversion per point")
        require(
            type(elapsed) in (float, int)
            and math.isfinite(elapsed)
            and elapsed >= (times[-1] if times else 0),
            "invalid host read times",
        )
        times.append(elapsed)
        raw.extend(data)
    # Only exact complete streams, starting at the first conversion, are accepted.
    # No searching for a magic prefix, no decoding or removal of extra conversions.
    target = bytes(raw) + receipt.tail
    batches = capture["in_complete"]
    esc = capture["esc"]
    require(len(esc) == 2, "two distinct ESC URBs required")
    frames = set()
    intervals = []
    for event in esc:
        require(event["payload_hex"] == "1b", "not an ESC-only OUT URB")
        start, finish = event["submit_ns"], event["complete_ns"]
        sf, cf = event["submit_frame"], event["complete_frame"]
        require(
            all(type(x) is int and x >= 0 for x in (start, finish, sf, cf))
            and start <= finish
            and sf < cf
            and sf not in frames
            and cf not in frames,
            "invalid ESC URB interval",
        )
        frames.update((sf, cf))
        intervals.append((start, finish))
    require(
        intervals[0][1] <= intervals[1][0] and esc[0]["complete_frame"] < esc[1]["submit_frame"],
        "unordered ESC URBs",
    )
    offset = 0
    last_ns = last_frame = -1
    tail_batches = []
    last_read_batch = None
    counts = {"before_first_submit": 0, "overlaps_first_urb": 0, "after_first_complete": 0}
    marker_counts = counts.copy()
    for batch in batches:
        ns, frame = batch["complete_ns"], batch["frame"]
        require(
            type(ns) is int
            and type(frame) is int
            and ns >= 0
            and frame > last_frame
            and ns >= last_ns
            and frame not in frames,
            "duplicate or unordered IN completion",
        )
        frames.add(frame)
        last_ns, last_frame = ns, frame
        payload = hex_bytes(batch["payload_hex"])
        limit = offset + len(payload)
        require(
            limit <= len(target) and target[offset:limit] == payload,
            f"USB/VLT byte mismatch at batch frame {frame}, stream offset {offset}",
        )
        if offset <= len(raw) - 1 < limit:
            last_read_batch = {
                "frame": frame,
                "complete_ns": ns,
                "bytes_after_last_point": limit - len(raw),
            }
        marker_start = len(raw) + receipt.excess
        extra = max(0, min(limit, marker_start) - max(offset, len(raw)))
        marker = max(0, limit - max(offset, marker_start))
        if extra or marker:
            labels = []
            for start, finish in intervals:
                labels.append(
                    "before_submit" if ns < start else "after_complete" if ns > finish else "overlaps_urb"
                )
            first_label = dict(
                before_submit="before_first_submit",
                overlaps_urb="overlaps_first_urb",
                after_complete="after_first_complete",
            )[labels[0]]
            counts[first_label] += extra
            marker_counts[first_label] += marker
            tail_batches.append(
                dict(
                    frame=frame,
                    complete_ns=ns,
                    stream_offset=offset,
                    bytes=len(payload),
                    excess_bytes=extra,
                    marker_bytes=marker,
                    relative_to_esc=labels,
                )
            )
        offset = limit
    require(offset == len(target) and last_read_batch is not None, "USB capture truncated")
    require(
        last_read_batch["complete_ns"] <= intervals[0][0],
        "last planned point completion occurs after first ESC submission",
    )
    return dict(
        vlt_state=state,
        points=len(rows),
        excess_bytes=receipt.excess,
        host_queue={"before_esc": before, "after_esc": [mid, end]},
        host_last_read_s=times[-1],
        host_last_read_to_stop_ms=series.get("last_read_to_stop_ms"),
        host_queue_to_first_esc_write_ms=stop.get("first_esc_write_ms"),
        usb_last_point_batch=last_read_batch,
        usb_last_point_batch_to_first_submit_ns=intervals[0][0] - last_read_batch["complete_ns"],
        usb_excess_completion_counts=counts,
        usb_marker_completion_counts=marker_counts,
        usb_tail_batches=tail_batches,
        limitation="URB completion is host-side evidence, not conversion time or physical ESC arrival. "
        "Capture order cannot establish firmware cause. Original VLT remains incomplete.",
    )


def read_vlt(path):
    from voltlab.acquisition import we1_record
    from voltlab.workflow import sessions

    [(title, (_, x, y, _))], _, state = sessions.load(path, single_input=True)
    trace = title.metadata["WE1 原始记录"]
    cfg, series = trace["configuration"], trace["series"]
    require(cfg["method"] == "CV", "not CV")
    plan, _, spec = we1_record.physical(
        "CV",
        cfg["reverse"],
        cfg["cp_segments"],
        trace["ratio"],
        trace["calibration"],
        profile=cfg["profile"],
    )
    require(
        spec.mode == 4
        and spec.size == 4
        and spec.reads == 1
        and series["request_hex"] == plan.request.hex()
        and len(x) == len(y) == series["received"] == spec.length == plan.count,
        "not a complete planned fixed-range mode-4 scan",
    )
    return trace, state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vlt", type=Path)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    digest = hashlib.sha256(args.vlt.read_bytes()).hexdigest()
    trace, state = read_vlt(args.vlt)
    capture = json.loads(args.capture.read_text(encoding="utf-8"))
    report = correlate(trace, state, capture, digest)
    require(hashlib.sha256(args.vlt.read_bytes()).hexdigest() == digest, "VLT changed during audit")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
