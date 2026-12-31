"""Rebuild both PSA clocks and all tagged records before another output."""

import json
from dataclasses import asdict
from hashlib import sha256
from types import SimpleNamespace

from voltlab.acquisition import ocpt_run, sample_current, sample_psa, trailer
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.experiments import sample_route
from voltlab.workflow import psa_sample, sample_bytes
from voltlab.workflow.incoming import measurement


def _packets(t, setup, packet, plan, counts):
    s = t["series"]
    previous = 0
    for event in s.get("monitor_echoes", []):
        index, frames = event["poll"], event["echo"]
        if (
            type(index) is not int
            or not previous < index <= counts[0]
            or [(e["tx"], e["rx"]) for e in frames] != [("55", "55"), ("AA", "55AA")]
            or any(not 0 <= e["ms"] <= 110 for e in frames)
        ):
            raise ValueError("PSA 沉积回显记录与实际读数不符")
        previous = index
    prefix = s["prepared"]
    base = [
        (ocpt_run._packet(k, *words), 0)
        for k, words in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,)))
    ]
    config = [*base, *setup]
    if type(prefix) is not int or not 0 <= prefix <= len(config):
        raise ValueError("PSA 配置步骤数异常")
    sent = [p for p, _ in config[:prefix]]
    if s["launched"]:
        if (
            prefix != len(config)
            or s.get("range_settle_ms", 0) < 200
            or plan.depositing
            and s.get("deposition_elapsed_s", -1) < plan.duration
            or plan.quiet
            and s.get("quiet_elapsed_s", -1) < plan.quiet
        ):
            raise ValueError("沉积、静置或量程切换尚未结束")
        sent.append(packet)
    elif counts[1] or "stop" in t or "terminal_hex" in s:
        raise ValueError("溶出未启动，记录却含有溶出数据")
    elif counts[0] and prefix < len(config) and config[prefix][0] == sample_psa.MONITOR:
        sent.append(sample_psa.MONITOR)
    if sent.count(sample_psa.MONITOR) != int(bool(counts[0])):
        raise ValueError("沉积步骤和读数不一致")
    sent.extend(tx for tx, _ in plan.finish)
    steps = t["steps"]
    if (
        [r["slot"] for r in steps[:4]] != [112, 112, 112, 63]
        or len(steps) != 4 + len(sent)
        or not all(r.get("complete") is True for r in steps)
    ):
        raise ValueError("PSA 准备或退出步骤不完整")
    for row, tx in zip(steps[4:], sent, strict=True):
        repeat = counts[0] if tx == sample_psa.MONITOR else 1
        if row["slot"] != tx[0] or row.get("request_hex") != tx.hex() or row.get("repeat", 1) != repeat:
            raise ValueError("PSA 实际请求、顺序或监测次数不符")


def verify(plan, program, audit, items, envelope, summary, *, stopped):
    row = audit["inputPlan"]
    t = items[0][0].metadata["样品采集核查"]
    s = t["series"]
    binding = LocalBinding(LocalProfile(**t["sample_profile"]))
    counts = [len(items[0][1][1]) if plan.depositing else 0, len(items[-1][1][1])]
    if (
        t.get("source") != "sample-usb"
        or t.get("envelope") != envelope
        or t.get("opened") is not True
        or t.get("closed") is not True
        or t.get("exit_sequence") != "sent"
        or t["firmware"]["version"] != "22.02"
        or t["firmware"]["revision"] != "2022-10-11"
        or sample_route.checked(binding, row, program) != envelope
        or s.get("external") is not True
        or s.get("load") != "sample"
        or type(s.get("launched")) is not bool
        or not stopped
        and not s["launched"]
        or s["state"] != ("cancelled" if stopped else "complete")
        or any(k in s for k in ("failure", "rejected"))
        or s.get("terminal_hex") != (None if stopped else "63")
        or counts != [s["deposited"], s["stripped"]]
        or sum(counts) != s["received"]
        or sum(counts) != summary["points"]
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
        or summary["integrity"]["plan"] != "variable"
    ):
        raise ValueError("PSA 采集、退出、通道计数或终止证据不完整")
    voltage, current, setup, packet = sample_psa.parameters(
        plan, t["calibration"]["rows"], t["ratio"], envelope
    )
    if (
        s["spec"] != json.loads(json.dumps(asdict(voltage)))
        or s["request_hex"] != packet.hex()
        or s.get("deposition_calibration") != current
        or t["applied_request_sha256"] != sha256(packet).hexdigest()
        or t["applied_setup_sha256"] != sha256(b"".join(tx for tx, _ in setup)).hexdigest()
    ):
        raise ValueError("PSA 标定或实际控制字不一致")
    _packets(t, setup, packet, plan, counts)
    psa_sample.validate(items, complete=not stopped)
    decoder = sample_psa.Decoder(plan, program, voltage, current, envelope)
    expected = measurement(SimpleNamespace(design=row))
    area = float(row["area"]) if str(row.get("area", "")).strip() else None
    offset = audit["referenceOffsetV"]
    for j, (name, (_, x, y, _)) in enumerate(items):
        dep = j + 1 < len(items)
        meta, src = name.metadata, name.source
        width = 4 if dep else voltage.size
        labels = psa_sample.columns(dep, width, area, offset)
        limit = program["depositionGuardPoints" if dep else "guardPoints"]
        if (
            meta["原码来源"] != "sample-usb"
            or meta["有效点数"] != len(x)
            or meta["实验方案"] != row
            or meta["输入方案标度审核"] != audit
            or meta["测量条件"] != expected
            or meta["样品采集核查"] != t
            or meta["每点字节数"] != width
            or meta["保护点数"] != limit
            or meta.get("计划点数") is not None
            or set(src) != set(labels)
            or not dep
            and meta.get("采样间隔 / s") != voltage.interval
        ):
            raise ValueError("PSA 测量条件、时间轴或记录列不一致")
        words = sample_bytes._words(name, len(y), width)
        for i, word in enumerate(words):
            raw = word.tobytes()
            reading = decoder.deposit(int(src[psa_sample.CLOCK][i]), raw) if dep else decoder.accept(raw)
            elapsed = src[psa_sample.RX][i]
            target = psa_sample.values(
                reading, elapsed, decoder.deposited + decoder.stripped, program, area, offset
            )
            if (
                dep
                and elapsed < reading.time - 0.001
                or target != [x[i], y[i], *(src[k][i] for k in labels)]
            ):
                raise ValueError("PSA 时间、电位、电流或电量与原码不符")
    if (None if stopped else decoder.endpoint()) != s.get("endpoint"):
        raise ValueError("PSA 设备终点不符")
    if s["launched"]:
        if not sample_current.checked_stop(t["stop"], "PSA", not stopped):
            raise ValueError("溶出停止回执不符")
        lost = sample_current.interrupted_word(trailer.inspect(t["stop"]), decoder, s, stopped=stopped)
        if lost != s.get("undelivered_hex"):
            raise ValueError("溶出中止片段与回执不符")
