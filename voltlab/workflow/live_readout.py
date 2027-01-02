"""Latest committed measurement readout, independent of analysis/display selection."""

from math import isfinite

import numpy as np

TIME_CURRENT = {"i-t", "CA", "STEP", "BE"}
SINE = {"ACV", "SHACV"}
PULSE_SWEEP = {"DPV", "SWV", "NPV", "DNPV"} | SINE
SWEEP_CURRENT = {"CV", "LSV", "SCV", "TAFEL", "FTACV", "HMV"} | PULSE_SWEEP
RECEIVER_CHARGE = TIME_CURRENT | {"CV", "LSV"}
VOLTAGE = {"OCPT", "CP", "CPCR", "ISTEP", "PSA"}


def _last(values, length):
    if values is None or not length or len(values) < length:
        return None
    value = float(values[length - 1])
    return value if isfinite(value) else None


def _meta(name):
    return getattr(name, "metadata", None) or {}


def _source(name):
    return getattr(name, "source", None) or {}


def _candidate(items, capture):
    """Pick a physical signal, not the currently selected plot or derived channel."""
    method = capture.get("method")
    if method in TIME_CURRENT or method in ("DPA", "DDPA", "IPAD", "SSF"):
        kinds = {"t"}
    elif method == "ECN":
        kinds = {"t", "U"}
    elif method == "TPA":
        kinds = {"t", "E"}
    elif method in SWEEP_CURRENT:
        kinds = {"E"}
    elif method == "CP" or method == "PSA":
        kinds = {"V", "t"}
    elif method in VOLTAGE:
        kinds = {"V"}
    elif method == "CC":
        kinds = {"C"}
    elif method in ("IMP", "IMPE", "IMPT"):
        kinds = {"Z", "ZE", "ZT"}
    else:
        return None
    rows = [(n, d) for n, d in items if d[0] in kinds and len(d[1])]
    if not rows:
        return None
    if method == "ECN" and len(rows) == 2:
        from voltlab.data import noise

        if all(_meta(n).get("ECN 同步") == noise.PAIRED for n, _ in rows):
            return next((r for r in rows if r[1][0] == "t"), None)
        return None
    counts, labels = capture.get("counts") or [], capture.get("labels") or []
    if method == "CP" and capture.get("independent"):
        # A CP voltage hold interleaves one physical stream across two
        # plots. The longer or selected channel need not be the latest.
        # A first singleton is not yet in the plotted rows.
        seq = sum(counts)
        latest = [r for r in rows if _last(_source(r[0]).get("接收序号"), len(r[1][1])) == seq]
        return latest[0] if len(latest) == 1 else None
    if method == "PSA" and capture.get("independent"):
        # WE1 deposition and stripping have independent clocks. A stripping
        # point means deposition is no longer the current phase, even if its
        # plotted curve has not yet reached two points.
        stripping = any(c and "溶出" in label for c, label in zip(counts, labels))
        rows = [(n, d) for n, d in rows if d[0] == ("V" if stripping else "t")]
    elif capture.get("phased"):
        # The current phase can have a single committed point not yet exposed
        # as a curve. In that case don't display a previous phase as current.
        if all("接收序号" in _source(n) for n, _ in rows):
            latest = max(rows, key=lambda item: _source(item[0])["接收序号"][-1])
            if any(c == 1 for c in counts):
                single = _meta(latest[0]).get("单独读数") or {}
                order = single.get("接收序号")
                if not isinstance(order, (int, float)) or order > _source(latest[0])["接收序号"][-1]:
                    return None
            return latest
        if any(c == 1 for c in counts):
            return None
    if method == "DDPA":
        last = [r for r in rows if _meta(r[0]).get("通道") == "通道 4"]
        return last[0] if len(last) == 1 else None
    if method in SINE:
        magnitude = [r for r in rows if _meta(r[0]).get("通道") == "幅值"]
        return magnitude[0] if len(magnitude) == 1 else None
    if method in ("SWV", "DPA"):
        diff = [r for r in rows if _meta(r[0]).get("通道") == "差值"]
        return diff[0] if len(diff) == 1 else None
    # Same-kind duplicate impedance columns share an excitation; no current
    # or potential should be fabricated from their measured impedance.
    if method in ("IMP", "IMPE", "IMPT"):
        return rows[0] if rows else None
    return rows[0] if len(rows) == 1 else None


