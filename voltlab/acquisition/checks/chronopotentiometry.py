"""Potential and hold-current records in CHI 660E CP. No device transport.

The storage arrays each have their own clock. Keep every incoming record in
wire order as well, including the partial average that is missing from the
native plot at the end of some long runs.
"""

from dataclasses import dataclass, replace

from ..decoders.adc import single
from ..decoders.potential_adc import CP_AUX_MODES, CP_CONTROL_MODES, Potential, cp_primary_mode
from ..ocpt import Timing
from ..ocpt_run import _packet
from . import current_ramp as cr
from . import galvanostatic as g


@dataclass(frozen=True)
class TaggedPoint:
    index: int
    elapsed: float
    tag: int
    time: float
    value: float
    raw: int
    extra: bytes = b""

    @property
    def channel(self):
        return "E" if self.tag < 2 else "I"


@dataclass(frozen=True)
class Stored:
    points: tuple[tuple[float, float], ...]
    factor: int
    pending: int


@dataclass(frozen=True)
class Record:
    points: tuple[TaggedPoint, ...]
    voltage: Stored
    current: Stored
    complete: bool


def stored(points, channel, capacity):
    """21.02 doubles the interval as soon as the last slot is filled."""
    if type(capacity) is not int or capacity < 2 or capacity % 2:
        raise ValueError("存储容量必须为正偶数")
    data = []
    k = 1
    pending = 0
    acc = 0.0
    for pt in points:
        if pt.channel != channel:
            continue
        acc = single(acc + pt.value)
        pending += 1
        if pending < k:
            continue
        data.append((pt.time, single(acc / k)))
        acc = 0.0
        pending = 0
        if len(data) == capacity:
            data = [
                (data[i][0], single((data[i - 1][1] + data[i][1]) / 2)) for i in range(1, len(data), 2)
            ]
            k *= 2
    return Stored(tuple(data), k, pending)


class TaggedReader:
    """Incremental CP/PSA records. Only the byte at a packet boundary can be an end marker."""

    def __init__(self, voltage, current=None):
        self.voltage = voltage
        self.current = current
        if current and (current.size != voltage.size or current.interval != voltage.interval):
            raise ValueError("两路状态读数需要一致的字宽和采样间隔")
        self.counts = [0, 0]
        self.pending = bytearray()
        self.offset = 0
        self.complete = False
        self.error = ""

    def _point(self, data):
        tag = data[0]
        idx = int(tag >= 2)
        spec = self.current if idx else self.voltage
        raw_value = int.from_bytes(data[-max(2, spec.mode) :], "little")
        if raw_value > 65535 * spec.divider:
            raise ValueError("读数超过累积上限")
        number = self.counts[idx] + 1
        value = spec.sample(data, number, 0.0).values[0]
        self.counts[idx] = number
        i = sum(self.counts)
        return TaggedPoint(
            i,
            single(i * spec.interval),
            tag,
            single(number * spec.interval),
            value,
            raw_value,
            data[1:2] if spec.mode == 1 else b"",
        )

    def feed(self, block):
        """Return the complete prefix even if the last packet in this block is bad."""
        if self.error or not block:
            return []
        data = bytes(self.pending) + bytes(block)
        self.pending.clear()
        size = self.voltage.size
        out = []
        for start in range(0, len(data), size):
            tag = data[start]
            if self.complete:
                self.error = "终止字节后还有数据"
                break
            if tag == 0x63:
                self.offset += 1
                if start + 1 != len(data):
                    self.error = "终止字节后还有数据"
                else:
                    self.complete = True
                break
            if tag > 3 or (tag >= 2 and self.current is None):
                self.error = "状态字节与当前计划不符"
                break
            part = data[start : start + size]
            if len(part) < size:
                self.pending.extend(part)
                break
            try:
                out.append(self._point(part))
            except ValueError as exc:
                self.error = str(exc)
                break
            self.offset += size
        return out

    def finish(self, *, require_end=True):
        if self.error:
            raise ValueError(self.error)
        if self.pending:
            raise ValueError("读数不完整")
        if require_end and not self.complete:
            raise ValueError("未收到状态位结束字节")


def split_tagged(raw, voltage, current=None, *, capacity=4000):
    if not isinstance(raw, bytes) or type(capacity) is not int or capacity < 4 or capacity % 4:
        raise ValueError("需要字节串与可分成四份的存储容量")
    reader = TaggedReader(voltage, current)
    out = reader.feed(raw)
    reader.finish(require_end=False)
    cap = capacity // 2 if current else capacity
    return Record(tuple(out), stored(out, "E", cap), stored(out, "I", cap), reader.complete)


