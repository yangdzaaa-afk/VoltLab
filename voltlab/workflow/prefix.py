"""Slice every original column and keep acquisition details local to the visible interval."""

import numpy as np

from voltlab.data import TraceName, phases


def visible_name(name, count, *, bookmark=False):
    source = getattr(name, "source", None) or {}
    info = getattr(name, "metadata", None) or {}
    vlrx = info.get("格式") in ("VoltLab 接收记录 VLRX/1", "VoltLab USB", phases.FORMAT)
    sampled_input = info.get("格式") == "VoltLab 样品 USB" and getattr(name, "technique", None) in (
        "OCPT",
        "ECN",
        "CV",
    )
    partial = (vlrx and (bookmark or info.get("有效点数") != count)) or (sampled_input and bookmark)
    if not partial and (not source or all(len(v) == count for v in source.values())):
        return name
    label = str(name)
    if partial and info.get("恢复提示"):
        label = label.replace(" · 片段", "", 1)
    title = TraceName(label)
    title.scan = name.scan
    title.technique = name.technique
    if getattr(name, "frames", None) is not None:
        title.frames = name.frames[:count]
    title.source = {k: v[:count] for k, v in source.items()}
    if partial:
        info = dict(info)
        for key in ("恢复提示", "完整输入块 SHA-256", "输入块数", "换算字节数", "越限读数"):
            info.pop(key, None)
        if info.get("格式") == phases.FORMAT:
            info.pop("分时总点数", None)
            info.pop("单独读数", None)
        if sampled_input:
            from .sample_bytes import FIELD

            info.pop(FIELD, None)
            info.pop("样品采集核查", None)
            if name.technique == "CV":
                from voltlab.experiments import cv_reverse

                for key in ("停止阶段", "端口关闭", "采集退出", "退出序列"):
                    info.pop(key, None)
                if cv_reverse.FIELD in info:
                    events = cv_reverse.prefix_events(info.pop(cv_reverse.FIELD), count)
                    if events:
                        info[cv_reverse.FIELD] = events
                    info["坐标来源"] = cv_reverse.coordinate_source(events)
            if "累计提醒点数" in title.source:
                info["电位提醒点数"] = int(title.source["累计提醒点数"][-1]) if count else 0
        if info.get("格式") == "VoltLab USB":
            info.pop("分时总点数", None)
            for key in (
                "退出序列",
                "端口关闭",
                "停止通信",
                "阻抗通信中断",
                "外接通信中断",
                "拒绝的阻抗原码",
                "拒绝的外接原码",
                "外接原码 SHA256",
                "定时未完成窗",
                "定时异常原码",
                "定时结束",
                "请求停止时已收点数",
                "停止后收齐点数",
                "重新握手（步骤、指令、首发及两次回显耗时 ms）",
                "积分通信（步骤、首字节 ms、分段数、全程 ms）",
                "截止证据",
                "WE1 原始记录",
                "原始 JSON SHA-256",
            ):
                info.pop(key, None)
            turn = info.get("Tafel 段间切换")
            if isinstance(turn, dict) and type(turn.get("at")) is int and count <= turn["at"]:
                info.pop("Tafel 段间切换", None)
            if "恒流段保护点数" in info:
                # The eventual segment lengths are unknown at a live mark.
                info.pop("已到限段实收点数", None)
                info["结束方式"] = "电位优先，按电位读数或保持状态识别换向"
                info.pop("已换向段实收点数", None)
                info.pop("未采到限值的保持切换段", None)
                if info.get("通道") != "保持段电流":
                    info["计划点数"] = None
            events = info.get("定时窗核查")
            if isinstance(events, list) and count > 0:
                stored = 0
                for i, event in enumerate(events):
                    if isinstance(event, dict) and event.get("stored") is True:
                        stored += 1
                        if stored == count:
                            info["定时窗核查"] = events[: i + 1]
                            break
            initial = info.get("启动检查")
            if not isinstance(initial, dict) or (
                initial.get("kind") != "internal-1k" and "外接主请求" not in info
            ):
                info.pop("启动检查", None)
        if "溢出标志" in title.source:
            info["溢出点数"] = int(np.count_nonzero(title.source["溢出标志"]))
        info.update(接收状态="标记时刻" if bookmark else "已读片段", 有效点数=count)
    title.metadata = info or None
    return title


