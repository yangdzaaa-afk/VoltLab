"""One pilot and one full two-channel capture per fixed-frequency point.

Internal checks use 5 mV. The external route checks the load separately.
"""

import struct
from dataclasses import asdict, dataclass, field, replace
from time import perf_counter, sleep

from ..decoders.adc import single
from ..ocpt_run import _packet, _stop
from ..trailer import check_phase_stop
from . import dac, fft_clock, fixed_fft, fixed_phase, imp_range, impt_clock, lockin, quiet
from .common import CHECK, SENSITIVITY, _finish, _setup, check_start

# 21.02 synthesizer words and time-base prescaler for this one signal path.
CLOCKS = {2000: (10737, 0, 232), 3000: (16106, 0, 236), 5000: (10459, 1, 166)}
METHODS = ("IMPT", "IMPE")
LABELS = ("|Z|", "Re", "Im")
STEPS = (2, 5)
REPEATS = (5, 10)
N = fft_clock.N
DIVISOR = 63
PILOT_SIZE = 8
WINDOW_SIZE = N * 6
SAMPLE_SIZE = PILOT_SIZE + WINDOW_SIZE
LIMIT = 1e-4
ZERO = _packet(11, 32768)
VOLTAGE_GAIN = 100.0
FILTER = _packet(6, 6, 0, 0)


def range_filter(code):
    if type(code) is not int or not 1 <= code <= 12:
        raise ValueError("定频阻抗灵敏度档位无效")
    return _packet(6, 6, 4 - code, 0) if code < 4 else FILTER


def pilot_code(code, upper, lower, receiver=None):
    """21.02 extrema and span checks precede the full ADC pair."""
    range_filter(code)
    if not -10 <= lower < upper <= 10:
        raise ValueError("定频阻抗试读信号缺失或输入饱和")
    if receiver is not None and receiver.narrow:
        # 75C50C / 75D8E5 use signed opposite edges for weak signals.
        if upper > 1.25 or lower < -1.25 or upper - lower > single(0.8):
            return code - 1
        if upper <= single(0.2) and lower >= -single(0.2):
            return min(code + 1, 5 if receiver.fast else 6) if code <= 5 else code
        return code
    # 75EBDA / 75FF0A compare both weak-signal extrema to the positive
    # edge. A non-flat waveform cannot pass the upward condition.
    bound = 2 if code == 1 else 7 if receiver and receiver.interleaved else 6
    if upper > bound or lower < -bound or upper - lower > (1.5 if code == 1 else 4):
        return code - 1
    return code


def level(potential, ratio):
    # 70D540 and 70D5B0 use the same high word on the second-input path.
    return dac.bias(potential, ratio)[0]


@dataclass(frozen=True)
class Excitation:
    word: int
    coarse: int
    gain: float
    high: bool = False

    @property
    def mux(self):
        if self.high:
            return _packet(123, int(self.gain == 100), int(self.gain >= 10), 0)
        return _packet(123, int(self.gain >= 1000), int(self.gain >= 100), int(self.gain >= 10))


def excitation(mv, *, sweep=False, high=False, timed=False, fixed=None):
    """21.02 FFT drive words and voltage input gain for each receiver path."""
    if sweep:
        if type(mv) not in (int, float) or not 0.01 <= mv <= 700:
            raise ValueError("IMP 交流有效值应在 0.01 至 700 mV 之间")
    elif type(mv) not in (int, float) or not (0.1 if timed else 1) <= mv <= 1500:
        raise ValueError("IMPT 交流幅值限 0.1 至 1500 mV" if timed else "IMPE 交流幅值限 1 至 1500 mV")
    rms = single(mv / 1000)
    # In the fixed receiver the coarse source switches before the ADC
    # pair and the uppermost input has no 100x stage.
    if fixed is not None:
        high = fixed.requested > 10000.1
    coarse = int(high or rms >= 0.1 or fixed is not None and fixed.requested >= 10000)
    drive = rms if coarse else single(10 * rms)
    word = int(single(drive * single(1.414)) * 4095)
    peak = single(rms / single(0.707))
    if not word:
        band = "高频 FFT" if high else "FFT"
        raise ValueError(f"当前幅值在{band}频段的激励字为零，请提高有效值或调整频段")
    first, second = (0.0015, 0.015) if high else (0.015, 0.15)
    gain = 100.0 if peak < first else 10.0 if peak < second else 1.0
    if fixed is not None and fixed.requested > 100000.1:
        gain = min(gain, 10.0)
    return Excitation(word, coarse, gain, high)


def _window_command(frequency, record, amplitude_mv=5, *, timed=False):
    rx = fixed_fft.receiver("IMPT" if timed else "IMPE", frequency)
    return rx.request(excitation(amplitude_mv, timed=timed, fixed=rx), record)


