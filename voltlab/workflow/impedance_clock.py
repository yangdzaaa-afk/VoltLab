"""Replay native IMPT storage decisions for either source of dual-channel frames."""

import json
import re
from dataclasses import asdict
from hashlib import sha256

import numpy as np

from voltlab.acquisition.checks import impt_clock
from voltlab.workflow.storage.window_log import Rows


def same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def timed_audit(md, plan, spec, frames, state, prefix, *, codecs=None, on_store=None):
    """Rebuild every storage/termination decision from preserved raw-window timing.

    A marked prefix may lack later selected waveform blobs; never invent them.
    Discarded complete windows retain original bytes independently of plot rows.
    """
    events = md["定时窗核查"]
    if (
        md.get("定时策略") != "native-timed-window"
        or md.get("保护窗数") != plan.count
        or md.get("设定存点间隔 / s") != plan.spacing_ms / 1000
        or md.get("设定逻辑时长 / s") != plan.duration_ms / 1000
        or type(events) not in (list, Rows)
        or not 1 <= len(events) <= plan.count
    ):
        raise ValueError("IMPT 原厂定时计划或完整窗记录异常")
    clock = impt_clock.Clock(plan.spacing_ms, plan.duration_ms, **plan.clock_options)
    incoming = iter(frames)
    previous, selected = -1, []
    for i, event in enumerate(events, 1):
        if type(event) is not dict:
            raise ValueError("IMPT 定时窗记录格式异常")
        arrival, decision = event["received_s"], event["decision_ms"]
        if not impt_clock.arrival_valid(arrival, decision, previous, limit=clock.elapsed_ms):
            raise ValueError("IMPT 窗口时间戳异常")
        previous = arrival
        outcome = clock.feed(decision)
        expected = asdict(outcome)
        if not same({k: event[k] for k in expected}, expected):
            raise ValueError("IMPT 原始逻辑时间或存点判定复算不符")
        keys = set(expected) | {"received_s", "decision_ms", "sha256"}
        if not outcome.stored:
            keys.add("raw_hex")
        if (
            event.keys() != keys
            or not isinstance(event["sha256"], str)
            or not re.fullmatch("[0-9a-f]{64}", event["sha256"])
        ):
            raise ValueError("IMPT 完整窗原始证据列异常")
        if outcome.stored:
            raw = next(incoming, None)
            if raw is None and not prefix:
                raise ValueError("IMPT 已存完整窗缺少原始字节")
            selected.append((arrival, outcome.native_seconds))
        else:
            if type(event["raw_hex"]) is not str or len(event["raw_hex"]) != 2 * spec.size:
                raise ValueError("IMPT 未存完整窗原码长度不符")
            raw = bytes.fromhex(event["raw_hex"])
        if raw is not None:
            if sha256(raw).hexdigest() != event["sha256"]:
                raise ValueError("IMPT 完整窗原码摘要不符")
            point = (codecs[i - 1] if codecs is not None else spec).sample(raw, i)
            if on_store is not None and outcome.stored:
                on_store(len(selected) - 1, arrival, point, arrival, native_time=outcome.native_seconds)
    if len(selected) < len(frames) or not prefix and len(selected) != len(frames):
        raise ValueError("IMPT 实收存点数与原始定时窗不符")
    if state == "complete" and not prefix:
        if (
            not clock.ended
            or md.get("定时结束") != "native-stored-time"
            or md.get("端口关闭") is not True
            or md.get("退出序列") != "已发送"
            or md.get("定时未完成窗")
            or md.get("定时异常原码")
            or md.get("恢复提示")
            or len(frames) < 2
        ):
            raise ValueError("IMPT 定时截止或安全退出未确认")
    return np.asarray(selected[: len(frames)], dtype=float).T
