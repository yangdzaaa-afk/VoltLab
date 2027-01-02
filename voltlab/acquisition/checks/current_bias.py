"""21.02 current compensation: the sampling input, independent of electrode potential."""

from dataclasses import dataclass, replace
from struct import pack

from ..decoders.adc import single
from . import dac

SINE_MODES = ("off", "below1", "below100", "on")


def sine_enabled(mode, hz):
    if mode not in SINE_MODES:
        raise ValueError("交流直流电流偏置请选择关闭、低于 1 Hz、低于 100 Hz 或开启")
    return mode == "on" or mode == "below1" and single(hz) < 1 or mode == "below100" and single(hz) < 100


def coarse_word(level, ratio):
    # 0x70d630: truncate the coarse DAC after adding the single-precision
    # tolerance. It is not the high half of the staircase's 16.16 bias.
    code = int(single(level) * 32767 / 10 / dac.scale(ratio) + 32768 + single(0.1))
    if not 0 <= code <= 65535:
        raise ValueError("直流电流偏置超出转换范围")
    return code


@dataclass(frozen=True)
class Compensation:
    relay: int
    level: float = 0.0
    word: int = 32768

    def bound(self, ratio):
        # Include the actual quantized offset in the current protection
        # envelope. Do not subtract it from a sample to pass a limit.
        applied = abs(self.word - 32768) * 10 * dac.scale(ratio) / 32767
        return max(applied, abs(self.level)) * 10 ** (self.relay >> 4).bit_count()

    def adjust(self, high, low, ratio):
        """0x72d234. A gain redistribution repeats the same potential."""
        if high < 1 and low > -1:
            return self, b"\0"
        retry = high >= 9.5 or low <= -9.5
        relay, level = self.relay, self.level
        if retry:
            for flag in (64, 32):
                if not relay & flag:
                    if not relay & 15:
                        raise ValueError("交流偏置重测已无可用前级档位")
                    relay = (relay - 1) | flag
                    level = single(level / 10)
                    break
        shift = single((high + low) / 2)
        for _ in range((relay >> 4).bit_count()):
            shift = single(shift / 10)
        level = max(-10.0, min(10.0, single(level - shift)))
        word = coarse_word(level, ratio)
        state = replace(self, relay=relay, level=level, word=word)
        return state, pack("<BH", 2 if retry else 1, word) + (bytes([relay]) if retry else b"")
