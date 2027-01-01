"""CHI 21.02 IMP: premeasurement, range feedback and independent raw reconstruction."""

import math
import struct
from hashlib import sha256

from ..decoders.adc import range_base, single
from ..ocpt_run import _packet
from . import dac
from .common import SENSITIVITY

FIRST = 3
FFT_MAX = 7
MAX_CODE = 12
PILOT_BYTES = 8


# The 21.02 manual selector uses a coarse gain and amplifier bits.
# Rows are indexed by the pre-synchronization frequency decade, columns by the exponent
# in A/V. At exactly 100, 10 or 1 Hz the analogue selector and the filter
# use different sides of the boundary. Keep automatic pilot limits separate.
_FAST = (1, 2, 34, 35, 51, 115, 116, 117, 118, 119, 120, 121)
_MANUAL = (
    (10_000, (1, 2, 3, 67, 99, 100, 116, 117, 118, 119, 120, 121)),
    (1000, (1, 2, 3, 4, 68, 69, 101, 117, 118, 119, 120, 121)),
    (100, (1, 2, 3, 4, 5, 6, 70, 102, 118, 119, 120, 121)),
    (10, (1, 2, 3, 4, 5, 6, 70, 102, 103, 104, 105, 121)),
    (1, (1, 2, 3, 4, 5, 6, 7, 71, 103, 104, 105, 121)),
    (0, (1, 2, 3, 4, 5, 6, 7, 8, 9, 73, 105, 121)),
)


def manual_sensitivity(code):
    if type(code) is not int or not 1 <= code <= 12:
        raise ValueError("IMP 固定档应为 1e-1 至 1e-12 A/V 的整十倍档位")
    return range_base(code)


def manual(tone, code):
    manual_sensitivity(code)
    hz = tone.frequency
    # At 60 Hz, 1 Hz becomes 0.99999994 Hz. The gain was already set
    # from the grid, but the low-pass filter follows the retuned clock.
    grid = tone.nominal if tone.integrated and tone.nominal is not None else hz
    row = next(words for low, words in _MANUAL if grid >= low)
    if grid > 99_999:
        row = _FAST
    word = row[code - 1]
    if tone.integrated:
        # 7C6900 compares binary32 frequencies to binary64 thresholds.
        # In particular the nominal 10 µHz endpoint can round either way.
        base = next((b for b in range(7, 14) if hz > 10.0 ** (8 - b)), 0)
    else:
        base = 3 if hz > 100_000 else 4 if tone.high else 5 if hz >= 1000 else 6 if hz >= 100 else 7
    band = max(0, min(6, base - (word & 15)))
    # The low-pass range can saturate before the frequency decade.
    corner = band + (word & 15)
    settle = 110 + (30 * 10 ** (corner - 10) if tone.integrated and corner >= 10 else 5)
    return (_packet(120, word), 5), (_packet(117, band), settle)


def sensitivity(code):
    if type(code) is not int or not 1 <= code <= MAX_CODE:
        raise ValueError("阻抗自动灵敏度未核对")
    return SENSITIVITY if code == 4 else single(10.0**-code)


def ceiling(tone):
    # 7920E3..7920F4. Use the receiver, not a rounded boundary frequency.
    if tone.integrated:
        return min(MAX_CODE, FFT_MAX + tone.decade)
    if tone.fast:
        return 4
    return 5 if tone.high else 7 if tone.interleaved else 6


def select(tone, code):
    sensitivity(code)
    if code > ceiling(tone):
        raise ValueError("超出该频段自动量程上限")
    return manual(tone, code)


def fixed_word(hz, code):
    # 7C6A10 chooses the amplifier, 7C7D50 chooses the filter independently.
    manual_sensitivity(code)
    row = _FAST if hz > 99999 else _MANUAL[0 if hz > 9999 else 1 if hz > 999 else 2][1]
    return row[code - 1]


