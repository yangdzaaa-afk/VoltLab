"""An optional, reproducible analysis order for a 22.02 FTACV resistor trace.

Raw traces, timestamps and historical acquisition status are never edited.
Only a full two-leg record with matching ADC evidence can offer this view.
"""

from dataclasses import dataclass

import numpy as np

from voltlab.acquisition.checks import ft_boundary, ft_resistor, resistor
from voltlab.data.bench import internal


@dataclass(frozen=True)
class Turn:
    report: dict
    current: float

    def aligned(self, y):
        i = self.report["repeat_at"] - 1
        return np.concatenate((y[:i], y[i + 1 :], [self.current]))

    @property
    def caption(self):
        q = self.report
        return (
            f"换向时第 {q['repeat_at']:,} 点重复。分析副本跳过该点并使用结束标记前的原码 {q['tail']}。"
            f"两段基波相位差折合 {q['native_lag']:.3f} → {q['aligned_lag']:.3f} 点。"
            "原始数据和接收状态保持不变。"
        )


def _check(item, meta, stop):
    name, (kind, x, y, _) = item
    if (
        kind != "E"
        or not internal(name)
        or name.technique != "FTACV"
        or meta.get("格式") != "VoltLab USB"
        or meta.get("固件") != "22.02"
        or meta.get("端口关闭") is not True
        or meta.get("退出序列") != "已发送"
        or "请求停止时已收点数" in meta
        or meta.get("溢出点数") != 0
        or meta.get("有效点数") != ft_resistor.TOTAL
        or len(y) != ft_resistor.TOTAL
        or len(x) != len(y)
    ):
        return None
    if "ft_turn" in stop:
        if meta.get("接收状态") != "已收齐" or meta.get("恢复提示"):
            return None
    elif not (
        meta.get("接收状态") == "异常中断" and meta.get("恢复提示") == "内置电阻读数后有额外字节，请核对"
    ):
        return None
    plan = ft_resistor.resolve(meta["检查设置"])
    if (meta["每周期点数"], meta["交流频率 / Hz"], meta["扫描段数"], meta["计划总点数"]) != (
        plan.native.points,
        plan.frequency,
        2,
        plan.count,
    ):
        return None
    spec = plan.channel(dict(zero=meta["ADC 零点 / V"], gain=meta["ADC 增益"]))
    proof = resistor.recheck(meta["启动检查"], spec)
    if not proof["passed"]:
        return None
    physical = ft_resistor.recheck(plan, meta["波形设置"], proof["words"])
    ft_resistor.check_wave(physical, meta["交流波形核对"])
    raw = np.asarray(name.source["原码字节 1–2 / LE"], dtype=np.float64)
    if raw.shape != (len(y),) or not np.all((raw >= 0) & (raw <= 65535) & (raw == np.floor(raw))):
        return None
    # Repeat the two single-precision storage rounds in Pulse.sample.
    volts = ((raw - 32768) * spec.full_scale / 32768 - float(np.float32(spec.adc_zero))).astype(
        np.float32
    )
    volts = (volts.astype(float) / float(np.float32(spec.adc_gain))).astype(np.float32)
    converted = (volts.astype(float) * (-float(np.float32(spec.sensitivity)))).astype(np.float32)
    if (
        not np.array_equal(converted, y)
        or np.any(np.abs(converted) >= 1e-4)
        or not np.array_equal(np.fromiter(physical.coordinates(), float), x)
    ):
        return None
    report = ft_boundary.inspect(plan, spec, meta["固件"], stop, raw.astype(int).tolist())
    if "ft_turn" in stop and stop["ft_turn"] != report:
        return None
    tail = spec.sample(report["tail"].to_bytes(2, "little"), plan.count + 1, 0)
    return Turn(report, tail.values[0])


def review(item):
    name = item[0]
    meta = getattr(name, "metadata", None) or {}
    stop = meta.get("停止通信")
    if not isinstance(stop, dict) or stop.get("excess_bytes") != 2:
        return None
    try:
        return _check(item, meta, stop)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
        # A damaged or incomplete record must remain readable in its original order.
        return None


def signal(item, options):
    raw = item[1][2]
    key = options.get("ftAlignment", "record")
    if key == "record":
        return raw, None
    if (
        key != "aligned"
        or options.get("ftView", "h1").startswith("old")
        or options.get("ftView") == "reopened"
    ):
        raise ValueError("请选择原始顺序查看原厂计算结果")
    turn = review(item)
    if not turn:
        raise ValueError("本记录无法核对换向重复点和结束原码，请使用原始顺序")
    return turn.aligned(raw), turn
