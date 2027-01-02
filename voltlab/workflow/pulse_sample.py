"""One validated pulse frame per staircase position, shared by all plotted channels."""

from types import SimpleNamespace

import numpy as np

from voltlab.acquisition import ocpt_run
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.pulse_clock import native_axis
from voltlab.acquisition.decoders.scan_axis import staircase
from voltlab.experiments import sample_pulse, sine_range
from voltlab.workflow import sample_bytes
from voltlab.workflow.components import Components

ARRIVAL = "主机收到时间 / s"


class PulseData:
    def __init__(self, native, program, audit):
        self.program = p = program
        self.offset = audit["referenceOffsetV"]
        area = audit["inputPlan"].get("area")
        self.area = float(area) if str(area or "").strip() else None
        self.compound = c = Components(
            SimpleNamespace(method=p["method"], count=p["points"], timing=native.timing), ARRIVAL
        )
        self.channels = c.n
        self.timed = p["control"] == "pulse-time"
        self.fourier = native.grid if p["method"] == "FTACV" else None
        self.integrated = p["method"] == "IPAD"
        self.hmv = native.wave if p["method"] == "HMV" else None
        self.cycle_charge = 0.0
        if self.integrated:
            self.windows = np.empty((p["points"], 2))
        self.sine = p["method"].lower() in sample_pulse.SINE
        self.codes = np.empty(p["points"]) if self.sine and p["automatic"] else None
        if self.timed and p["incrementMV"]:
            c.kind = "E"
        if (
            self.channels != p["channels"]
            or len(c.parts) != p["words"]
            or c.size != p.get("frameBytes", p["words"] * (5 if self.timed else 4))
        ):
            raise ValueError("脉冲通道及分量与请求不一致")
        self.parts = np.empty((p["points"], 2 if self.hmv else p["words"]))
        self.axis = None

    def append(self, spec, index, raw, elapsed, code=None):
        if self.codes is not None:
            spec = sine_range.at_range(spec, code)
            self.codes[index] = code
        c = self.compound
        if self.axis is None:
            p = self.program
            if self.hmv:
                self.axis = map(self.hmv.coordinate, range(1, spec.length + 1))
            elif self.fourier is not None:
                self.axis = map(self.fourier.potential, range(spec.length))
            elif self.integrated:
                self.axis = (single((j + 1) * spec.interval) for j in range(spec.length))
            elif self.timed:
                self.axis = (
                    native_axis(p["startV"], p["incrementMV"] / 1000, spec.length)
                    if p["incrementMV"]
                    else native_axis(0.0, spec.interval, spec.length)
                )
            else:
                self.axis = staircase(
                    spec,
                    dict(start=p["startV"], stop=p["endV"], increment=p["incrementMV"] / 1000, legs=1),
                )
        point = spec.sample(raw, index, self.cycle_charge)
        amps, volts = sample_pulse.currents(spec, point)
        components = volts if self.sine else point.volts
        if self.hmv:
            components = (*point.volts, *point.auxiliary)
        if self.integrated:
            self.cycle_charge = point.charge
            components = (*point.volts, *point.auxiliary)
            # The instrument only integrates part of a cycle. Keep the
            # full-period convention distinct from sampled-window charge.
            dq = point.values[0] * self.program["integrationS"]
            prior = self.windows[index - 1, 1] if index else 0.0
            self.windows[index] = (dq, prior + dq)
        self.parts[index] = amps
        c.append(
            index,
            next(self.axis),
            SimpleNamespace(
                values=point.values,
                components=components,
                charge=point.charge,
                overflow=point.overflow,
            ),
            raw,
            elapsed,
        )

    def items(self, title, info, status, count):
        c = self.compound
        items = c.items(title, count, dict(info, 接收状态=status, 有效点数=count))
        parts = self.parts[:count].T.view()
        parts.flags.writeable = False
        for name, (_, x, y, _) in items:
            if self.codes is not None:
                codes = self.codes[:count].view()
                codes.flags.writeable = False
                name.source["量程码"] = codes
            if self.integrated:
                windows = self.windows[:count].T.view()
                windows.flags.writeable = False
                name.source["本窗折算电量 / C"], name.source["各窗累计电量 / C"] = windows
                (
                    name.source["上限检测电流 / A"],
                    name.source["下限检测电流 / A"],
                    name.source["积分平均电流 / A"],
                ) = parts
            else:
                for j, col in enumerate(parts, 1):
                    label = "补偿后分量" if self.program.get("currentBias") else "采样分量"
                    name.source[f"{label} {j} 电流 / A"] = col
            if c.kind == "E" and self.offset is not None:
                name.source["方案折算电位 / V vs. RHE"] = x + self.offset
            if self.area is not None:
                name.source["方案折算电流密度 / (mA/cm²)"] = y * 1000 / self.area
        return items

    def words(self, count):
        c = self.compound
        return c.values[:count, 3 + c.n : 3 + c.n + len(c.parts)].tolist()

    def matches(self, items, count):
        expected = self.items("", {}, "", count)
        if len(items) != len(expected):
            return False
        for (name, (kind, x, y, f)), (other, (k, ex, ey, _)) in zip(items, expected, strict=True):
            if (
                kind != k
                or f is not None
                or name.technique != other.technique
                or name.metadata.get("通道") != other.metadata.get("通道")
                or not np.array_equal(x, ex)
                or not np.array_equal(y, ey)
                or not all(
                    np.array_equal(name.source.get(key), values) for key, values in other.source.items()
                )
            ):
                return False
        return True


