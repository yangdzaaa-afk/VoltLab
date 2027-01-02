"""Recompute a noise measurement before allowing the next step in a queue."""

from dataclasses import asdict
from hashlib import sha256
from types import SimpleNamespace

import numpy as np

from voltlab.acquisition import ocpt_run, sample_ecn, trailer
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.experiments import sample_route

from . import ecn_sample, sample_bytes
from .incoming import measurement


def verify(native, program, audit, items, envelope, summary, state):
    name, (_, x, _, _) = items[0]
    n = len(x)
    trace = name.metadata["样品采集核查"]
    s = trace["series"]
    row = audit["inputPlan"]
    config = LocalBinding(LocalProfile(**trace["sample_profile"]))
    rows = trace["calibration"]["rows"]
    first, _ = native.coefficients(rows)
    plan = native.configure(rows, trace["ratio"], s["reference"])
    spec = plan.spec
    expected_spec = dict(asdict(spec), codes=[])
    stop = trailer.inspect(trace["stop"])
    completed = state == "complete"
    if (
        not 2 <= n <= spec.length
        or completed
        and n != spec.length
        or summary["points"] != n
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
        or trace.get("source") != "sample-usb"
        or trace.get("envelope") != envelope
        or sample_route.checked(config, row, program) != envelope
        or trace.get("opened") is not True
        or trace.get("closed") is not True
        or trace.get("exit_sequence") != "sent"
        or trace["firmware"]["version"] != "22.02"
        or trace["firmware"]["revision"] != "2022-10-11"
        or s.get("load") != "sample"
        or s.get("input_only") is not True
        or s.get("launched") is not True
        or s.get("received") != n
        or s.get("spec") != expected_spec
        or s.get("state") != ("complete" if completed else "cancelled")
        or s.get("baseline") != plan.baseline
        or s.get("request_hex") != plan.request.hex()
        or s.get("quiet_elapsed_s", 0) < native.quiet
        or "rejected" in s
        or "failure" in s
        or trace["stop"]["sent"] != 2
        or stop.marker != len(trailer.MARKER)
        or stop.excess
        or stop.missing
        or completed
        and stop.interrupted
    ):
        raise ValueError("ECN 接线、输入状态、通道或停止回执不符")
    observed = trace["connection_check"]
    check = sample_ecn.startup_check(observed["raw"].to_bytes(4, "little"), first, envelope)
    if not check["passed"] or check != observed:
        raise ValueError("ECN 零点核对记录异常")
    for value in plan.reference:
        sample_ecn.reference(value.to_bytes(4, "little"), first, envelope)
    expected = (*plan.setup, (plan.request, 0), *plan.finish)
    steps = trace["steps"]
    if (
        [s["slot"] for s in steps[:4]] != [112, 112, 112, 63]
        or len(steps) != 4 + len(expected)
        or any(r.get("complete") is not True for r in steps)
        or any(
            r["request_hex"] != tx.hex() or r["slot"] != tx[0]
            for r, (tx, _) in zip(steps[4:], expected, strict=True)
        )
    ):
        raise ValueError("ECN 量程、基线补偿或退出顺序异常")

    digest = sha256()
    for channel, (_, t, _, _) in items:
        meta = channel.metadata
        if (
            len(t) != n
            or meta.get("样品采集核查") != trace
            or meta.get("实验方案") != row
            or meta.get("输入方案标度审核") != audit
            or meta.get("测量条件") != measurement(SimpleNamespace(design=row))
            or meta.get("原码来源") != "sample-usb"
            or meta.get("有效点数") != n
            or meta.get("计划点数") != spec.length
            or meta.get("每点字节数") != spec.size
            or meta.get("噪声通道") != spec.channel
            or meta.get(sample_bytes.FIELD) != name.metadata.get(sample_bytes.FIELD)
        ):
            raise ValueError("ECN 同步通道的设置或原码摘要不一致")
    area = float(row["area"]) if str(row.get("area", "")).strip() else None
    data = ecn_sample.NoiseData(dict(program, points=n), area)
    try:
        previous = 0

        def frames():
            for block in sample_bytes.word_blocks(name, n, spec.size):
                digest.update(block)
                yield from block

        for index, (part, stamp) in enumerate(
            zip(frames(), name.source["主机收到时间 / s"], strict=True)
        ):
            if not np.isfinite(stamp) or stamp < previous:
                raise ValueError("ECN 接收时间不连续")
            raw = part.tobytes()
            ocpt_run.validate_counts(raw, spec)
            sample_ecn.decode(spec, raw, index + 1, data.charge, envelope)
            data.append(spec, index, raw, stamp)
            previous = stamp
        if digest.hexdigest() != name.metadata.get(sample_bytes.FIELD) or not data.matches(items, n):
            raise ValueError("ECN 原码复算与曲线或同步通道不一致")
    finally:
        data.growth.close()