@dataclass(frozen=True)
class Check:
    method: str
    frequency: int
    count: int
    step_mv: float
    up: bool
    amplitude_mv: float = field(default=5, kw_only=True)
    start_mv: float | None = field(default=None, kw_only=True)
    target_mv: float | None = field(default=None, kw_only=True)
    interval = 1.0
    range_code: int = field(default=4, kw_only=True)
    automatic: bool = field(default=False, kw_only=True)
    phase: fixed_phase.Settings | None = field(default=None, kw_only=True)

    @property
    def sensitivity(self):
        return imp_range.manual_sensitivity(self.range_code)

    pulse = False

    @property
    def mode(self):
        return "phase48" if self.phase else "fft24"

    @property
    def mv(self):
        if self.start_mv is not None:
            return self.start_mv
        return (-10 if self.up else 10) if self.method == "IMPE" else 0

    @property
    def end_mv(self):
        return self.mv + (self.count - 1) * (self.step_mv if self.up else -self.step_mv)

    @property
    def receiver(self):
        if self.phase:
            if self.phase.hz != self.frequency:
                raise ValueError("相位积分频率与计划不一致")
            return self.phase.clock(self.range_code)
        return fixed_fft.receiver(self.method, self.frequency)

    @property
    def ac(self):
        if self.phase:
            return lockin.excitation(self.amplitude_mv)
        return excitation(self.amplitude_mv, timed=self.method == "IMPT", fixed=self.receiver)

    def from_adc(self, rows, *, external=False):
        index = int(self.receiver.narrow)
        return self.channel(rows[index], rows[index + 2], external=external)

    def channel(self, current, voltage, *, external=False):
        return Input(
            self.method,
            self.count,
            self.frequency,
            current["zero"],
            current["gain"],
            voltage["zero"],
            voltage["gain"],
            external=external, code=self.range_code, voltage_gain=self.ac.gain,
        )

    def positions(self):
        x = single(self.mv / 1000)
        step = single((self.step_mv if self.up else -self.step_mv) / 1000)
        for i in range(self.count):
            yield x
            x = single(x + step)

    def setup(self, ratio):
        base = list(_setup(1, 32768, 0))
        # Generic initialization code 3 is independent of the subsequent slot 120.
        base[2] = (_packet(0, 3), 18)
        first = self.mv / 1000
        base[10] = (_packet(4, dac.bias(first, ratio)[0]), 2)
        if self.phase:
            return fixed_phase.setup(self, base, ratio)
        offset = (_packet(5, level(first, ratio), 1), 2)
        return (
            *base[:17],
            *base[9:11],
            *base[17:],
            *self.receiver.selector(self.range_code, setup=True),
            offset,
            (self.ac.mux, 5),
            (ZERO, 2),
            *(((_packet(43, 1), 0),) if self.receiver.fast else ()),
            (_packet(9, 0, 0) if self.receiver.narrow else _packet(9, 1, 1), 5),
            offset,
            (self.ac.mux, 5),
        )

    def steps(self, index, x, ratio, *, selection=None):
        if self.phase:
            yield from fixed_phase.prefix(self, index, x, ratio)
            yield from fixed_phase.integrate(self, x, ratio, self.receiver, self.range_code)
            return
        if index and self.method == "IMPE":
            yield _packet(4, dac.bias(x, ratio)[0]), 2
        code = self.range_code if selection is None else selection.code
        # A pilot may move several ranges. Never repeat the DC step.
        while True:
            yield from self.pilot_steps(x, ratio, code)
            if selection is None or selection.code == code:
                break
            code = selection.code
        yield from self.capture_steps(x, ratio, code)

    def pilot_steps(self, x, ratio, code):
        rx = self.receiver
        if self.automatic:
            yield from rx.selector(code)
        yield _packet(5, level(x, ratio), 1), 2
        yield self.ac.mux, 5
        if rx.interleaved:
            yield _packet(38), 0
        yield from rx.filters(code, record=False)
        yield rx.request(self.ac, False), 0

    def capture_steps(self, x, ratio, code):
        rx = self.receiver
        yield from rx.filters(code, record=True)
        if not rx.narrow or rx.fast:
            yield _packet(5, level(x, ratio), 1), 2
            yield self.ac.mux, 5
        yield rx.request(self.ac, True), 0

    def finish(self, last=None):
        exit_steps = _finish()
        return (
            (ZERO, 2),
            (_packet(1), 17),
            (_packet(43, 0), 0),
            *exit_steps[:-1],
            (_packet(98, 0, 0, 1, 5368, 0, 0, 0), 0),
            exit_steps[-1],
        )

    def verification(self, ratio):
        return dict(ratio=ratio, dc=[[dac.bias(x, ratio)[0], level(x, ratio)] for x in self.positions()])


@dataclass(frozen=True)
class Timed(Check):
    spacing_ms: int = 1000
    duration_ms: int = 5000
    paged: bool = field(default=False, kw_only=True)

    def verification(self, ratio):
        if not self.paged:
            return super().verification(ratio)
        # A timed experiment has just one DC setting, regardless of how
        # many windows are polled. Avoid allocating one list per attempt.
        x = next(self.positions())
        return dict(ratio=ratio, dc=[[dac.bias(x, ratio)[0], level(x, ratio)]], repeat=self.count)

    @property
    def clock_options(self):
        if self.phase:
            return dict(phase_ms=self.phase.window_ms)
        return dict(interleaved=self.receiver.interleaved)

    def __post_init__(self):
        windows, _ = impt_clock.bounds(
            self.spacing_ms, self.duration_ms, paged=self.paged, **self.clock_options
        )
        if (
            type(self.count) is not int
            or type(self.step_mv) is not int
            or self.up is not True
            or (self.method, self.count, self.step_mv) != ("IMPT", windows, 0)
        ):
            raise ValueError("IMPT 定时窗或定频 FFT 设置无效")

    @property
    def elapsed_ms(self):
        return impt_clock.bounds(
            self.spacing_ms, self.duration_ms, paged=self.paged, **self.clock_options
        )[1]

    def channel(self, current, voltage, *, external=False):
        if external is not True:
            raise ValueError("IMPT 定时方案须选择独立 WE1 外接入口")
        return TimedInput(
            self.method, self.count, self.frequency, current["zero"], current["gain"],
            voltage["zero"], voltage["gain"], external=True, code=self.range_code,
            voltage_gain=self.ac.gain,
        )