def quality_notes(name):
    """Data quality follows the same input columns as the figure and the exported workbook."""
    info = getattr(name, "metadata", None) or {}
    if info.get("格式") == "VoltLab 样品 USB" and getattr(name, "technique", None) == "CV":
        from voltlab.experiments import cv_reverse

        note = cv_reverse.coordinate_source(info.get(cv_reverse.FIELD, ()))
        if note != cv_reverse.SCAN_SOURCE:
            yield f"{name} · {note}"
    if info.get("格式") == "VoltLab USB":
        yield f"{name} · {info.get('电位说明', '空载输入，不是样品电位。')}"
        at, extra = info.get("请求停止时已收点数"), info.get("停止后收齐点数")
        if (
            type(at) is int
            and type(extra) is int
            and min(at, extra) >= 0
            and at + extra == info.get("有效点数")
        ):
            from voltlab.acquisition.trailer import remaining

            yield (
                f"{name} · 请求停止时已收 {at} 点，收尾补收 {extra} 点，共 {at + extra} 点。"
                + remaining(info)
            )
        initial = info.get("启动检查")
        if (
            isinstance(initial, dict)
            and initial.get("kind") == "internal-1k"
            and initial.get("passed") is True
            and type(initial.get("resistance_ohm")) in (float, int)
            and type(initial.get("zero_current_uA")) in (float, int)
        ):
            yield (
                f"{name} · 采集前内阻估算 {initial['resistance_ohm']:.1f} Ω，"
                f"采集档零点 {initial['zero_current_uA']:+.3f} µA。"
            )
    if info.get("格式") not in ("VoltLab 接收记录 VLRX/1", "VoltLab USB", phases.FORMAT):
        return
    flags = (getattr(name, "source", None) or {}).get("溢出标志")
    if flags is not None:
        count = np.count_nonzero(flags)
        if count:
            first = int(np.argmax(flags != 0)) + 1
            yield f"{name} · 量程溢出 {count} 点，首个在第 {first} 点。保留原值，峰高、积分和拟合可能受影响。"
    source = getattr(name, "source", None) or {}
    spans = source.get("两路 ADC 满标度 / V")
    if info.get("内置电阻") is True and getattr(name, "technique", None) == "IMP":
        counts = source.get("每路采样数")
        if counts is not None and len(counts) > 1:
            for i in np.flatnonzero(np.diff(counts))[:3]:
                yield (
                    f"{name} · 第 {i + 2} 点起每路从 {counts[i]:g} 个采样改为 {counts[i + 1]:g} 个。"
                    "请留意采集方式切换处的幅值和相位变化。"
                )
        if spans is not None and len(spans) > 1:
            for i in np.flatnonzero(np.diff(spans))[:3]:
                yield (
                    f"{name} · 第 {i + 2} 点起两路满标度由 {spans[i]:g} V 切至 {spans[i + 1]:g} V。"
                    "注意量程切换处可能出现的相位差。"
                )
            peaks = source.get("最大电压通道电压 / V", source.get("电压通道特征电压 / V"))
            slots = np.asarray(source.get("接收指令", np.zeros(len(spans))))
            gains = source.get("电压放大倍数")
            if peaks is not None and gains is not None:
                # Compare only like-for-like ADC spans and gains in the visible data.
                # This display hint does not alter the record or reject points.
                peaks, gains, spans = map(np.asarray, (peaks, gains, spans))
                for i, peak in enumerate(peaks):
                    if slots[i] == 53:
                        continue
                    maximum = np.max(peaks[(spans == spans[i]) & (gains == gains[i]) & (slots != 53)])
                    if 0 <= peak < maximum * 0.2:
                        yield (
                            f"{name} · 第 {i + 1} 点电压通道峰值 {peak * 1000:.2f} mV，"
                            f"仅为同档最高值的 {peak / maximum:.0%}。保留原值，建议复测这一频点。"
                        )
    if info.get("恢复提示"):
        why = "电位越限" if info.get("越限读数") else "接收中断"
        yield f"{name} · {why} · {info['恢复提示']}。仅分析已保存的完整点。"
