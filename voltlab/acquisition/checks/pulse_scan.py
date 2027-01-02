"""Native 21.02 DPV, NPV, DNPV and SWV scans. No load selection."""

from dataclasses import asdict, dataclass

from ..decoders.adc import offset_voltage, single
from ..decoders.pulse_adc import Pulse
from ..decoders.scan_axis import intervals, staircase
from ..ocpt import Timing
from ..requests import packet as _packet
from . import galvanostatic, native_adc
from .common import RANGE, Internal, _finish, _setup
from .dac import delta
from .linear_adc import step_filters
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


def _double(cfg, dac, sign, inc, period, divider, *, product):
    first, second = cfg["width_ms"], cfg["second_ms"]
    max_width = 10_000 if product else 100
    if (
        not 2 <= second <= min(max_width, cfg["period_ms"] / 2)
        or cfg["sample_us"] / 500 > second
        or cfg["period_ms"] - first - second < (0 if product else 10)
    ):
        raise ValueError(
            f"双脉冲须各自容纳采样窗，第二脉宽 2–{max_width} ms 且不超过半周期"
            + ("，须保留基底时间" if product else "，周期余量至少 10 ms")
        )
    a, b, window = single(first / 1000), single(second / 1000), single(cfg["sample_us"] / 1e6)
    base = single(period) - a - b
    if base <= 0 or single(base) < 1e-8:
        raise ValueError("DNPV 计时器量化后未保留基底时间")
    clk = clock(base)
    args = [0] * 37
    mode = 4 if window <= single(0.13107) else 5
    args[:6] = [dac, dac, dac + sign * 10 * cfg["amplitude_mv"], *delta(sign * inc), mode]
    args[6] = int(cfg.get("open1", False))
    args[8:11] = clk
    # 21.02 reuses the last timer factor when a short interval switches
    # to an unscaled clock. Preserve even the ignored wire word.
    for offset, duration in ((12, a - window), (16, b - window), (20, window)):
        ticks = clock(duration)
        args[offset : offset + 3] = [ticks[0], ticks[1], ticks[2] or args[offset - 2]]
    args[24:26] = [divider & 65535, divider >> 16]
    return args, clk


# First binary32 frequencies on each 21.02 SWV filter branch. The
# sensitivity relays have separate thresholds, including a x10 gain switch.
_SQUARE_POLES = (8.335249900817871, 83.35252380371094, 833.5252685546875, 8335.251953125, 83352.515625)
_SQUARE_RELAY = {8: 99.99998474121094, 7: 999.999755859375, 6: 9999.9951171875, 5: 99999.953125}


def _adc_mode(ticks):
    # The host selects the word width before truncating the divider.
    return 5 if ticks > 65535 else 4 if ticks > 255 else 3


def _square_timing(hz, count):
    # 729F27: quarter-cycle integration versus the half-cycle timer.
    quarter = single(0.25 / hz)
    ticks = single(quarter / single(2e-6))
    if hz > 10000.001:
        mode, low, high = 0, 1, 0
    elif hz > single(1200.0061):
        # 725C30 chooses a power-of-two oversampling length for buffered ADC.
        high = int(single(quarter / single(2e-6) + single(0.0001))).bit_length() - 1
        mode, low = 1, 1 << high
    else:
        mode = _adc_mode(ticks)
        low, high = int(ticks) & 0xFFFF, int(ticks) >> 16
    return Timing(single(1 / hz), count, mode, *clock(0.5 / hz), low, high)


def _square_filters(hz):
    pole = 5 - sum(hz >= threshold for threshold in _SQUARE_POLES)
    return (3 if pole == 4 else pole, pole + 1 if pole >= 2 else -4, pole)