def fixed_band(hz, code):
    word = fixed_word(hz, code)
    base = 3 if hz > 100000 else 4 if hz > 10000 else 5 if hz > 1000 else 6
    return (_packet(120, word), 5), (_packet(117, max(0, base - (word & 15))), 115)


def upper_band(code):
    # The fixed-frequency receiver and the 1 kHz decade share slot 120.
    # A pilot may only reach here through its own feedback limits.
    return fixed_band(2000, code)


def probe_steps(plan, code, ratio):
    tone = plan.tones[0]
    yield from select(tone, code)
    yield _packet(5, dac.bias(plan.mv / 1000, ratio)[0], 1), 2
    yield tone.excitation(plan.amplitude_mv).mux, tone.drive_wait_ms if tone.integrated else 5
    if tone.integrated:
        yield tone.request(), 0
    else:
        yield tone.request(plan.amplitude_mv, pilot=True), 0


def _pilot(spec, code, raw, attempt, limit, *, sample, falling):
    """Return the next pilot code and the native no-rebound flag."""
    if len(raw) != PILOT_BYTES or not 1 <= attempt <= 7:
        raise ValueError("自动量程试读长度或次数不符")
    scale = sensitivity(code)
    high, low, total = struct.unpack("<HHI", raw)
    first = spec.tone(1)
    n = first.n
    span_v, zero, gain, _, _ = spec.calibration(1)
    if high < low or total > 65535 * n:
        raise ValueError("阻抗自动量程试读原码异常")
    upper, lower, mean = (
        single(single((x - 32768) * span_v / 32768 - zero) / gain) for x in (high, low, single(total) / n)
    )
    span = upper - lower
    if max(abs(upper), abs(lower), abs(mean), span) * scale >= limit:
        raise IOError("阻抗自动量程试读电流或峰峰值越限")
    peak = max(upper, -lower)
    if peak >= span_v * 0.98:
        raise IOError("自动量程试读 ADC 饱和")
    over = peak > (single(2.49) if first.high else single(2.4) if code == 1 else 4.75)
    if over or span > single(1.6):
        if not sample or code <= 1 or attempt == 7:
            raise IOError("阻抗试读需要超出当前范围的量程，已停止")
        # 798CD1 and 798D3E are different branches. A span-driven
        # downshift prevents increasing the gain again on this sweep.
        return code - 1, falling or not first.interleaved or not over
    if not falling and span <= single(0.1) and code < ceiling(first) and attempt < 7:
        return code + 1, falling
    return None, falling


def advance(spec, code, raw, attempt, limit):
    """Legacy fixture probe, without sample-only range transitions."""
    return _pilot(spec, code, raw, attempt, limit, sample=False, falling=False)[0]


def _lookup(magnitude, mv, cap, offset=2.2):
    if not math.isfinite(magnitude) or magnitude <= 0:
        raise ValueError("阻抗模值不能用于选档")
    # 7992F9..799355, including the binary32 RMS value vs. a binary64
    # threshold. Exactly 150 mV already selects the lower gain.
    value = single(math.log(magnitude)) / single(2.30259) + single(offset)
    code = min(cap, int(value) - int(single(mv / 1000) > 0.15))
    sensitivity(code)
    return code


def next_code(point):
    code = _lookup(point.auxiliary[14], 5, FFT_MAX)
    if code < FIRST:
        raise ValueError("诊断扫频超出已核对灵敏度")
    return code


