"""CHI 21.02 interleaved IMP: probe, independent scout spectrum and per-tone feedback."""

import math
import struct
from dataclasses import replace
from hashlib import sha256

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import dac
from .common import SENSITIVITY

FIRST = 3
MAX_CODE = 7
BANDS = {(100, 1000, 5), (100, 1000, 10)}
PILOT_BYTES = 8


def sensitivity(code):
    if type(code) is not int or not FIRST <= code <= MAX_CODE:
        raise ValueError("交织阻抗灵敏度未核对")
    return SENSITIVITY if code == 4 else single(10.0**-code)


def select(tone, code):
    """Logical sensitivity is distinct from slot 120 and the bandwidth in 117."""
    sensitivity(code)
    if not tone.interleaved:
        raise ValueError("阻抗自动档尚未核对此采样方式")
    if tone.frequency >= 1000:
        return upper_band(code)
    word = code if code < 7 else 70
    band = 6 - min(code, 6) + int(tone.frequency < 100)
    return (_packet(120, word), 5), (_packet(117, band), 115)


def upper_band(code):
    sensitivity(code)
    word, band = ((3, 2), (4, 1), (68, 1), (69, 0), (101, 0))[code - FIRST]
    return (_packet(120, word), 5), (_packet(117, band), 115)


def probe_steps(plan, code, ratio):
    tone = plan.tones[0]
    yield from select(tone, code)
    yield _packet(5, dac.bias(plan.mv / 1000, ratio)[0], 1), 2
    yield _packet(123, 0, 1, 1), 5
    yield tone.request(plan.amplitude_mv, pilot=True), 0


def advance(spec, code, raw, attempt, limit):
    """One native pilot. Never retry an invalid reply or an electrical over-limit."""
    if len(raw) != PILOT_BYTES or not 1 <= attempt <= 7:
        raise ValueError("自动量程试读长度或次数不符")
    scale = sensitivity(code)
    high, low, total = struct.unpack("<HHI", raw)
    n = spec.tone(1).n
    if high < low or total > 65535 * n:
        raise ValueError("阻抗自动量程试读原码异常")
    upper, lower, mean = (
        single(single((x - 32768) * 10 / 32768 - spec.adc_zero) / spec.adc_gain)
        for x in (high, low, single(total) / n)
    )
    span = upper - lower
    if max(abs(upper), abs(lower), abs(mean), span) * scale >= limit:
        raise IOError("阻抗自动量程试读电流或峰峰值越限")
    if max(upper, -lower) > 4.75 or span > single(1.6):
        raise IOError("阻抗试读需要回退量程，尚未核对该切换，已停止")
    if span <= single(0.1) and code < MAX_CODE:
        return code + 1
    return None


def next_code(point):
    """7992F9: binary32 natural log, vendor constants, truncate toward zero."""
    magnitude = point.auxiliary[14]
    if not math.isfinite(magnitude) or magnitude <= 0:
        raise ValueError("阻抗模值不能用于选档")
    value = single(math.log(magnitude)) / single(2.30259) + single(2.2)
    code = min(MAX_CODE, int(value))
    sensitivity(code)
    return code


def digest(evidence):
    return sha256(bytes.fromhex("".join(evidence["pilots"]) + evidence["scout"])).hexdigest()


def restore(spec, saved, frames, limit):
    """Rebuild the entire selector from raw pilots, scout and preceding spectra."""
    if not isinstance(saved, dict) or saved.keys() != {"pilots", "scout", "sha256"}:
        raise ValueError("自动量程缺少原始预读记录")
    pilots = saved["pilots"]
    if not isinstance(pilots, list) or not 1 <= len(pilots) <= 7:
        raise ValueError("阻抗自动量程试读次数不符")
    code = FIRST
    for attempt, item in enumerate(pilots, 1):
        if type(item) is not str or len(item) != 2 * PILOT_BYTES:
            raise ValueError("自动量程试读原码长度不符")
        change = advance(spec, code, bytes.fromhex(item), attempt, limit)
        if (change is None) != (attempt == len(pilots)):
            raise ValueError("阻抗自动量程试读终点不符")
        if change is not None:
            code = change
    scout = saved["scout"]
    if type(scout) is not str or len(scout) != 2 * spec.frame_size(1):
        raise ValueError("自动量程预读窗长度不符")
    if digest(saved) != saved["sha256"]:
        raise ValueError("自动量程预读原码摘要不符")
    point, _ = replace(spec, code=code).sample(bytes.fromhex(scout), 1)
    for i, raw in enumerate(frames, 1):
        point, _ = replace(spec, code=next_code(point)).sample(raw, i)
        yield point
