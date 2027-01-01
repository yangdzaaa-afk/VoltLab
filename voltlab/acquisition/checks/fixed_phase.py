"""Single-frequency phase integrations (IMPE/IMPT, 21.02 760DAB..763131)."""

from dataclasses import dataclass, replace
from functools import lru_cache

from ..decoders.adc import single
from ..ocpt import _clock
from ..ocpt_run import _packet
from . import dac, imp_range, lockin


def integrated(hz):
    return single(hz) <= 100.01


@dataclass(frozen=True)
class Tone(lockin.Integration):
    """The fixed receiver always uses 4096 phases and a two-word ADC divider."""

    narrow = False

    @property
    def filters(self):
        band = (2, 3, 5, 6, 7)[self.decade]
        return ((_packet(116, band), 5), (_packet(118, band), 100))

    @property
    def maximum_code(self):
        return 8 + self.decade

    def request(self):
        self.check_capacity()
        reload, prescale, factor = _clock(self.period)
        hi, lo = divmod(self.divider, 65536)
        return _packet(
            53,
            self.n,
            self.n // 4,
            self.cycles,
            lo,
            hi,
            reload,
            prescale,
            factor or 0,
            0,
            0,
            65536 - self.adc_ticks,
            0,
        )


@lru_cache(maxsize=512, typed=True)
def tone(hz, cycles, code, line_hz=50):
    if type(hz) not in (float, int) or not 0.0001 <= hz or not integrated(hz):
        raise ValueError("请核对定频相位积分频率")
    if type(cycles) is not int or not 1 <= cycles <= 100:
        raise ValueError("低频周期数应为 1 至 100 的整数")
    if type(line_hz) is not int or line_hz not in (50, 60):
        raise ValueError("请核对定频阻抗的工频设置")
    imp_range.manual_sensitivity(code)
    requested = single(hz)
    band = sum(requested <= edge for edge in (10.01, 1.001, 0.1001, 0.01001))
    actual, periods = requested, int(requested + 0.5)
    if code > 7:
        actual, periods = lockin.synchronized(requested, line_hz)
    # 762407..762487 multiplies the rounded count by the user's
    # low-frequency cycle field, then halves it and truncates.
    if band:
        periods = max(1, periods * cycles // 2)
    elif cycles != 1:
        raise ValueError("此频率不使用低频周期设置，请选 1，未代改周期数")
    result = Tone(actual, lockin.SHORT, nominal=requested, native_cycles=periods, decade=band)
    result.check_capacity()
    return result


def output_level(x, ratio, drive):
    yield _packet(5, dac.bias(x, ratio)[0], 1), 2
    yield drive.mux, 5


def setup(plan, base, ratio):
    drive = plan.ac
    offset = tuple(output_level(plan.mv / 1000, ratio, drive))
    rx = plan.receiver
    selector = imp_range.manual(replace(rx, frequency=rx.nominal), plan.range_code)
    return (
        *base[:17],
        (_packet(74, drive.band), 3),
        (lockin.WAVE_QUERY, 0),
        *base[9:11],
        *base[17:],
        *selector,
        *offset,
        (_packet(11, 32768), 2),
        (_packet(9, 1, 1), 5),
        (_packet(9, 1, 1), 5),
        *rx.filters,
        (_packet(38), 0),
    )


def prefix(plan, index, x, ratio):
    if index and plan.method == "IMPE":
        yield _packet(4, dac.bias(x, ratio)[0]), 2
    # 76122E and 762604 reselect the initial level before selecting
    # the current bias. Do not repeat this prefix on range retries.
    yield from output_level(plan.mv / 1000, ratio, plan.ac)


def integrate(plan, x, ratio, rx, code):
    if plan.automatic:
        yield from imp_range.manual(rx, code)
    yield from output_level(x, ratio, plan.ac)
    yield rx.request(), 0


@dataclass(frozen=True)
class Settings:
    hz: float
    cycles: int
    line_hz: int = 50

    def clock(self, code):
        return tone(self.hz, self.cycles, code, self.line_hz)

    def options(self, code):
        initial = self.clock(code)
        # Even in fixed gain mode the native receiver can re-clock
        # the next point after detecting a weak phase window.
        clocks = (self.clock(4), self.clock(8))
        seconds = [x.cycles / x.synthesized for x in clocks]
        return dict(
            integrationCycles=initial.cycles,
            synchronizedCycles=clocks[1].cycles,
            synchronizedHz=clocks[1].frequency,
            analysisHz=initial.frequency,
            lineHz=self.line_hz,
            longestIntegrationS=max(seconds),
            phaseCycleSetting=self.cycles,
        )

    @property
    def window_ms(self):
        clocks = (self.clock(4), self.clock(8))
        return tuple(int(x.cycles / x.synthesized * 1000) for x in clocks)


class Selection:
    """The receiver advances its clock index even with a fixed selector.

    One window can have several phase measurements before it is accepted.
    Only the following window is re-clocked after an index change.
    """

    def __init__(self, plan, spec):
        self.plan = plan
        self.spec = spec
        self.level = plan.range_code
        self.index = 0
        self.changes = []

    def begin(self, index):
        if index != self.index + 1:
            raise ValueError("定频相位窗次序异常")
        self.index = index
        self.falling = False
        self.attempts = 0
        self.spec = replace(self.spec, prior=self.level)

    def changed(self, raw):
        # Full current and voltage checks precede any decision to remeasure.
        self.spec.validate(raw, self.index)
        upper, lower = ((x - 128) * 10 / 128 for x in raw[-2:])
        rx = self.spec.receiver
        large = 2.2 if self.level == 1 else 8.0
        small = 0.2 if self.level == 1 else 0.6 if rx.decade else 0.5
        span = 2.0 if self.level == 1 else 5.0
        if max(upper, -lower) > large or not rx.decade and upper - lower > span:
            if not self.plan.automatic or self.level == 1:
                raise IOError("定频相位窗要求降低增益，已停止并保留原码")
            self.falling = True
            target = self.level - 1
        elif (
            max(upper, -lower) < small
            and not self.falling
            and self.attempts < 6
            and self.level < rx.maximum_code
        ):
            target = self.level + 1
        else:
            return False
        self.changes.append(
            dict(window=self.index, initial=self.level, selected=target, raw_hex=raw.hex())
        )
        self.level = target
        self.attempts += 1
        if self.plan.automatic:
            self.spec = replace(self.spec, code=target)
        return True

    def commands(self, x, ratio):
        yield from prefix(self.plan, self.index - 1, x, ratio)
        while True:
            level = self.level
            yield from integrate(self.plan, x, ratio, self.spec.receiver, self.spec.code)
            if self.level == level:
                return