class Feedback:
    """One pilot chain, one scout, then zero or more ranges per accepted point."""

    def __init__(self, spec, limit, *, legacy=False):
        self.spec = spec
        self.limit = limit
        self.sample = spec.limits is not None and not legacy
        self.code = FIRST
        self.falling = False
        self.tone = spec.tone(1)
        self.clock_code = FIRST
        self.cap = ceiling(self.tone)

    def active(self):
        return self.spec.at_gain(self.code, self.clock_code)

    def _phase_probe(self, raw, attempt):
        # Slot 53 returns a whole window. Reuse the last pilot as the scout.
        # Check the complete extrema buckets against the physical limit
        # before using the native quantized edges for range selection.
        if not self.sample or not 1 <= attempt <= 7:
            raise ValueError("相位试读次数不符")
        self.active().validate(raw, 1)
        upper, lower = ((k - 128) * 10 / 128 for k in raw[-2:])
        peak = max(upper, -lower)
        span = upper - lower
        slow = self.tone.decade >= 3
        bound = single(2.4) if self.code == 1 else 4.75
        over = peak > bound
        if over or (not slow and span > single(1.6)):
            if self.code <= 1 or attempt == 7:
                raise IOError("相位试读超过可用量程，已停止")
            self.code -= 1
            self.falling = self.falling or not over
            return True
        small = (0.25 if self.code == 1 else 0.5) if slow else single(0.1)
        if (
            self.falling
            or attempt == 7
            or self.code >= self.cap
            or span > small
            or (slow and peak > bound / 12)
        ):
            return False
        self.code += 1
        return True

    def probe(self, raw, attempt):
        if self.tone.integrated:
            return self._phase_probe(raw, attempt)
        change, self.falling = _pilot(
            self.spec, self.code, raw, attempt, self.limit, sample=self.sample, falling=self.falling
        )
        if change is None:
            return False
        self.code = change
        return True

    def lookup(self):
        if self.tone.integrated:
            offset = 2.4 if self.tone.decade == 1 else 2.7
        else:
            offset = 2.2 if self.tone.interleaved else 1.6
        return _lookup(self.magnitude, self.spec.amplitude_mv, self.cap, offset)

    def select(self, previous, index=1):
        self.magnitude = previous.auxiliary[14]
        self.clock_code = self.code if index > 1 else FIRST
        tone = self.active().tone(index)
        # The original reuses the previous magnitude across FFT receivers,
        # but resets any no-rebound cap from the preceding decade.
        if ceiling(self.tone) != ceiling(tone):
            self.falling = False
            self.cap = ceiling(tone)
        self.tone = tone
        if self.falling:
            self.cap = min(self.cap, self.code)
        self.code = self.lookup() if self.sample else next_code(previous)

    def commands(self, plan, i, x, ratio):
        retry = False
        while True:
            code = self.code
            yield from plan.steps(i, x, ratio, code=code, retry=retry, prior=self.clock_code)
            if self.code == code:
                return
            retry = True

    def repeat(self, point):
        # 799738..79979A. Only called after the full ADC window, peak
        # current, voltage and fundamental bins have all been validated.
        # A clipped phase window has already tripped the input guard.
        if self.tone.integrated:
            return False
        if not self.sample or point.auxiliary[15] <= (2 if self.tone.high or self.code == 1 else 8):
            return False
        if self.code <= 1:
            raise IOError("当前频点需要超出 0.1 A/V 的档位，已停止")
        self.magnitude = single(self.magnitude / 10)
        self.cap = min(self.cap, self.code - 1)
        self.code = self.lookup()
        return True


def digest(evidence):
    digest = sha256(bytes.fromhex("".join(evidence["pilots"]) + evidence["scout"]))
    if "revision" in evidence:
        digest.update(struct.pack("<I", evidence["revision"]))
    for r in evidence.get("repeats", ()):
        digest.update(struct.pack("<II", r["index"], r["code"]))
        digest.update(bytes.fromhex(r["raw_hex"]))
    return digest.hexdigest()