def _elapsed(name, data):
    kind, x, _, _ = data
    src = _source(name)
    for key, label in (
        ("累计时间 / s", "累计采样时间"),
        ("仪器采样时间 / s", "仪器采样时间"),
    ):
        value = _last(src.get(key), len(x))
        if value is not None and value >= 0:
            return dict(value=value, source=label)
    if kind in ("t", "V", "C", "ZT", "U"):
        value = _last(x, len(x))
        if value is not None and value >= 0:
            return dict(value=value, source="原始采样时间坐标")
    value = _last(src.get("主机收到时间 / s"), len(x))
    if value is not None and value >= 0:
        return dict(value=value, source="主机收到时间，不等于仪器采样时刻")
    if kind == "E" and name.technique in SWEEP_CURRENT:
        dt = _meta(name).get("采样间隔 / s")
        if type(dt) in (int, float) and isfinite(dt) and dt > 0:
            return dict(value=float(len(x) * dt), source="按记录采样间隔计算，不含静置或传输延时")
    return None


class Integral:
    """Incremental trapezoid estimate between published samples, never invent I(0)."""

    def __init__(self):
        self.count = 0
        self.total = 0.0
        self.last = None
        self.valid = True

    def update(self, x, y):
        n = len(x)
        if n < self.count or (
            self.count and self.last != (float(x[self.count - 1]), float(y[self.count - 1]))
        ):
            # A published prefix is normally append-only. Reset rather than
            # carrying a previous run's integral if it has been replaced.
            self.__init__()
        if n > self.count:
            lo = max(0, self.count - 1)
            tx, current = x[lo:n], y[lo:n]
            if not np.isfinite(tx).all() or not np.isfinite(current).all() or np.any(np.diff(tx) <= 0):
                self.valid = False
            elif self.valid and len(tx) >= 2:
                self.total += float(np.trapezoid(current, tx))
                self.valid = isfinite(self.total)
            self.count = n
            self.last = (float(x[n - 1]), float(y[n - 1]))
        return self.total if self.valid and n >= 2 else None


