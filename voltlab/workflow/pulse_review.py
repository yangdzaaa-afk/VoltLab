"""DDPA component differences and the two distinct charge totals reported for IPAD."""

import numpy as np

from voltlab.analysis.core import charge_text, number, small_value
from voltlab.data.pulse_pairs import COLUMNS

ADC = tuple(f"换算电压 {i} / V" for i in range(1, 5))
COUNTS = ("整周期折算电量 / C", "接收累积电量 / C")
MODES = {"IPAD": "pulseCharge", "DDPA": "pulsePairs"}


def available(name, kind):
    if kind != "t":
        return
    meta = getattr(name, "metadata", None) or {}
    cols = getattr(name, "source", None) or {}
    method = getattr(name, "technique", None)
    if method == "IPAD" and "积分窗 / ms" in meta and any(key in cols for key in COUNTS):
        return MODES[method]
    if method == "DDPA" and (
        all(key in cols for key in COLUMNS)
        or (all(key in cols for key in ADC) and ("灵敏度 / (A/V)" in meta or "灵敏度 / (A V⁻¹)" in cols))
    ):
        return MODES[method]


def _currents(name):
    cols = name.source
    if all(k in cols for k in COLUMNS):
        return [cols[k] for k in COLUMNS]
    meta = name.metadata
    gain = cols.get("灵敏度 / (A V⁻¹)", meta.get("灵敏度 / (A/V)"))
    sign = {"氧化为正": 1, "还原为正": -1}.get(meta.get("电流方向"))
    if not sign or (not isinstance(gain, np.ndarray) and type(gain) not in (int, float)):
        raise ValueError("请核实 DDPA 原始电流方向和灵敏度")
    gain = np.asarray(gain, dtype=np.float32)
    if not np.all((gain >= 1e-15) & (gain <= 10)):
        raise ValueError("DDPA 的电流灵敏度超出范围")
    return [(np.asarray(cols[k], dtype=np.float32) * gain * sign).astype(float) for k in ADC]


def _window(name):
    value = name.metadata.get("积分窗 / ms")
    width = name.metadata.get("各段时长 / ms")
    if (
        type(value) not in (float, int)
        or not 0 < value <= 6000
        or not isinstance(width, (list, tuple))
        or len(width) != 6
        or not all(
            type(v) in (float, int) and lo <= v <= 1000
            for v, lo in zip(width, (50, 150, 150, 50, 50, 50), strict=True)
        )
        or abs(value - width[1] - width[2] - 20) > 1e-6
        or value > sum(width)
    ):
        raise ValueError("IPAD 积分窗与六段时长不符")
    duration = sum(width)
    stored = name.metadata.get("周期 / ms", duration)
    if type(stored) not in (float, int) or not np.isclose(stored, duration, rtol=0, atol=1e-6):
        raise ValueError("IPAD 周期与六段时长不符")
    return value / 1000, duration / 1000


def _whole(name, t, y, period):
    # Match the receive routine. Each binary32 sum is rounded after adding
    # one full interval to the previous saved total, including on replay.
    whole = next(name.source[k] for k in COUNTS if k in name.source)
    widths = name.metadata["各段时长 / ms"]
    interval = float(np.float32(sum(float(np.float32(v / 1000)) for v in widths)))
    stored = name.metadata.get("采样间隔 / s", interval)
    if (
        type(stored) not in (float, int)
        or not np.isclose(stored, period, rtol=2e-7, atol=0)
        or np.shape(whole) != np.shape(t)
        or not np.array_equal((np.arange(1, len(t) + 1) * interval).astype(np.float32), t)
    ):
        raise ValueError("IPAD 周期与采样时间或电量列不符")
    last = np.empty_like(y, dtype=float)
    last[0] = 0
    last[1:] = whole[:-1]
    if not np.array_equal((last + np.asarray(y, dtype=float) * interval).astype(np.float32), whole):
        raise ValueError("IPAD 整周期折算电量与平均电流不符，请核对原始记录")
    return whole


def review(items, options):
    if len(items) != 1 or options.get("recipe"):
        raise ValueError("请单选一条未经处理的 DDPA 或 IPAD 原始通道")
    name, (kind, t, y, _) = items[0]
    mode = available(name, kind)
    if not mode or options.get("mode") != mode or not len(t) or np.any(np.diff(t) <= 0):
        raise ValueError("当前记录缺少同一次测量的脉冲分量或积分窗")
    if np.shape(t) != np.shape(y) or np.ndim(t) != 1 or not np.isfinite(y).all():
        raise ValueError("脉冲数据与时间轴不符")
    if mode == "pulsePairs":
        currents = _currents(name)
        if any(len(v) != len(t) for v in currents):
            raise ValueError("四路脉冲电流的长度不一致")
        label = (getattr(name, "metadata", None) or {}).get("通道")
        if label in ("通道 1", "通道 2", "通道 3", "通道 4"):
            if not np.array_equal(y, currents[int(label[-1]) - 1]):
                raise ValueError("选中曲线与保存的脉冲分量不符")
        left, right = currents[0] - currents[1], currents[2] - currents[3]
        unit = "Current (A)"
        tags = ("差值 1−2", "差值 3−4")
        table = (
            "双差分核对",
            ["计算顺序", "同周期前一脉冲减后一脉冲"],
            ["周期末 / s", *(f"脉冲 {i} / A" for i in range(1, 5)), *(tag + " / A" for tag in tags)],
            [t, *currents, left, right],
        )
        note = f"四路按同一周期配对。末点 1−2 为 {small_value(left[-1], 'A')}，3−4 为 {small_value(right[-1], 'A')}"
    else:
        width, period = _window(name)
        right = _whole(name, t, y, period)
        per = y * width
        left = np.cumsum(per)
        unit = "Charge (C)"
        tags = ("采样窗积分", "整周期折算")
        table = (
            "积分窗核对",
            ["积分窗 / s", width, "整周期 / s", period],
            ["周期末 / s", "积分平均电流 / A", "本次积分窗 / C", "采样窗累积 / C", "整周期折算 / C"],
            [t, y, per, left, right],
        )
        note = f"每轮积分 {width:g} s，累积 {charge_text(left[-1])}。按 {period:g} s 整周期折算为 {charge_text(right[-1])}。未测量清洗段电量。"
    if any(len(v) != len(t) or not np.isfinite(v).all() for v in table[-1]):
        raise ValueError("脉冲数据列缺失或与当前时间轴不符")
    if mode == "pulsePairs":
        area = number(options, "area")
        if area < 0 or (options.get("area") and not area):
            raise ValueError("面积需为正")
        if area:
            unit = "Current density (mA cm⁻²)"
            left, right = left * 1000 / area, right * 1000 / area
            note += f"。图中按 {area:g} cm² 换算电流密度，核对表保留电流。"
    return (
        ("Time (s)", unit),
        [(tags[0], t, left, None), (tags[1], t, right, None)],
        [str(name) + " · " + note],
    ), table