def restore(spec, saved, frames, limit, *, stopped=False, pending_phase=None):
    """Rebuild pilots, the scout, every repeated range and the accepted spectra."""
    expected = {"pilots", "scout", "sha256"}
    adaptive = hasattr(spec, "prior_code")
    if adaptive and (not isinstance(saved, dict) or saved.get("revision") != 3):
        raise ValueError("缺少自动相位积分的量程和时钟记录")
    if isinstance(saved, dict) and "revision" in saved:
        if (
            type(saved["revision"]) is not int
            or saved["revision"] != (3 if adaptive else 2)
            or spec.limits is None
        ):
            raise ValueError("阻抗自动量程版本不符")
        expected.add("revision")
    elif spec.amplitude_mv not in (2, 5):
        raise ValueError("旧版自动量程预读不支持该激励")
    if not isinstance(saved, dict) or saved.keys() not in (expected, expected | {"repeats"}):
        raise ValueError("自动量程缺少原始预读记录")
    pilots = saved["pilots"]
    phase = spec.tone(1).integrated
    if not isinstance(pilots, list) or not 1 <= len(pilots) + int(phase) <= 7:
        raise ValueError("自动量程试读次数不符")
    selector = Feedback(spec, limit, legacy="revision" not in saved)
    readings = pilots + [saved["scout"]] if phase else pilots
    for attempt, item in enumerate(readings, 1):
        if type(item) is not str or len(item) != 2 * (spec.frame_size(1) if phase else PILOT_BYTES):
            raise ValueError("自动量程试读原码长度不符")
        if selector.probe(bytes.fromhex(item), attempt) != (attempt < len(readings)):
            raise ValueError("阻抗自动量程试读终点不符")
    scout = saved["scout"]
    if type(scout) is not str or len(scout) != 2 * spec.frame_size(1):
        raise ValueError("自动量程预读窗长度不符")
    repeats = saved.get("repeats", [])
    # A range can fall at most once per gain step in each receiver.
    bands = {ceiling(spec.tone(i)) for i in range(1, spec.length + 1)}
    if (
        type(repeats) is not list
        or "repeats" in saved
        and (not repeats or not selector.sample)
        or len(repeats) > sum(cap - 1 for cap in bands)
    ):
        raise ValueError("自动量程重读次数不符")
    for r in repeats:
        if (
            not isinstance(r, dict)
            or r.keys() != {"index", "code", "raw_hex"}
            or type(r["index"]) is not int
            or not 1 <= r["index"] <= spec.length
            or type(r["code"]) is not int
            or not 2 <= r["code"] <= MAX_CODE
            or type(r["raw_hex"]) is not str
            or len(r["raw_hex"]) != 2 * spec.frame_size(r["index"])
        ):
            raise ValueError("自动量程重读记录无效")
    if digest(saved) != saved["sha256"]:
        raise ValueError("自动量程预读原码摘要不符")
    point, _ = selector.active().sample(bytes.fromhex(scout), 1)
    pending = iter(repeats)
    retry = next(pending, None)

    def replay_repeats(i):
        nonlocal retry
        selector.select(point, i)
        while retry and retry["index"] == i:
            if retry["code"] != selector.code:
                raise ValueError("自动量程重读档位不符")
            discarded, _ = selector.active().sample(bytes.fromhex(retry["raw_hex"]), i)
            if not selector.repeat(discarded):
                raise ValueError("未到重读门限却丢弃阻抗窗")
            retry = next(pending, None)

    count = 0
    ended = False
    for count, raw in enumerate(frames, 1):
        if ended:
            raise ValueError("相位扫频在实际截止点后仍有额外测量窗")
        replay_repeats(count)
        point, _ = selector.active().sample(raw, count)
        ended = selector.tone.integrated and selector.tone.frequency < single(spec.low)
        if selector.repeat(point):
            raise ValueError("高增益待重读的窗不能进入阻抗曲线")
        yield point
    if adaptive and not stopped and not ended and count != spec.length:
        raise ValueError("阻抗扫描尚未达到实际频率下限")
    if pending_phase is not None:
        if not stopped or not adaptive or ended or count >= spec.length or retry:
            raise ValueError("不能在扫频结束或待重读时追加中止频点")
        selector.select(point, count + 1)
        if not selector.tone.integrated or pending_phase != selector.code:
            raise ValueError("中止频点的接收方式或自动档位不符")
    if retry and stopped and not ended and count < spec.length:
        replay_repeats(count + 1)
    if retry:
        raise ValueError("自动量程重读顺序错误")