def resolve(cfg, *, code=None, monitored=False):
    k = cfg["method"]
    fractional = {"start_mv", "end_mv", "frequency"}
    if k in ("DPV", "NPV"):
        fractional.update(("period_ms", "width_ms"))
    keys = {"method", "start_mv", "end_mv", "step_mv"}
    keys |= {"frequency"} if k == "SWV" else {"width_ms", "period_ms", "sample_us"}
    if k != "NPV":
        keys.add("amplitude_mv")
    if k == "DNPV":
        fractional.update(("period_ms", "width_ms", "second_ms"))
        keys.add("second_ms")
        if code is not None and "open1" in cfg:
            if type(cfg["open1"]) is not bool:
                raise ValueError("DNPV 开路字段须为布尔值")
            keys.add("open1")
    if (
        k not in ("DPV", "NPV", "SWV", "DNPV")
        or set(cfg) != keys
        or any(
            type(cfg[key]) not in ((int, float) if code is not None and key in fractional else (int,))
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
        if code is None and not 2 <= hz <= 100:
            raise ValueError("诊断方波模式支持 2 至 100 Hz 整数频率")
        if not 1 <= hz <= 100000:
            raise ValueError("方波频率应为 1 至 100000 Hz")
        hz = single(hz)
        slot = 22
        period = 1 / hz
        args[0] += sign * 10 * (step - amp)
        args[3:7] = [*delta(sign * (inc - 2 * amplitude)), *delta(sign * 2 * amplitude)]
        args[7] = RANGE
        t = _square_timing(hz, n)
        args[9:12] = [t.reload, t.prescale, t.factor or 0]
        args[15] = n
        args[19] = t.mode
        args[21:23] = [t.low, t.high]
        filters = _square_filters(hz)
    else:
        ms, width, sample = (cfg[key] for key in ("period_ms", "width_ms", "sample_us"))
        minimum_period, minimum_width = (50, 2) if k == "DNPV" else (100, 10)
        if k == "DNPV" and code is not None:
            if (
                not 50 <= ms <= 50_000
                or not 2 <= width <= min(ms / 2, 10_000)
                or not 1000 <= sample <= 500_000
                or sample / 500 > width
            ):
                raise ValueError(
                    "DNPV 周期 0.05–50 s、脉宽 2 ms 至 10 s、采样窗 1–500 ms，须符合半周期和半脉宽条件"
                )
        elif code is not None and k in ("DPV", "NPV"):
            if (
                not 10 <= ms <= 50000
                or not 1 <= width <= min(ms / 2, 10000)
                or sample < 100
                or sample / 500 > width
            ):
                raise ValueError(
                    f"{k} 周期需为 10 ms 至 50 s，脉宽 1 ms 至 10 s 且不超过半周期，采样窗至少 100 µs 且不超过半脉宽"
                )
        elif (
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
            # 7261F3 and 72623E write both timers using the same scratch
            # words. A non-prescaled pulse leaves the prior factor intact.
            args[14] = args[14] or clk[2]
            args[16] = n
            args[20] = int(k == "NPV")
        ticks = single(single(sample / 1_000_000) / single(2e-6))
        divider = int(ticks)
        filters = (5, 6, 5) if width * 1000 - sample >= 30000 else (3, 5, 4)
    if k == "DNPV":
        if width * 1000 - sample < 3000:
            filters = (3, 4, 3)
        slot = 72
        args, clk = _double(cfg, dac, sign, inc, period, divider, product=code is not None)
    elif k != "SWV":
        # 725F77 and 725FAE both skip the write for exactly 255 ticks.
        # The adjacent 511 µs path encodes all 255 ticks as a 4-byte
        # accumulation, preserving precisely the requested 510 µs.
        args[19] = 4 if sample == 510 else _adc_mode(ticks)
        args[21:23] = [divider & 65535, divider >> 16]
    if k != "SWV":
        mode = args[5] if k == "DNPV" else args[19]
        t = Timing(single(period), n, mode, *clk, divider & 65535, divider >> 16)
    first, band, second = filters
    if code is not None:
        # 21.02 changes relay 8 to 7 plus x10 for a short first pulse.
        band += 4
        if k == "SWV":
            special = code in _SQUARE_RELAY and hz >= _SQUARE_RELAY[code]
        elif k in ("DPV", "NPV"):
            special = (code == 8 and width <= 10) or (code == 7 and width <= 1)
            selection = 511 if sample == 510 else sample
            held = single(single(width / 1000) - single(selection / 1e6))
            first, band, second = step_filters(held)
        else:
            # Slot 72 uses word 5 for the ADC width; only the setup selects range.
            first, band, second = step_filters(single(width / 1000) - single(sample / 1e6))
            special = width <= 10 and code == 8
        setting_code = code - 1 if special else code
        relay = min(setting_code, 9)
        base = list(native_adc.step_input(first, dac, band, second, setting_code))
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