class LiveReadout:
    def __init__(self, record):
        self.record = record
        self.integrals = {}

    def values(self, items, capture):
        row = _candidate(items, capture)
        if row is None:
            return {}
        name, data = row
        kind, x, y, frequency = data
        method, src, meta = capture.get("method"), _source(name), _meta(name)
        label = meta.get("通道", "")
        result = {}
        if capture.get("phased") or capture.get("independent"):
            result["phase"] = label
        if elapsed := _elapsed(name, data):
            result["elapsed"] = elapsed
        current = _last(y, len(x)) if kind in ("t", "E") else None
        if method in ("i-t", "CV", "LSV", "CA", "CP", "SSF"):
            from voltlab.acquisition.decoders.paired_adc import VOLTAGE as AUXILIARY_VOLTAGE

            aux = _last(src.get(AUXILIARY_VOLTAGE), len(x))
            if aux is not None:
                result["auxiliaryVoltage"] = dict(value=aux, source=AUXILIARY_VOLTAGE)
        if method == "CP":
            from voltlab.acquisition.decoders.potential_adc import CONTROL_CURRENT

            monitor = _last(src.get(CONTROL_CURRENT), len(x))
            if monitor is not None:
                result["controlCurrent"] = dict(value=monitor, source=CONTROL_CURRENT)
        if method == "ECN":
            from voltlab.data import noise

            paired = meta.get("ECN 同步") == noise.PAIRED
            if kind == "U" and paired:
                current = _last(src.get(noise.CURRENT), len(x))
            noise_v = (
                _last(y, len(x))
                if kind == "U"
                else _last(src.get(noise.VOLTAGE), len(x))
                if paired
                else None
            )
            if noise_v is not None:
                result["noiseVoltage"] = dict(
                    value=noise_v, source="同步电压噪声" if paired else "电压噪声"
                )
        if kind == "C" and method == "CC":
            # A dedicated charge channel is not itself a measured current.
            # Some USB CC records explicitly carry their physical current.
            current = _last(src.get("电流 / A"), len(x))
        if current is not None:
            result["current"] = dict(
                value=current,
                source="原始电流，未按面积归一或应用分析变换",
                sign=meta.get("电流方向", "按记录方向"),
                overload=bool(_last(src.get("溢出标志"), len(x))),
            )
            if method in SINE:
                result["current"].update(
                    source="锁相电流幅值，未按面积归一", sign="幅值无正负方向", magnitude=True
                )
            if method == "HMV":
                result["current"].update(source="调制两半周期电流差的一半，未按面积归一", difference=True)
            if method == "IPAD":
                result["current"].update(source="积分窗平均电流，未按面积归一", windowMean=True)
            if method == "DDPA":
                result["current"].update(source="第四次采样电流，未按面积归一", sampleNumber=4)
            if method in ("DPV", "DNPV", "SWV", "DPA"):
                result["current"].update(source="差值电流，未按面积归一", difference=True)
        if kind == "E" and (method in SWEEP_CURRENT or method == "TPA"):
            value = _last(x, len(x))
            if value is not None:
                result["potential"] = dict(
                    value=value, source="原始扫描设定电位，未换算 RHE", setpoint=True
                )
                if "方案折算电位 / V vs. RHE" in src:
                    result["potential"].update(rhe=_last(src["方案折算电位 / V vs. RHE"], len(x)))
        elif method in ("CA", "CC", "STEP", "SSF") and kind in ("t", "C"):
            value = _last(src.get("设定电位 / V"), len(x))
            if value is not None:
                result["potential"] = dict(
                    value=value,
                    source="扫描与阶跃数字设定电位，相对实际参比"
                    if method == "SSF"
                    else "阶跃数字设定电位，相对实际参比",
                    setpoint=True,
                    rhe=_last(src.get("方案折算电位 / V vs. RHE"), len(x)),
                )
        elif kind == "t" and method == "CP" and capture.get("independent"):
            value = _last(src.get("保持设定电位 / V vs. Ref."), len(x))
            if value is not None:
                result["potential"] = dict(value=value, source="保持设定电位，未换算 RHE", setpoint=True)
        elif kind == "V" and method in VOLTAGE:
            value = _last(y, len(x))
            if value is not None:
                result["potential"] = dict(value=value, source="原始电位，未换算 RHE", setpoint=False)
                if "方案折算电位 / V vs. RHE" in src:
                    result["potential"]["rhe"] = _last(src["方案折算电位 / V vs. RHE"], len(x))
                if method == "OCPT" and "电位提醒方向" in src:
                    result["potential"].update(
                        alert=_last(src["电位提醒方向"], len(x)),
                        alertCount=_last(src.get("累计提醒点数"), len(x)),
                    )
        if method == "IMP":
            value = _last(frequency, len(x))
            if value is not None:
                result["frequency"] = value
        charge = self._charge(name, data, method, label)
        if charge is not None:
            if meta.get("溢出点数"):
                charge["caution"] = "已记录数据含溢出点，累计电量可能受影响"
            result["charge"] = charge
        return result

    def _charge(self, name, data, method, label):
        kind, x, y, _ = data
        src, meta = _source(name), _meta(name)
        n = len(x)
        if method == "SSF" and kind == "t" and _last(src.get("扫描标志"), n) == 0:
            value = _last(src.get("阶跃段内累积电量 / C"), n)
            if value is not None:
                return dict(value=value, kind="receiver", source="当前阶跃段独立累计电量")
        if method == "IPAD" and kind == "t":
            value = _last(src.get("各窗累计电量 / C"), n)
            if value is not None:
                return dict(
                    value=value, kind="window_sum", source="仅累计各积分窗内的电量，未外推到整周期"
                )
            return None
        if method == "PSA" and kind == "t":
            value = _last(src.get("原厂监测电量 / C"), n)
            if value is not None:
                return dict(
                    value=value,
                    kind="native_model",
                    source="沉积监测电量按原厂主机算法复算（均值×上一次时刻），不是固件独立累计值",
                )
            return None
        if kind == "C" and method == "CC":
            value = _last(y, n)
            return (
                dict(value=value, kind="recorded", source=meta.get("电量来源", "原始记录电量"))
                if value is not None
                else None
            )
        if method not in RECEIVER_CHARGE:
            return None
        value = _last(src.get("接收累积电量 / C"), n)
        if value is not None:
            charge = dict(
                value=value,
                kind="receiver",
                source="接收端按原始电流与采样间隔逐点累计，不是固件独立库仑计数",
            )
            if method == "i-t" and kind == "t":
                precise = _last(src.get("按设定间隔积分电量 / C"), n)
                if precise is not None:
                    charge["intervalIntegral"] = precise
                    charge["cutoffActive"] = meta.get("累计电量截止 / C") is not None
            return charge
        value = _last(src.get("原表电量 / C"), n)
        if value is not None:
            return dict(value=value, kind="recorded", source="原始记录表中的电量列，来源由该记录决定")
        # Do not integrate a potential sweep, a programmed current setpoint,
        # unobserved time at the origin, or multiple independent stage clocks.
        if kind != "t" or method not in TIME_CURRENT:
            return None
        key = (method, label)
        integral = self.integrals.setdefault(key, Integral())
        value = integral.update(x, y)
        return (
            dict(
                value=value,
                kind="integral",
                source="按已提交原始计时电流在首末采样点之间作梯形积分，未外推到零时刻",
            )
            if value is not None
            else None
        )