def resolve(settings):
    method = settings["method"]
    f = settings["frequency"]
    if type(f) is not int or f not in CLOCKS or type(method) is not str:
        raise ValueError("请核对阻抗检查频率")
    if method == "IMPE" and set(settings) == {"method", "frequency", "step_mv", "up"}:
        d = settings["step_mv"]
        up = settings["up"]
        if type(d) is int and d in STEPS and type(up) is bool:
            return Check(method, f, 1 + 20 // d, d, up)
    if method == "IMPT" and set(settings) == {"method", "frequency", "windows"}:
        n = settings["windows"]
        if type(n) is int and n in REPEATS:
            return Check(method, f, n, 0, True)
    raise ValueError("请核对内置电阻阻抗检查的步长、方向或点数")


def split_pairs(data):
    """Deinterleave three-byte current and voltage samples without editing the wire frame."""
    pairs = memoryview(data)
    return b"".join(pairs[i : i + 3] for base in (0, 3) for i in range(base, len(data), 6))


class WindowInput:
    # Existing diagnostics keep their own conservative limits. Sample codecs
    # supply a reviewed, immutable envelope, including across range changes.
    limits = None

    @property
    def current_limit(self):
        return self.limits.current if self.limits is not None else LIMIT

    full_scale = 10.0
    second_scale = 10.0
    interval = 1.0
    mode = "fft24"
    divider = DIVISOR
    sensitivity = SENSITIVITY
    external = False

    def coefficients(self):
        return (
            dict(zero=self.adc_zero, gain=self.adc_gain),
            dict(zero=self.second_zero, gain=self.second_gain),
        )

    def calibration(self, index):
        return (10.0, self.adc_zero, self.adc_gain, self.second_zero, self.second_gain)

    def check_calibration(self):
        for row in self.coefficients():
            z, g = row["zero"], row["gain"]
            if (
                type(z) not in (int, float)
                or type(g) not in (int, float)
                or not (abs(z) < single(0.12) and single(0.95) < g < single(1.05))
            ):
                raise ValueError("阻抗检查必须提供两路有效 ADC 标定")

    def frame_size(self, index):
        return self.size

    def unpack(self, raw, index):
        return raw[-WINDOW_SIZE:], N, DIVISOR

    def _validated(self, raw, index):
        if type(index) is not int or not 1 <= index <= self.length:
            raise ValueError("阻抗采样点号异常")
        if len(raw) != self.frame_size(index):
            raise ValueError("阻抗双通道采样窗长度不符")
        pilot = self.pilot(raw[:PILOT_SIZE]) if self.has_pilot else ()
        data, n, div = self.unpack(raw, index)
        span, z1, g1, z2, g2 = self.calibration(index)
        v_limit = span * 0.98
        if self.external:
            headroom = self.limits.headroom if self.limits is not None else 0.05
            v_limit = min(v_limit, headroom * self.window(index).settings[0][4])
        for offset, z, g, limit in (
            (0, z1, g1, self.current_limit / self.sensitivity),
            (3 * n, z2, g2, v_limit),
        ):
            counts = [int.from_bytes(data[i : i + 3], "little") for i in range(offset, offset + 3 * n, 3)]
            if max(counts) > div * 65535:
                raise ValueError("阻抗原码超出累加范围")
            for count in (min(counts), max(counts)):
                v = single(single((single(count / div) - 32768) * span / 32768 - z) / g)
                if abs(v) >= limit or (self.external and offset == 0 and abs(v) >= span * 0.98):
                    raise IOError("阻抗检查输入超出预期，已中止")
        return pilot, data

    def validate(self, raw, index=1):
        return self._validated(raw, index)[0]

    def sample(self, raw, index):
        pilot, data = self._validated(raw, index)
        point = self.window(index).sample(data, index, 0.0)
        if point.auxiliary[6] != point.auxiliary[5] or point.auxiliary[7] != point.auxiliary[5]:
            raise IOError("电流或电压主频偏离目标频点，不能确认阻抗")
        return point, pilot


@dataclass(frozen=True)
class Input(WindowInput):
    method: str
    length: int
    frequency: int
    adc_zero: float
    adc_gain: float
    second_zero: float
    second_gain: float
    external: bool = False
    code: int = field(default=4, kw_only=True)
    voltage_gain: float = field(default=VOLTAGE_GAIN, kw_only=True)

    def check_gain(self):
        if type(self.voltage_gain) is not float or self.voltage_gain not in (1.0, 10.0, VOLTAGE_GAIN):
            raise ValueError("阻抗电压通道增益无效")
        if not self.external and self.voltage_gain != VOLTAGE_GAIN:
            raise ValueError("内阻检查增益不符")

    @property
    def sensitivity(self):
        return imp_range.manual_sensitivity(self.code)

    has_pilot = True

    @property
    def receiver(self):
        return fixed_fft.receiver(self.method, self.frequency)

    @property
    def size(self):
        return self.receiver.size

    @property
    def divider(self):
        return self.receiver.divider

    @property
    def full_scale(self):
        return self.receiver.span

    second_scale = full_scale

    def calibration(self, index):
        return (self.receiver.span, self.adc_zero, self.adc_gain, self.second_zero, self.second_gain)

    def unpack(self, raw, index):
        data = raw[PILOT_SIZE:]
        if self.receiver.interleaved:
            data = split_pairs(data)
        return data, self.receiver.n, self.divider

    def __post_init__(self):
        range_filter(self.code)
        self.check_gain()
        if type(self.external) is not bool or not self.external and self.code != 4:
            raise ValueError("阻抗接线类型无效")
        if self.limits is not None:
            fixed_fft.receiver(self.method, self.frequency)
        elif (
            self.method not in METHODS
            or not fft_clock.supported(self.frequency)
            or not self.external
            and self.frequency not in CLOCKS
        ):
            raise ValueError("阻抗检查的接收设置异常")
        self.check_calibration()
        maximum = 10000 if self.limits is not None else 21
        allowed = range(2, maximum + 1) if self.external and self.method == "IMPE" else (5, 10, 11)
        if type(self.length) is not int or self.length not in allowed:
            raise ValueError("阻抗采样计划与窗数不符")

    def window(self, index=1):
        # FFT runs on the analysis computer, not in the minimal serial helper.
        from ..decoders.fft_adc import Window

        rx = self.receiver
        return Window(
            self.method,
            self.mode,
            # A timed receiver validates the running index in _validated().
            # Each fixed-frequency FFT consumes only this one ADC pair.
            1 if self.method == "IMPT" and self.limits is not None else self.length,
            rx.n,
            rx.span,
            self.adc_zero,
            self.adc_gain,
            rx.span,
            self.second_zero,
            self.second_gain,
            [(rx.frequency, rx.period, rx.divider, self.sensitivity, self.voltage_gain)],
        )

    def pilot_values(self, data):
        if len(data) != PILOT_SIZE:
            raise ValueError("阻抗试读长度不符")
        upper, lower, total = struct.unpack("<HHI", data)
        rx = self.receiver
        if upper < lower or total > rx.n * 65535:
            raise ValueError("阻抗试读原码异常")
        values = tuple(
            single(single((k - 32768) * rx.span / 32768 - self.adc_zero) / self.adc_gain)
            for k in (upper, lower, single(total) / rx.n)
        )
        if self.limits is not None:
            if max(map(abs, values)) >= rx.span * 0.98:
                raise IOError("定频阻抗试读接近输入饱和")
            if max(map(abs, values)) * self.sensitivity >= self.current_limit:
                raise IOError("定频阻抗试读触及样品电流限值")
        elif max(map(abs, values)) * self.sensitivity >= LIMIT:
            raise IOError("阻抗试读电流超过 100 µA 检查窗口")
        # A 5 mV probe should not span 100 µA peak-to-peak on 1 kΩ.
        # The other analog routing can be below the absolute bound at zero DC.
        if self.limits is None and (values[0] - values[1]) * self.sensitivity >= LIMIT:
            raise IOError("阻抗试读峰峰值异常，请核对双通道增益")
        return values

    def pilot(self, data):
        values = self.pilot_values(data)
        if self.external and pilot_code(self.code, *values[:2], self.receiver) < self.code:
            raise IOError("阻抗试读要求降低增益，当前接线未放行该切换，已停止")
        return values


@dataclass(frozen=True)
class TimedInput(Input):
    def __post_init__(self):
        range_filter(self.code)
        self.check_gain()
        if (
            type(self.length) is not int
            or self.external is not True
            or self.method != "IMPT"
            or self.limits is None
            and not fft_clock.supported(self.frequency)
            or not impt_clock.MAX_ATTEMPTS
            <= self.length
            <= impt_clock.max_windows(self.receiver.interleaved, sample=self.limits is not None)
        ):
            raise ValueError("IMPT 定时窗设置异常")
        self.check_calibration()


class FixedRange:
    """Track each actual pilot and prevent upward rebound within a window."""

    def __init__(self, spec):
        if spec.code != 4 or spec.limits is None or not spec.external:
            raise ValueError("定频自动档需要从已核对的 100 µA/V 启动")
        self.spec = spec
        self.changes = []
        self.index = 0

    @property
    def code(self):
        return self.spec.code

    @property
    def change(self):
        return self.changes[-1] if self.changes else None

    def changed(self, index, raw):
        if index != self.index:
            self.index = index
            self.falling = False
            self.adjustments = 0
        # The current limit is applied before a possible range change.
        values = self.spec.pilot_values(raw)
        target = pilot_code(self.code, *values[:2], self.spec.receiver)
        if self.code == target or target > self.code and (self.falling or self.adjustments >= 6):
            return False
        if target < 1:
            raise IOError("定频阻抗试读要求超出 0.1 A/V 的量程，已停止")
        self.falling |= target < self.code
        self.adjustments += 1
        self.changes.append(dict(window=index, pilot_hex=raw.hex(), initial=self.code, selected=target))
        self.spec = replace(self.spec, code=target)
        return True

    def record(self, series):
        # Preserve the original file shape for a single 4 -> 3 transition.
        if len(self.changes) == 1 and self.code == 3:
            series["fixed_downshift"] = self.change
        else:
            series.pop("fixed_downshift", None)
            series["fixed_changes"] = self.changes


def _initial_packet(link, plan, packet, delay):
    # Separate timing margin from the host's nominal per-command delays.
    if plan.method == "IMP" and packet == ZERO and "connection_check" not in link.trace:
        delay += 40
    link.request(packet, wait_ms=delay)


def connection_test(link, plan, ratio, rows, *, preflight, check):
    """The startup prefix and neutral exit only. No acquisition request."""
    prefix = plan.setup(ratio)[:13]
    if (
        plan.method != "IMP"
        or check != CHECK
        or prefix[-1][0] != check
        or [int.from_bytes(p[:2], "little") for p, _ in prefix]
        != [6, 126, 0, 8, 9, 43, 145, 39, 74, 3, 4, 11, 12]
    ):
        raise ValueError("启动检查序列不匹配")
    link.trace["exit_sequence"] = "pending"
    try:
        for packet, delay in prefix[:-1]:
            _initial_packet(link, plan, packet, delay)
        check_start(link, rows[0], plan.mv, preflight)
    finally:
        if link.aligned:
            for packet, delay in plan.finish(0):
                link.request(packet, wait_ms=delay)
            link.trace["exit_sequence"] = "sent"


def external_setup(plan, ratio):
    if not -10 <= plan.mv <= 10 or (
        isinstance(plan, Check)
        and (not -10.000001 <= plan.end_mv <= 10.000001 or not 0 <= plan.step_mv <= 10)
    ):
        raise ValueError("外接模拟池阻抗直流电位或步长超出保护范围")
    return relay_setup(plan, ratio)


def relay_setup(plan, ratio):
    """Insert the external relay only at the proved native prefix.

    Actual 21.02 replay: fixed-frequency record index 19 after slots 3/4;
    FFT sweep index 21 after slots 120/117. The independently replayed
    low-frequency sweeps insert at setup index 24; the two table uploads
    expand the on-wire index in a cache miss without changing this prefix.
    """
    # The acquisition factory validates the concrete canonical class first.
    # Do not import the higher-level driver here (it owns this codec).
    if (
        isinstance(plan, Check)
        and (plan.method not in ("IMPE", "IMPT") or plan.method == "IMPT" and type(plan) is not Timed)
        or not isinstance(plan, Check)
        and plan.method != "IMP"
    ):
        raise ValueError("外接阻抗切换仅适用于已核对的有限路径")
    setup = plan.setup(ratio)
    if isinstance(plan, Check):
        index, before = (21, (74, 67, 3, 4)) if plan.phase else (19, (3, 4))
    elif plan.low < 100:
        index, before = 24, (34, 11, 74, 67, 3, 4, 120, 117)
    else:
        index, before = 21, (120, 117)
    slots = tuple(int.from_bytes(p[:2], "little") for p, _ in setup[:index + 2])
    if slots[index-len(before):index] != before or slots[index:index+2] != (6, 6):
        raise ValueError("外接阻抗原厂切换位置不符")
    if any(int.from_bytes(p[:2], "little") == 2 for p, _ in setup):
        raise ValueError("外接阻抗设置已含不明接通指令")
    return (*setup[:index], (_packet(2), 17), *setup[index:])


def execute(link, plan, ratio, rows, ready, received, cancel, *, preflight, check, external=False):
    if type(external) is not bool:
        raise ValueError("阻抗接线类型无效")
    if isinstance(plan, Check) and (
        plan.phase is not None
        or isinstance(plan, Timed)
        and plan.paged
        or type(plan.amplitude_mv) not in (int, float)
        or not fft_clock.supported(plan.frequency)
        or type(plan.range_code) is not int
        or not 3 <= plan.range_code <= 6
        or type(plan.automatic) is not bool
        or plan.automatic
        and plan.range_code != 4
        or not external
        and (plan.frequency not in CLOCKS or plan.range_code != 4 or plan.automatic)
        or not (plan.amplitude_mv == 5 or external and 1 <= plan.amplitude_mv <= 5)
    ):
        raise ValueError("定频阻抗时钟或幅值未核对，WE1 模拟池限 1 至 5 mV")
    if plan.method == "IMP":
        plan.check_fixture(external)
        if plan.range_code != 4:
            raise ValueError("扫频台架程序的量程固定。请从样品测量审核手动档。")
    if type(plan) is Timed and not external:
        raise ValueError("IMPT 定时入口仅允许原 WE1 外接台架")
    if not external and (getattr(plan, "start_mv", None) is not None or getattr(plan, "target_mv", None) is not None or (plan.method=="IMP" and plan.mv)):
        raise ValueError("内阻路径未核对自定义阻抗起点")
    automatic = plan.method == "IMP" and getattr(plan, "automatic", False)
    if plan.method == "IMP" and (automatic or plan.amplitude_mv != 5) and (
        not external or plan.amplitude_mv not in (2, 5)
        or not fft_clock.supports_sweep(plan.low, plan.high, plan.density, automatic=automatic)
    ):
        raise ValueError("扫频自动量程及低幅激励尚未核对该路径")
    setup = external_setup(plan, ratio) if external else plan.setup(ratio)
    spec = plan.from_adc(rows, external=external)
    return run_windows(
        link,
        plan,
        ratio,
        rows,
        ready,
        received,
        cancel,
        setup=setup,
        spec=spec,
        preflight=preflight,
        check=check,
    )


def quiet_exit(plan):
    """After zeroing the bias, release the relay (and clear 43 for fixed frequency)."""
    return (2 if plan.method == "IMP" else 3, 100)


def _settle_phase(milliseconds, cancel):
    """Let an operator end long analogue settling before launching a window."""
    until = perf_counter() + milliseconds / 1000
    while not cancel():
        remaining = until - perf_counter()
        if remaining <= 0:
            break
        sleep(min(0.025, remaining))


def needs_wave(plan):
    return plan.low < 100 if plan.method == "IMP" else plan.phase is not None


def run_windows(
    link,
    plan,
    ratio,
    rows,
    ready,
    received,
    cancel,
    *,
    setup,
    spec,
    preflight,
    check,
    wave=None,
    hold=None,
    bias=None,
):
    """Shared finite-window transport with the reviewed codec and routing."""
    external = spec.external
    sample = spec.limits is not None
    if sample and needs_wave(plan) and wave is None:
        raise ValueError("缺少已核对的交流输出波形")
    automatic = plan.method == "IMP" and getattr(plan, "automatic", False)
    phased = sample and plan.method in METHODS and plan.phase is not None
    if bias is not None and (not sample or not external):
        raise ValueError("阻抗直流电流偏置需要已核对的普通样品输入")
    tracker = fixed_phase.Selection(plan, spec) if phased else None
    selection = (
        FixedRange(spec) if sample and plan.method in METHODS and plan.automatic and not phased else None
    )
    link.trace["dac"] = plan.verification(ratio)
    series = link.trace["series"] = dict(
        spec=asdict(spec), state="initializing", received=0, internal=not external, isolated=not external
    )
    if plan.method == "IMP" and not series["spec"].get("manual_codes"):
        series["spec"].pop("manual_codes", None)
    if sample and plan.method == "IMP":
        series["spec"]["averaging"] = plan.averaging.recorded(plan.low)
    if tracker:
        series["phase_changes"] = tracker.changes
    timed = isinstance(plan, Timed)
    timer = impt_clock.Clock(plan.spacing_ms, plan.duration_ms, **plan.clock_options) if timed else None
    if external:
        series.update(
            external=True,
            load="sample" if sample else "original-we1-passive-dummy",
            expected_points=None if timed or (automatic and plan.adaptive) else plan.count,
        )
    if timed:
        series.update(
            timed_windows=[],
            window_guard=plan.count,
            clock_guard_ms=timer.elapsed_ms,
            spacing_ms=plan.spacing_ms,
            duration_ms=plan.duration_ms,
        )
    if timed and plan.paged:
        if not sample:
            raise ValueError("分块定时记录须使用样品采集入口")
        from .impt_buffer import Feed

        series["timed_windows"] = Feed(link, tracker or selection)
        if tracker:
            series["phase_changes"] = tracker.changes
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return

    def configure(packet, delay, index):
        if bias is not None:
            bias.observe(packet)
            # 21.02 places the long integration settle after slot 11.
            if packet[0] == 123 and delay > 5 and index >= bias.first:
                bias.extra_wait = delay - 5
                delay = 5
        # Finish the command itself before allowing an interrupt. The long
        # low-pass settle and extra synthesizer dwell have no inbound frame.
        if sample and (plan.method == "IMP" or phased) and delay > 300 and packet[0] in (117, 123):
            minimum = 100 if packet[0] == 117 else 5
            link.request(packet, wait_ms=minimum)
            _settle_phase(delay - minimum, cancel)
        else:
            link.request(packet, wait_ms=delay)

    def abort_pending():
        if not cancel() or link.port.in_waiting:
            return False
        _stop(link)
        try:
            check_phase_stop(link.trace["stop"], check_echo=False)
        except ValueError as exc:
            raise IOError(str(exc)) from exc
        return True

    def read_window(packet, size, timeout, index, pilot=None, *, probing=False):
        nonlocal pause_after, pause_ms
        try:
            if sample and packet[:2] == bytes([53, 0]):
                data = link.request(packet, size=size, timeout=timeout, abort_pending=abort_pending)
                if data is None:
                    series["phase_abort"] = dict(index=index, probe=probing)
                    series["state"] = "cancelled"
                    pause_after, pause_ms = 2, 100
                return data
            return link.request(packet, size=size, timeout=timeout)
        except OSError:
            if external and link.steps:
                step = link.steps[-1]
                slot = int.from_bytes(packet[:2], "little")
                if step.get("slot") == slot and "partial_hex" in step:
                    rejected = dict(
                        index=index,
                        slot=slot,
                        partial=step["bytes"] < size,
                        expected_bytes=size,
                        raw=step["partial_hex"],
                    )
                    if pilot is not None:
                        rejected["pilot"] = pilot.hex()
                    if "extra_bytes" in step:
                        rejected.update(
                            extra_bytes=step["extra_bytes"], extra_prefix_hex=step["extra_prefix_hex"]
                        )
                    series["rejected"] = rejected
            raise

    def deliver(raw, elapsed, index):
        if timed:
            # A rejected-for-storage but complete native window
            # is still real evidence, and is not silently lost.
            from hashlib import sha256

            raw_ms = int((perf_counter() - start) * 1000)
            if not impt_clock.arrival_valid(
                elapsed,
                raw_ms,
                series["timed_windows"][-1]["received_s"] if series["timed_windows"] else -1,
                limit=timer.elapsed_ms,
            ):
                series["timed_unaccepted"] = dict(
                    raw_hex=raw.hex(), received_s=elapsed, decision_ms=raw_ms
                )
                raise IOError("IMPT 完整窗的真实计时异常或已触发保护")
            verdict = timer.feed(raw_ms)
            event = dict(
                asdict(verdict), received_s=elapsed, decision_ms=raw_ms, sha256=sha256(raw).hexdigest()
            )
            if not verdict.stored:
                event["raw_hex"] = raw.hex()
            series["timed_windows"].append(event)
            series.pop("timed_pending_pilot", None)
            if verdict.stored:
                received(raw, elapsed)
                series["received"] = timer.stored
        else:
            received(raw, elapsed)
            series["received"] = index

    last = 0
    pause_after, pause_ms = None, 0
    link.trace["exit_sequence"] = "pending"
    try:
        if external:
            # Neutralize the same inherited switches as the independently
            # verified WE1 ADC path before any external output is enabled.
            series["baseline_slots"] = []
            for packet, delay in ((_packet(1), 17), (_packet(93, 0), 3),
                                  (_packet(94, 0), 3), (_packet(95, 0), 3),
                                  (_packet(92, 1), 3), (_packet(91, 1), 3)):
                if cancel():
                    series["state"] = "cancelled"
                    return
                link.request(packet, wait_ms=delay)
                series["baseline_slots"].append(int.from_bytes(packet[:2], "little"))
        for packet, delay in setup:
            if bias is not None:
                bias.observe(packet)
            if cancel():
                series["state"] = "cancelled"
                return
            if packet == quiet.CURRENT:
                if not sample or hold is None:
                    raise ValueError("阻抗静置监测未设置")
                series["state"] = "quiet"
                pause_after, pause_ms = quiet_exit(plan)
                if not hold():
                    series["state"] = "cancelled"
                    return
                pause_after = None
            elif packet == lockin.WAVE_QUERY:
                lockin.prepare(link, wave)
            elif packet == check:
                if sample:
                    preflight(link, rows[0], plan.mv)
                else:
                    check_start(link, rows[0], plan.mv, preflight)
                if external and not sample and abs(link.trace["connection_check"]["potential_V"]) > 0.05:
                    raise IOError("外接阻抗启动电位超出 WE1 的 0.05 V 窗口")
            elif external and packet == _packet(2):
                if link.trace.get("connection_check", {}).get("passed") is not True:
                    raise IOError("外接阻抗缺少启动检查")
                # Native replay records 1 ms on both sides of this
                # complete transaction, independently of the 17 ms settle.
                sleep(0.001)
                link.request(packet, wait_ms=delay)
                series["external_route"] = {"slot": 2, "wait_ms": 17}
                sleep(0.001)
            else:
                _initial_packet(link, plan, packet, delay)
        series["state"] = "receiving"
        start = perf_counter()
        if automatic:
            # The scout establishes the first range. Neither the scout nor
            # short pilot replies are measurement points (21.02, 0x7992F9).
            evidence = series["autorange"] = dict(pilots=[])
            feedback = imp_range.Feedback(spec, spec.current_limit)
            if sample:
                evidence["revision"] = 3 if plan.adaptive else 2
            while True:
                for packet, delay in imp_range.probe_steps(plan, feedback.code, ratio):
                    if cancel():
                        series["state"] = "cancelled"
                        return
                    if bias and not bias.before(link, packet[0], 1, cancel, _settle_phase):
                        series["state"] = "cancelled"
                        return
                    if packet[0] == 53:
                        probe = read_window(packet, lockin.LENGTH, plan.tones[0].timeout, 1, probing=True)
                        last = 1
                        if probe is None:
                            return
                        evidence["pilots"].append(probe.hex())
                    elif packet[0] in (99, 100):
                        probe = read_window(packet, imp_range.PILOT_BYTES, 0.8, 1)
                        last = 1
                        evidence["pilots"].append(probe.hex())
                    else:
                        configure(packet, delay + (10 if packet[:2] == b"\x78\x00" else 0), 1)
                if bias:
                    checked = bias.guarded(feedback.active())
                    feedback.limit = checked.current_limit
                    if feedback.tone.integrated:
                        checked.validate(probe, 1)
                if not feedback.probe(probe, len(evidence["pilots"])):
                    break
            if cancel():
                series["state"] = "cancelled"
                return
            if plan.tones[0].integrated:
                scout = bytes.fromhex(evidence["pilots"].pop())
            else:
                scout = read_window(
                    plan.tones[0].request(plan.amplitude_mv), spec.frame_size(1), plan.tones[0].timeout, 1
                )
            evidence["scout"] = scout.hex()
            evidence["sha256"] = imp_range.digest(evidence)
            probe_spec = feedback.active()
            if bias:
                probe_spec = bias.guarded(probe_spec)
            prior, _ = probe_spec.sample(scout, 1)
        for i, x in enumerate(plan.positions()):
            if timed and cancel():
                series["state"] = "cancelled"
                return
            if timed and perf_counter() - start >= timer.elapsed_ms / 1000:
                raise IOError("IMPT 实际计时超过保护上限，未完成")
            pilot = None
            if tracker:
                tracker.begin(i + 1)
                active = tracker.spec
                commands = tracker.commands(x, ratio)
            elif automatic:
                feedback.select(prior, i + 1)
                active = feedback.active()
                commands = feedback.commands(plan, i, x, ratio)
            elif selection is not None:
                active = selection.spec
                commands = plan.steps(i, x, ratio, selection=selection)
            else:
                active = spec.selected(i + 1) if plan.method == "IMP" else spec
                commands = plan.steps(i, x, ratio)
            for packet, delay in commands:
                if cancel():
                    series["state"] = "cancelled"
                    return
                if bias and not bias.before(link, packet[0], i + 1, cancel, _settle_phase):
                    series["state"] = "cancelled"
                    return
                if packet[:2] == b"\x35\x00":
                    if bias:
                        active = bias.guarded(active)
                    tone = active.tone(i + 1)
                    if not tone.integrated or packet != tone.request():
                        raise ValueError("低频采集指令与计划不符")
                    raw = read_window(packet, lockin.LENGTH, tone.timeout, i + 1)
                    last = i + 1
                    if raw is None:
                        series["phase_abort"]["code"] = active.code
                        return
                    elapsed = perf_counter() - start
                    try:
                        if tracker:
                            if bias:
                                active.validate(raw, i + 1)
                            if tracker.changed(raw):
                                active = tracker.spec
                                continue
                            active.sample(raw, i + 1)
                            series["phase_prior"] = active.prior
                            series["range_code"] = active.code
                        elif external:
                            prior, _ = active.sample(raw, i + 1)
                            if automatic:
                                series["range_code"] = active.code
                        else:
                            active.validate(raw, i + 1)
                    except (ValueError, IOError):
                        # Diagnostic evidence only. Never count or plot a rejected response.
                        series["rejected"] = {"index": i + 1, "slot": 53, "raw": raw.hex()}
                        raise
                    deliver(raw, elapsed, i + 1)
                elif packet[:2] not in (b"\x63\x00", b"\x64\x00"):
                    # CP210x can outlast the native 5 ms on 120(4). External
                    # WE1 also saw an echo mismatch before 117 after a repeated
                    # 120(4). Use the same settling margin on repeats, never
                    # retry ambiguous bytes or a measurement command.
                    if (
                        plan.method == "IMP"
                        and packet == _packet(120, 4)
                        and (external or i == 0 or plan.tones[i - 1].high)
                    ):
                        delay += 10
                    configure(packet, delay, i + 1)
                elif spec.has_pilot and pilot is None:
                    pilot = read_window(packet, PILOT_SIZE, 0.8, i + 1)
                    series["last_pilot"] = pilot.hex()
                    if timed:
                        series["timed_pending_pilot"] = pilot.hex()
                    try:
                        if bias:
                            active = bias.guarded(active)
                            active.pilot_values(pilot)
                        if selection is not None:
                            if selection.changed(i + 1, pilot):
                                selection.record(series)
                                active = selection.spec
                                pilot = None
                                continue
                        else:
                            spec.pilot(pilot)
                    except (ValueError, IOError) as exc:
                        if external:
                            series["rejected"] = {"index": i + 1, "slot": packet[0], "pilot": pilot.hex()}
                            if not sample and isinstance(exc, IOError) and plan.amplitude_mv == 5:
                                raise IOError(f"{exc}。请核对原 WE1 接线，可在方案中选择 2 mV") from exc
                        raise
                else:
                    # The finite block takes just over 1 s at 115200 baud.
                    # Complete this read before another echo, even on cancel.
                    if bias and not spec.has_pilot:
                        active = bias.guarded(active)
                    size = spec.frame_size(i + 1) - (PILOT_SIZE if spec.has_pilot else 0)
                    timeout = plan.tones[i].timeout if plan.method == "IMP" else 2.6
                    data = read_window(packet, size, timeout, i + 1, pilot)
                    last = i + 1
                    elapsed = perf_counter() - start
                    raw = (pilot or b"") + data
                    try:
                        active.validate(raw, i + 1)
                        if external:
                            prior, _ = active.sample(
                                raw, i + 1
                            )  # reject incorrect/absent target bin before publication
                            if automatic and feedback.repeat(prior):
                                # A complete but high-gain block is evidence, not a plot point.
                                evidence.setdefault("repeats", []).append(
                                    dict(index=i + 1, code=active.code, raw_hex=raw.hex())
                                )
                                evidence["sha256"] = imp_range.digest(evidence)
                                active = feedback.active()
                                continue
                            if automatic or selection is not None:
                                series["range_code"] = active.code
                    except (ValueError, IOError):
                        if external:
                            series["rejected"] = {"index": i+1, "slot": int.from_bytes(packet[:2], "little"), "raw": raw.hex()}
                        raise
                    deliver(raw, elapsed, i + 1)
            if automatic and feedback.tone.integrated and feedback.tone.frequency < single(plan.low):
                break
            if timed and timer.ended:
                break
        if automatic and plan.adaptive:
            series["last_frequency_Hz"] = feedback.tone.frequency
        if timed:
            if not timer.ended:
                raise IOError("IMPT 达到完整窗保护上限但定时截止未满足；保留已收数据")
            if timer.stored < 2:
                raise IOError("IMPT 未形成两个有效存点；保留已有原始窗")
            series["timed_end"] = "native-stored-time"
        series["state"] = "complete"
    except BaseException as exc:
        if sample:
            series.setdefault(
                "failure", dict(stage=series["state"], message=str(exc) or type(exc).__name__)
            )
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                for index, (packet, delay) in enumerate(plan.finish(last), 1):
                    link.request(packet, wait_ms=delay)
                    if index == pause_after:
                        sleep(pause_ms / 1000)
                        if "phase_abort" in series:
                            series["phase_abort"]["release_ms"] = pause_ms
                        else:
                            series["quiet_release_ms"] = pause_ms
                link.trace["exit_sequence"] = "sent"
            except BaseException:
                series["state"] = "interrupted"
                raise
