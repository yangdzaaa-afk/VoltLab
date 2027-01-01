"""Native 21.02 four-byte DPV, NPV, DNPV and SWV scans. No load selection."""

from dataclasses import asdict, dataclass

from ..decoders.adc import offset_voltage, single
from ..decoders.pulse_adc import Pulse
from ..decoders.scan_axis import intervals, staircase
from ..ocpt import Timing
from ..requests import packet as _packet
from . import galvanostatic, native_adc
from .common import RANGE, Internal, _finish, _setup
from .dac import delta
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
    second_ms: int = 0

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
        if self.method == "DNPV":
            data["第二脉宽 / ms"] = self.second_ms
        return data


def _double(cfg, dac, sign, inc, period, divider):
    first, second = cfg["width_ms"], cfg["second_ms"]
    if (
        not 2 <= second <= min(100, cfg["period_ms"] // 2)
        or cfg["sample_us"] > 500 * second
        or cfg["period_ms"] - first - second < 10
    ):
        raise ValueError("双脉冲须各自容纳采样窗，第二脉宽 2–100 ms 且不超过半周期，周期余量至少 10 ms")
    a, b, window = single(first / 1000), single(second / 1000), single(cfg["sample_us"] / 1e6)
    clk = clock(single(period) - a - b)
    args = [0] * 37
    args[:6] = [dac, dac, dac + sign * 10 * cfg["amplitude_mv"], *delta(sign * inc), RANGE]
    args[6] = int(cfg.get("open1", False))
    args[8:11] = clk
    # 21.02 reuses the last timer factor when a short interval switches
    # to an unscaled clock. Preserve even the ignored wire word.
    for offset, duration in ((12, a - window), (16, b - window), (20, window)):
        ticks = clock(duration)
        args[offset : offset + 3] = [ticks[0], ticks[1], ticks[2] or args[offset - 2]]
    args[24] = divider
    return args, clk


def resolve(cfg, *, code=None, monitored=False):
    k = cfg["method"]
    keys = {"method", "start_mv", "end_mv", "step_mv"}
    keys |= {"frequency"} if k == "SWV" else {"width_ms", "period_ms", "sample_us"}
    if k != "NPV":
        keys.add("amplitude_mv")
    if k == "DNPV":
        keys.add("second_ms")
        if code is not None and "open1" in cfg:
            if type(cfg["open1"]) is not bool:
                raise ValueError("DNPV 开路字段须为布尔值")
            keys.add("open1")
    if (
        k not in ("DPV", "NPV", "SWV", "DNPV")
        or set(cfg) != keys
        or any(
            type(cfg[key])
            not in ((int, float) if code is not None and key in ("start_mv", "end_mv") else (int,))
            for key in keys - {"method", "open1"}
        )
    ):
        raise ValueError("脉冲参数字段或单位不符")
    start, end, step = (cfg[key] for key in ("start_mv", "end_mv", "step_mv"))
    amp = cfg.get("amplitude_mv", 0)
    if (
        not 1 <= step <= 50
        or max(abs(start), abs(end)) + abs(amp) > 3276
        or k in ("DPV", "DNPV")
        and not 1 <= abs(amp) <= 500
        or k == "SWV"
        and not 1 <= amp <= 500
    ):
        raise ValueError("脉冲电位、步长或幅度超出已核对的 DAC 编码范围")
    n = intervals(k, start / 1000, end / 1000, step / 1000)
    # The finite fixture has its own limit. For an explicit physical
    # program, validate the original constructor's X/Y capacity including
    # all three simultaneous SWV traces. DAC limits apply independently.
    capacity = 4000 if code is None else 256000 // (3 if k == "SWV" else 1)
    if not 2 <= n <= capacity:
        raise ValueError(f"脉冲扫描需 2 至 {capacity} 个完整台阶")
    sign = 1 if end > start else -1
    inc = single(step / 1000)
    amplitude = single(amp / 1000)
    dac = 32768 + 10 * start if code is None else native_adc.level(start, code)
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
        minimum_period, minimum_width = (50, 2) if k == "DNPV" else (100, 10)
        if (
            not minimum_period <= ms <= 500
            or not minimum_width <= width <= min(ms // 2, 100)
            or not 1000 <= sample <= min(20000, 500 * width)
            or sample % 100
        ):
            raise ValueError(
                f"{k} 支持 {minimum_period}–500 ms 周期、{minimum_width}–100 ms 脉宽、1–20 ms 采样窗（0.1 ms 间隔），各时间须符合半周期和半脉宽条件"
            )
        period = ms / 1000
        if k != "DNPV":
            slot = 19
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
    if k == "DNPV":
        if width * 1000 - sample < 3000:
            filters = (3, 4, 3)
        slot = 72
        args, clk = _double(cfg, dac, sign, inc, period, divider)
    else:
        args[21] = divider
    t = Timing(single(period), n, 4, *clk, divider, 0)
    first, band, second = filters
    if code is not None:
        # 21.02 changes relay 8 to 7 plus x10 for a short first pulse.
        # DNPV slot 72 keeps its literal word 4 across all twelve decades.
        # Only the setup packets select its range.
        fast = hz == 100 if k == "SWV" else width <= 10
        special = fast and code == 8
        relay = 7 if special else min(code, 9)
        setting_code = 7 if special else code
        base = list(native_adc.step_input(first, dac, band + 4, second, setting_code))
        if special:
            base[3] = (_packet(8, 0, 0, 1), 5)
        v = single(start / 1000)
        if k == "DNPV":
            args[2] = galvanostatic.dac(v + sign * amplitude)
            base = (*base[:17], *base[9:11], *base[17:])
        else:
            pos = 7 if k == "SWV" else 6
            args[pos : pos + 2] = [relay, int(code == 12)]
            if k == "DPV":
                # After the monitored quiet branch the host reuses slot 3,
                # while the unmonitored path biases by one scan increment.
                args[0] = dac if monitored else galvanostatic.dac(v + sign * inc)
            if k == "SWV":
                args[0] = galvanostatic.dac(v + sign * (inc - amplitude))
        return native_adc.Program(t, tuple(base), _packet(slot, *args), _finish(), 1 if k == "NPV" else 2)
    setup = _setup(first, dac, band, second_filter=second)
    if k == "DNPV":
        setup = (*setup[:17], *setup[9:11], *setup[17:])
    return Scan(
        k,
        start,
        period,
        n,
        t,
        setup,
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
        second_ms=cfg.get("second_ms", 0),
    )
