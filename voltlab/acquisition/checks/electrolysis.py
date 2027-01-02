"""BE voltage requests, independent of connection and endpoint policy.

The 21.02 BE entry sends the same bytes for both states of the internal
dummy switch. No inference about physical routing is made from slot 27.
Host cutoffs and actual load limits are evaluated separately.
"""

from dataclasses import dataclass, field, replace

from ..decoders.adc import single
from ..decoders.pulse_adc import Pulse
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .be_history import MAX_WORDS, clock
from .common import RANGE, _finish, _setup, step_input
from .dac import bias
from .galvanostatic import dac

INTERVALS = (0.1, 0.125, 0.2, 0.25, 0.5, 1.0, 2.0)
LEVELS = (-10, -5, 0, 5, 10)


@dataclass(frozen=True)
class Electrolysis:
    mv: int | float
    interval: float
    count: int
    automatic: bool
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    method = "BE"
    range_code: int = field(default=RANGE, kw_only=True)

    @property
    def sensitivity(self):
        return single(10.0**-self.range_code)

    def channel(self, coeff):
        if not self.automatic and self.range_code > 9:
            raise ValueError("BE 附加增益档尚未核对原厂电流换算，不可接收")
        t = self.timing
        return Pulse(
            method=self.method,
            mode=t.mode,
            length=self.count,
            full_scale=10.0,
            adc_zero=coeff["zero"],
            adc_gain=coeff["gain"],
            overflow_at=single(10 * single(0.98)),
            interval=t.interval,
            positive="anodic",
            fixed_code=None if self.automatic else self.range_code,
            divider=t.low + 65536 * t.high,
        )

    def times(self):
        return (single((i + 1) * self.timing.interval) for i in range(self.count))


def validate(mv, interval, points, *, automatic=False):
    if (
        type(mv) is not int
        or mv not in LEVELS
        or type(interval) not in (int, float)
        or interval not in INTERVALS
        or type(automatic) is not bool
    ):
        raise ValueError("请核对 BE 离线对照的电位、量程模式与采样间隔")
    if type(points) is not int or not 2 <= points <= 300 or interval * points > 30:
        raise ValueError("BE 离线对照需 2 至 300 点，时长不超过 30 秒")


def build(mv, interval, points, *, automatic=False, ratio=1.0):
    validate(mv, interval, points, automatic=automatic)
    return continuous(mv, round(interval * 1000), points, automatic=automatic, ratio=ratio)


def validate_clock(mv, ms):
    if type(mv) is not int or not -3276 <= mv <= 3276 or type(ms) is not int or not 100 <= ms <= 100000:
        raise ValueError("BE 单点流需可编码的整毫伏电位、100–100000 ms 间隔")


def _primary(mv, ms, *, automatic, ratio):
    validate_clock(mv, ms)
    return _encode(mv / 1000, ms / 1000, automatic, ratio, False)


def _encode(volts, interval, automatic, ratio, after_pre, code=RANGE):
    if type(code) is not int or code not in range(1, 13):
        raise ValueError("BE 灵敏度须为 1e-1 至 1e-12 A/V 的整十倍档位")
    if type(automatic) is not bool or type(volts) not in (float, int) or not -10 <= volts <= 10:
        raise ValueError("BE 量程模式或参比电位无效")
    hi, lo = bias(volts, ratio)
    c = clock(interval, automatic=automatic)
    dt, mode = c.interval, c.width
    high, low = divmod(c.divider, 65536)
    # In short windows the divider covers ten 1 ms samples. Slot 27
    # preserves the previous timer factor when prescale is 1.
    reload, prescale, factor = _clock(single(0.001) if mode == 3 else dt)
    if factor is None:
        factor = _clock(single(0.1))[2] if after_pre else 0
    args = [0] * 37
    args[:3] = [32768, hi, lo]
    args[7] = 3 if automatic else min(code, 9)
    args[8] = int(not automatic and code == 12)
    args[9:12] = [reload, prescale, factor]
    args[15] = 1
    args[17:23] = [1, 1, mode, 1, low, high]
    args[24:26] = [2, int(volts < 0)]
    args[30] = int(automatic)
    return hi, (dt, mode, reload, prescale, factor, low, high), _packet(27, *args)


def stream_request(mv, ms, *, ratio, automatic=False):
    """The BE primary contains no point or elapsed-time limit."""
    return _primary(mv, ms, automatic=automatic, ratio=ratio)[2]


def continuous(mv, ms, budget, *, ratio, automatic=False, code=RANGE):
    """Compile an ungrouped BE stream. Budget is a host bound, never a firmware endpoint."""
    validate_clock(mv, ms)
    return replace(
        program(mv / 1000, ms / 1000, budget, ratio=ratio, automatic=automatic, code=code), mv=mv
    )


