"""Native 21.02 four-byte DPV, NPV and SWV scans. No load selection."""

from dataclasses import asdict, dataclass

from ..decoders.adc import offset_voltage, single
from ..decoders.pulse_adc import Pulse
from ..decoders.scan_axis import intervals, staircase
from ..ocpt import Timing
from ..ocpt_run import _packet
from .common import RANGE, Internal, _finish, _setup
from .pulses import clock


class ScanInput(Pulse):
    """Preserve x87 rounding on this route without changing legacy records."""

    def offset(self, count, divisor, zero):
        return offset_voltage(count, divisor, self.full_scale, zero)


@dataclass(frozen=True)
class Scan(Internal):
    end_mv: int = 0
    step_mv: int = 1
    amplitude_mv: int = 0
    sample_us: int = 0

    def channel(self, coeff):
        fields = asdict(super().channel(coeff))
        if self.method == "DPV":
            fields["pulse"] = single(self.amplitude_mv / 1000)
        return ScanInput(**fields)

    def coordinates(self, spec):
        return staircase(
            spec,
            dict(start=self.mv / 1000, stop=self.end_mv / 1000, increment=self.step_mv / 1000, legs=1),
        )

    def metadata(self):
        data = {
            "扫描范围 / mV": f"{self.mv} → {self.end_mv}",
            "电位增量 / mV": self.step_mv,
            "周期 / ms": self.period_ms,
        }
        if self.method != "NPV":
            data["脉冲幅度 / mV"] = self.amplitude_mv
        if self.method == "SWV":
            data["频率 / Hz"] = self.frequency
        else:
            data.update({"脉宽 / ms": self.hold_ms, "采样宽度 / ms": self.sample_us / 1000})
        return data


def delta(v):
    # Signed 16.16 in units of the binary32 0.1 mV increment. In particular
    # 1 mV - 25 mV is not an exact multiple of the native quantum.
    value = single(v) / single(0.0001) * 65536
    code = int(value + (2**32 if value < 0 else 0))
    return code & 65535, (code >> 16) & 65535


def resolve(cfg):
    k = cfg["method"]
    keys = {"method", "start_mv", "end_mv", "step_mv"}
    keys |= {"frequency"} if k == "SWV" else {"width_ms", "period_ms", "sample_us"}
    if k != "NPV":
        keys.add("amplitude_mv")
    if (
        k not in ("DPV", "NPV", "SWV")
        or set(cfg) != keys
        or any(type(cfg[key]) is not int for key in keys - {"method"})
    ):
        raise ValueError("脉冲参数字段或单位不符")
    start, end, step = (cfg[key] for key in ("start_mv", "end_mv", "step_mv"))
    amp = cfg.get("amplitude_mv", 0)
    if (
        not 1 <= step <= 50
        or max(abs(start), abs(end)) + abs(amp) > 3276
        or k == "DPV"
        and not 1 <= abs(amp) <= 500
        or k == "SWV"
        and not 1 <= amp <= 500
    ):
        raise ValueError("脉冲电位、步长或幅度超出已核对的 DAC 编码范围")
    n = intervals(k, start / 1000, end / 1000, step / 1000)
    if not 2 <= n <= 4000:
        raise ValueError("脉冲扫描需 2 至 4000 个完整台阶")
    sign = 1 if end > start else -1
    inc = single(step / 1000)
    amplitude = single(amp / 1000)
    dac = 32768 + 10 * start
    args = [0] * 37
    args[:2] = [dac, 32768]
    args[17:20] = [1, 1, 4]
    args[24:26] = [1, int(sign > 0)]
    if k == "SWV":
        hz = cfg["frequency"]
        if not 2 <= hz <= 100:
            raise ValueError("当前方波模式支持 2 至 100 Hz 整数频率")
        slot = 22
        period = 1 / hz
        args[0] += sign * 10 * (step - amp)
        args[3:7] = [*delta(sign * (inc - 2 * amplitude)), *delta(sign * 2 * amplitude)]
        args[7] = RANGE
        clk = clock(0.5 / hz)
        args[9:12] = clk
        args[15] = n
        divider = 125000 // hz
        filters = (5, 6, 5) if hz <= 8 else (3, 5, 4) if hz <= 83 else (3, 4, 3)
    else:
        ms, width, sample = (cfg[key] for key in ("period_ms", "width_ms", "sample_us"))
        if (
            not 100 <= ms <= 500
            or not 10 <= width <= min(ms // 2, 100)
            or not 1000 <= sample <= min(20000, 500 * width)
            or sample % 100
        ):
            raise ValueError(
                "四字节脉冲支持 100–500 ms 周期、10–100 ms 脉宽、1–20 ms 采样窗（0.1 ms 间隔），各时间须符合半周期和半脉宽条件"
            )
        slot = 19
        period = ms / 1000
        if k == "DPV":
            args[0] += sign * 10 * step
            args[2:6] = [*delta(sign * (inc - amplitude)), *delta(sign * amplitude)]
        else:
            args[2:6] = [*delta(sign * inc)] * 2
        args[6] = RANGE
        clk = clock(single(period) - single(width / 1000))
        args[8:11] = clk
        args[12:15] = clock(width / 1000)
        args[16] = n
        args[20] = int(k == "NPV")
        divider = int(single(single(sample / 1_000_000) / single(2e-6)))
        filters = (5, 6, 5) if width * 1000 - sample >= 30000 else (3, 5, 4)
    args[21] = divider
    t = Timing(single(period), n, 4, *clk, divider, 0)
    first, band, second = filters
    return Scan(
        k,
        start,
        period,
        n,
        t,
        _setup(first, dac, band, second_filter=second),
        _packet(slot, *args),
        _finish(),
        width=max(abs(start), abs(end)),
        up=sign > 0,
        period_ms=cfg.get("period_ms", 1000 / cfg["frequency"] if k == "SWV" else 0),
        hold_ms=cfg.get("width_ms", 0),
        frequency=cfg.get("frequency", 0),
        end_mv=end,
        step_mv=step,
        amplitude_mv=amp,
        sample_us=cfg.get("sample_us", 0),
    )
