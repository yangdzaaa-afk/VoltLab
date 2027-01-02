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
    series, stop = trace["series"], trace["stop"]
    sample = trace.get("source") == "sample-usb"
    method = series["spec"]["method"] if sample else trace["configuration"]["method"]
    require(state == "incomplete" and method == "CV", "not a rejected CV")
    require(trace["closed"] is True, "port closure not confirmed")
    require(
        trace["exit_sequence"] == "sent"
        or sample
        and series["state"] == "review"
        and trace["exit_sequence"] == "pending",
        "missing exit status",
    )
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
    if sample:
        raw, times = trace["sample_stream"]
        require(len(raw) == 4 * len(times), "sample byte count mismatch")
    else:
        raw, times = bytearray(), []
        for i, row in enumerate(series["readings"], 1):
            data = hex_bytes(row["raw_hex"])
            require(row["index"] == i and len(data) == 4, "not one four-byte conversion per point")
            times.append(row["elapsed_s"])
            raw.extend(data)
    require(
        type(series["received"]) is int and len(times) == series["received"] > 0, "row count mismatch"
    )
    for i, elapsed in enumerate(times):
        require(
            type(elapsed) in (float, int)
            and math.isfinite(elapsed)
            and elapsed >= (times[i - 1] if i else 0),
            "invalid host read times",
        )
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
    delivered = [0, 0]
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
        for i, (submitted, _) in enumerate(intervals):
            if ns <= submitted:
                delivered[i] = limit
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
    # The two snapshots precede the respective writes. USB delivery may
    # precede visibility to the serial driver, so these are lower bounds.
    for i, queued in enumerate((before, mid)):
        require(
            delivered[i] >= len(raw) + queued,
            f"contradictory USB completion and host queue before ESC {i + 1}",
        )
    return dict(
        vlt_state=state,
        exit_sequence=trace["exit_sequence"],
        points=len(times),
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


def _sample_trace(title, x, y):
    """Verify a closed sample-port trace without treating review as a clean exit."""
    from dataclasses import asdict

    from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
    from voltlab.experiments import sample_route
    from voltlab.workflow import sample_bytes, sample_receipt
    from voltlab.workflow.sine_receipt import verify_packets

    meta = title.metadata
    trace = meta["样品采集核查"]
    series = trace["series"]
    stop = trace["stop"]
    require(
        all(
            type(v) in (int, float) and math.isfinite(v) and v >= 0
            for v in (series["last_read_to_stop_ms"], stop["first_esc_write_ms"])
        ),
        "missing or invalid host stop clocks",
    )
    _, program, audit = sample_route.resolve(meta["实验方案"])
    require(
        trace["source"] == "sample-usb"
        and series["load"] == "sample"
        and series["external"] is True
        and series["state"] == "review"
        and title.technique == program["method"] == "CV"
        and program["mode"] == 4
        and not program.get("auxiliaryVoltage")
        and not series.get("partial_hex")
        and not series.get("partial_bytes")
        and not series.get("window_prefix_hex")
        and not any(
            k in series for k in ("failure", "rejected", "manual_reverse", "pauses", "unfinished_sha256")
        )
        and trace["connection_check"]["passed"] is True,
        "not an uninterrupted sample CV with a disputed tail",
    )
    plan = audit["operationalPlan"]
    native = sample_route.adc(plan, ratio=trace["ratio"])
    verify_packets(trace, native, "CV")
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    envelope = sample_route.checked(binding, meta["实验方案"], program)
    rows = trace["calibration"]["rows"]
    (coeff,) = [c for c in rows if c["channel"] == 1 and c["span"] == 10.0]
    spec = sample_route.channel(native, audit, coeff, arithmetic=series["arithmetic"])
    require(
        envelope == trace["envelope"]
        and series["spec"] == asdict(spec)
        and series["request_hex"] == native.request.hex()
        and trace["applied_request_sha256"] == hashlib.sha256(native.request).hexdigest()
        and trace["applied_setup_sha256"]
        == hashlib.sha256(b"".join(p for p, _ in native.setup)).hexdigest()
        and spec.size == meta["每点字节数"] == 4
        and spec.reads == 1
        and len(x) == len(y) == series["received"] == series["conversions"] == spec.length
        and meta["计划点数"] == spec.length
        and stop["format"] == 1
        and stop["replies"] in (["55", "aa"], ["e0e0e0e0e055", "aa"])
        and 400 <= stop["quiet_ms"] <= 3500
        and trace["exit_sequence"]
        == ("sent" if sample_route.scan_tail_predates_stop(trace, native) else "pending"),
        "sample scan, calibration or terminal evidence mismatch",
    )
    sample_receipt._verify_points(
        spec, plan["fields"], title.source, x, y, dict(program, sampleEnvelope=envelope), series
    )
    raw = sample_bytes._words(title, len(x), 4).tobytes()
    return dict(trace, sample_stream=(raw, title.source["主机收到时间 / s"].tolist()))


def read_vlt(path):
    from voltlab.acquisition import we1_record
    from voltlab.workflow import sessions

    [(title, (axis, x, y, _))], settings, state = sessions.load(path, single_input=True)
    if "样品采集核查" in title.metadata:
        require(
            state == "incomplete"
            and axis == "E"
            and "WE1 原始记录" not in title.metadata
            and settings.get("capture", {}).get("origin") == "sample-usb",
            "not a rejected sample CV",
        )
        try:
            return _sample_trace(title, x, y), state
        except (KeyError, TypeError, IndexError, AttributeError) as exc:
            raise ValueError("missing or malformed sample evidence") from exc
    require("WE1 原始记录" in title.metadata, "missing sample or WE1 trace")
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