def program(volts, interval, budget, *, ratio, automatic=False, after_pre=False, code=RANGE):
    """Build the unbounded device stream. The budget counts complete ADC words."""
    if type(budget) is not int or not 2 <= budget <= MAX_WORDS:
        raise ValueError("BE 主机接收保护点数无效")
    hi, fields, packet = _encode(volts, interval, automatic, ratio, after_pre, code)
    timing = Timing(fields[0], budget, *fields[1:])
    narrow = abs(single(volts)) <= single(3.2767)
    start = dac(volts) if narrow else 32768
    if automatic:
        init = list(_setup(3, start, 0)[:17])
        init[2] = (_packet(0, 3), 18)
        init[6] = (_packet(145, 1), 0)
        before = after = (init[2], init[3])
    else:
        # First binary32 intervals switching each 21.02 filter. Slot 126
        # tracks the requested spacing even when storage groups 10 ms inputs.
        dt = single(interval)
        first = 5 if dt < 0.09997700899839401 else 6 if dt < 0.9997701048851013 else 7
        second = 8 if dt >= 9.997700691223145 else first
        # The initial filters use the dwell decade. The second slot 6
        # uses its own breakpoints after applying the main DC setpoint.
        relay = min(code, 9)
        band = (
            8
            if dt < 0.29993104934692383
            else 9
            if dt < 2.9993104934692383
            else 10
            if dt < 99.97705841064453
            else 11
        )
        bandwidth = max(0, min(6, band - relay))
        pole = 3 if first < 7 else 5 if second < 8 else 6 if dt < 99.97705841064453 else 7
        init = list(step_input(first, start, second + 5, second, code)[:17])
        before = ((_packet(0, relay), 18),)
        after = () if timing.mode == 3 else ((_packet(6, 5, bandwidth, pole), 100),)
    if not narrow:
        init[10] = (_packet(4, hi), 2)
    setup = (
        *init,
        *before,
        (_packet(6, 0, 0, 0), 100),
        (_packet(3, 32768), 2),
        (_packet(4, hi), 2),
        *after,
    )
    # This entry streams a single-point request until a host-side stop.
    return Electrolysis(
        volts * 1000,
        interval,
        budget,
        automatic,
        timing,
        setup,
        packet,
        ((_packet(1), 17), *_finish()),
        range_code=code,
    )


def calibrated(plan, ratio):
    ms = round(plan.interval * 1000)
    if ms / 1000 != plan.interval:
        raise ValueError("BE 时钟无法无损映射")
    return continuous(
        plan.mv, ms, plan.count, automatic=plan.automatic, ratio=ratio, code=plan.range_code
    )


def preparation(main, mv, duration_ms, ratio):
    """21.02 BE pre-stage and the handoff to the calibrated main request.

    The pre-stage always uses 100 ms and 47500 ticks. Word 25 follows the
    *main* polarity even with the opposite pre-bias. Time is host controlled.
    """
    from .be_history import pre_count

    if type(duration_ms) is not int or duration_ms <= 0:
        raise ValueError("预电解时长需为正整毫秒")
    validate_clock(mv, 100)
    return replace(pre_stage(main, mv / 1000, pre_count(duration_ms / 1000), ratio), mv=mv)


def pre_stage(main, volts, n, ratio):
    from .be_history import PRE

    if type(n) is not int or not 1 <= n <= MAX_WORDS:
        raise ValueError("原厂跳过该预电解时长，或预电解点数过多")
    if type(volts) not in (float, int) or not -10 <= volts <= 10:
        raise ValueError("预电解电位超出原厂参比范围")
    hi, lo = bias(volts, ratio)
    clk = _clock(PRE.interval)
    timing = Timing(PRE.interval, n, PRE.width, *clk, PRE.divider, 0)
    words = [0] * 37
    words[:3] = [32768, hi, lo]
    words[7] = 3 if main.automatic else min(main.range_code, 9)
    words[8] = int(not main.automatic and main.range_code == 12)
    words[9:12] = clk
    words[15] = words[17] = words[18] = 1
    words[19] = PRE.width
    words[21] = PRE.divider
    words[24:26] = [2, int(main.mv < 0)]
    words[30] = int(main.automatic)
    split = -4 if main.automatic else -2 if main.timing.mode == 3 else -3
    setup = (*main.setup[:split], (_packet(3, 32768), 2), (_packet(4, hi), 2), (_packet(6, 6, 0, 6), 100))
    change = ((_packet(1), 17), *main.setup[split:])
    return Electrolysis(
        volts * 1000,
        0.1,
        n,
        main.automatic,
        timing,
        setup,
        _packet(27, *words),
        change,
        range_code=main.range_code,
    )