def verify(native, spec, items, audit, program, stopped):
    name, (_, x, _, _) = items[0]
    count = len(x)
    # AC acquisition can be stopped after the final frame but before
    # its acknowledgement. The receipt verifies the exact ACK count.
    stopped_before_ack = stopped and count == spec.length and spec.method.lower() in sample_pulse.SINE
    if (count < spec.length) != stopped and not stopped_before_ack:
        raise ValueError("脉冲接收点数与结束原因不符")
    if any(
        n.metadata.get("样品采集核查") != name.metadata["样品采集核查"]
        or n.metadata.get(sample_bytes.FIELD) != name.metadata[sample_bytes.FIELD]
        for n, _ in items
    ):
        raise ValueError("脉冲各通道的原码或退出记录不一致")
    arrivals = name.source[ARRIVAL]
    if (
        len(arrivals) != count
        or not np.all(np.isfinite(arrivals))
        or arrivals[0] < 0
        or np.any(np.diff(arrivals) < 0)
    ):
        raise ValueError("脉冲接收时钟不连续")
    data = PulseData(native, program, audit)
    if data.fourier is not None:
        from voltlab.data.fourier import Sampling

        p = data.fourier
        if (
            Sampling.from_metadata(name.metadata) != Sampling(p.points, p.frequency, p.count, p.segments)
            or name.metadata.get("电流方向") != "采集负号 · FTACV"
        ):
            raise ValueError("傅里叶采样周期、扫描段数或电流方向不一致")
    rows = sample_bytes._words(name, count, spec.size)
    codes = None
    if data.codes is not None or (data.sine and native.compensated):
        from .sine_receipt import range_codes

        codes = range_codes(
            native, spec, name, rows, arrivals, program["sampleEnvelope"]["maxCurrentA"], stopped
        )
    for i, row in enumerate(rows):
        raw = row.tobytes()
        if codes is not None:
            data.append(spec, i, raw, arrivals[i], codes[i])
            continue
        ocpt_run.validate_counts(raw, spec)
        sample_pulse.checked_point(spec, raw, i, program["sampleEnvelope"]["maxCurrentA"])
        data.append(spec, i, raw, arrivals[i])
    if not data.matches(items, count):
        raise ValueError("脉冲原码重算与保存的分量或曲线不符")