def frame_size(mode):
    pair = mode in CP_AUX_MODES
    base = cp_primary_mode(mode)
    if base not in (1, 2, 3, 4):
        raise ValueError("未知 CP 帧格式")
    return 1 + int(base == 1) + max(2, base) * (2 if pair else 1)


def _paired_clock(dt):
    # CHI 21.02 0x75235A. Two inputs share one interval and one tag.
    if dt < single(single(0.00199999) / 6) * 2:
        high = 6 + int(round(dt * 1e6) >= 516)
        return 11, 1 << high, high
    if dt < 0.006:
        return 13, 255, 0
    divisor = single((dt / 2 - 4 * single(0.0001)) / single(0.000002))
    return 14, min(65535, int(divisor)), 0


def _schedule(times, segments, first, sample_us, *, auxiliary=False):
    if type(sample_us) is not int or not 10 <= sample_us <= 500000000:
        raise ValueError("记录间隔须为 10 µs 至 500 s 的整微秒数")
    if type(segments) is not int or not 1 <= segments <= 65535 or first not in ("c", "a"):
        raise ValueError("需指定初始极性，段数不能超过 16 位字段")
    if any(not g._finite(v) or not (0 if i >= 2 else 0.005) <= v <= 1e5 for i, v in enumerate(times)):
        raise ValueError("请核对恒流段时长和保持时长")
    dt = single(sample_us / 1e6)
    while True:
        counts = tuple(max(int(i < 2), int(single(v) / dt + single(0.001))) for i, v in enumerate(times))
        if max(counts) <= 65535:
            break
        dt *= 2
    if dt > 500:
        raise ValueError("自动调整后的记录间隔超过 500 s")
    n = [segments // 2] * 2
    n[int(first == "a")] += segments % 2
    volt = sum(x * y for x, y in zip(counts[:2], n, strict=True))
    amp = sum(x * y for x, y in zip(counts[2:], n, strict=True))
    if max(volt, amp) > 0x7FFFFFFF:
        raise ValueError("预计点数溢出有符号计数器")
    if auxiliary:
        mode, low, high = _paired_clock(dt)
    elif dt < single(single(0.00199999) / 6):
        us = round(dt * 1e6)
        mode = 1
        # 21.02 at 74FBE6 calls 725C30 after subtracting one 2 µs tick.
        high = (us - 2).bit_length() - 2
        low = 1 << high
    else:
        mode, low = g.sample_mode(dt)
        high = 0
    return Timing(dt, volt + amp, mode, *g.timer_words(dt), low, high), counts, volt, amp


def _drives(cathodic, anodic, shared):
    if any(not g._finite(x) or abs(x) > 400 for x in (cathodic, anodic)):
        raise ValueError("电流超出规划范围")
    a, b = single(cathodic / 1000), single(anodic / 1000)
    ra, va = g.range_setting(a)
    rb, vb = g.range_setting(b)
    initial = rb
    if shared:
        if abs(a) >= abs(b):
            vb = single(single(10.0 ** (ra - rb)) * vb)
            rb = ra
        else:
            va = single(single(10.0 ** (rb - ra)) * va)
            ra = rb
    return (ra, rb), (g.dac(va), g.dac(vb)), initial, max(abs(a), abs(b))


@dataclass(frozen=True)
class Chronopotentiometry:
    cathodic: float
    anodic: float
    times: tuple
    segments: int
    first: str
    sample_us: int
    timed: bool
    shared: bool
    positive: str
    low: float
    high: float
    timing: Timing
    counts: tuple
    voltage_count: int
    current_count: int
    span: float
    amp: int
    codes: tuple
    outputs: tuple
    initial: int
    setup: tuple
    finish: tuple
    method = "CP"

    @property
    def auxiliary(self):
        return self.timing.mode in CP_AUX_MODES

    @property
    def control_current(self):
        return self.timing.mode in CP_CONTROL_MODES

    @property
    def primary_mode(self):
        return cp_primary_mode(self.timing.mode)

    @property
    def frame_width(self):
        return frame_size(self.timing.mode)

    def channel(self, coeff, current=False):
        if coeff.get("channel") != 1 or coeff.get("span") != self.span:
            raise ValueError("标定与电位量程不符")
        if current and not self.current_count:
            raise ValueError("当前设置没有电位保持段")
        t = self.timing
        return Potential(
            "CP",
            self.primary_mode,
            min(5000000, t.count),
            self.span,
            coeff["zero"],
            coeff["gain"],
            t.interval,
            channel="I" if current else "E",
            divider=t.low if self.primary_mode > 2 else 1,
            amplification=self.amp,
            positive=self.positive if current else None,
            codes=self.codes[::-1] if current else (),
        )

    def request(self, coeff):
        spec = self.channel(coeff)
        t = self.timing
        w = [0] * 37
        w[:2] = [32768, 32768]
        if self.current_count:
            gain = coeff.get("hold_gain")
            if not g._finite(gain) or not 0 < gain <= 2:
                raise ValueError("请提供独立的保持电位标定")
            for i, limit in enumerate((self.high, self.low)):
                word = int(limit * 32767 / 10 / single(gain) + 32768 + single(0.1))
                if not 0 <= word <= 65535:
                    raise ValueError("保持电位命令溢出")
                w[i] = word
        w[5:8] = [*self.outputs, self.initial]
        w[9:12] = [t.reload, t.prescale, t.factor or 0]
        w[13:23] = [*self.counts[2:], 1, 0, *self.counts[:2], t.mode, int(self.timed), t.low, t.high]
        w[24:26] = [self.segments, int(self.first == "a")]
        w[29:31] = self.codes
        w[32:36] = cr.thresholds(spec, self.low, self.high)
        return _packet(28, *w)

    def decode(self, raw, coeff, *, capacity=4000):
        if self.auxiliary:
            raise ValueError("CP 同步辅助输入需按双路采样帧解码")
        return split_tagged(
            raw,
            self.channel(coeff),
            self.channel(coeff, True) if self.current_count else None,
            capacity=capacity,
        )


def cp(
    cathodic,
    anodic,
    cathodic_time,
    anodic_time,
    segments,
    sample_us,
    *,
    first="c",
    low=-1.0,
    high=1.0,
    low_hold=0.0,
    high_hold=0.0,
    timed=True,
    shared=True,
    positive="anodic",
    auxiliary=False,
    control_current=False,
):
    """Signed mA as in the planner. The native second field has the opposite sign."""
    if type(timed) is not bool or type(shared) is not bool or positive not in ("anodic", "cathodic"):
        raise ValueError("请核对切换优先级、量程与显示方向")
    times = (cathodic_time, anodic_time, low_hold, high_hold)
    if (
        type(auxiliary) is not bool
        or type(control_current) is not bool
        or (auxiliary and control_current)
    ):
        raise ValueError("CP 只允许选择一种同步辅助输入")
    auxiliary = auxiliary or control_current
    if auxiliary and (low_hold or high_hold):
        raise ValueError("CP 同步辅助信号与电位保持共用输入，请取消辅助输入或将高低电位保持时间均设为零")
    if auxiliary and (type(sample_us) is not int or sample_us < 500):
        raise ValueError("CP 同步辅助输入要求记录间隔至少 0.5 ms")
    t, counts, vcount, icount = _schedule(times, segments, first, sample_us, auxiliary=auxiliary)
    codes, outputs, initial, peak = _drives(cathodic, anodic, shared or t.mode in (1, 2, 11))
    if control_current:
        t = replace(t, mode=t.mode + 5)
    span, amp = cr.input_range(low, high)
    if icount or auxiliary:
        span, amp = 10.0, 1
    base = g.prepare_us(sample_us, peak)
    setup = (
        *base,
        (_packet(48), 0),
        *base[9:11],
        (_packet(8, 0, int(amp == 100), int(amp >= 10)), 5),
        (_packet(9, int(span == 10), 1), 5),
        base[0],
        (_packet(40, initial), 0),
    )
    finish = g.finish()
    if auxiliary:
        setup = (*base, *base[9:11], (_packet(8, 0, 0, 0), 5), base[0], (_packet(40, initial), 0))
        finish = (finish[0], (_packet(41), 3), (_packet(47), 0), *finish[2:])
    return Chronopotentiometry(
        cathodic,
        anodic,
        times,
        segments,
        first,
        sample_us,
        timed,
        shared,
        positive,
        single(low),
        single(high),
        t,
        counts,
        vcount,
        icount,
        span,
        amp,
        codes,
        outputs,
        initial,
        setup,
        finish,
    )


def firmware_request(plan, packet):
    """22.02 segment and hold field order. Keep the 21.02 request for comparison."""
    # Word 15 selects the segment count. Hold duration words follow the
    # high/low DAC order, whereas the plan stores low/high.
    if plan.current_count:
        packet = packet[:30] + packet[32:34] + packet[30:32] + packet[34:]
    return packet[:34] + plan.segments.to_bytes(2, "little") + packet[36:]


def phases(plan):
    """Segment sequence and physical signed current (setpoint, not measured)."""
    first = int(plan.first == "a")
    for phase in range(plan.segments):
        tag = first ^ (phase % 2)
        for _ in range(plan.counts[tag]):
            yield phase + 1, tag, -(plan.cathodic, plan.anodic)[tag]
        for _ in range(plan.counts[tag + 2]):
            # Firmware 22.02 uses tag 3 (word 29) for cathodic low
            # hold, tag 2 (word 30) for anodic high hold.
            yield phase + 1, 3 - tag, None
