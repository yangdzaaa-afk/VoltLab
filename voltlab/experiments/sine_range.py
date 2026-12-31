"""ACV/SHACV profile 0. A range change repeats the same staircase position."""

from dataclasses import replace
from hashlib import sha256
from struct import pack

from voltlab.acquisition.checks.sine import _relay
from voltlab.acquisition.decoders.adc import range_value, single, word

from .sample_pulse import SINE, checked_point, divisor_for


def at_range(spec, code):
    if type(code) is not int or not 0 <= code <= 9:
        raise ValueError("交流测量的自动量程码无效")
    return replace(spec, sensitivity=range_value(code))


class ComponentTrip(ValueError):
    """A range-dependent guard reading, not a measured sample current."""

    def __init__(self, index, message):
        self.component = index + 1
        label = ("相位 1", "相位 2", "相位 3", "相位 4", "上限检测", "下限检测")[index]
        super().__init__(f"交流第 {self.component} 分量（{label}）{message}")


class Ranger:
    """Same decisions at acquisition and at VLT verification, including trial reads."""

    def __init__(self, native, spec, limit):
        if spec.method.lower() not in SINE or spec.mode != 1 or not native.parameters.automatic:
            raise ValueError("交流自动量程需要对应的采样请求")
        self.frequency = native.range_frequency
        self.limit = limit
        self.code = 3
        self.spec = at_range(spec, self.code)
        self.descended = False
        self.digest = sha256()

    def protect(self, raw, prior=0):
        """Check every complete component, even if the packet is only a prefix."""
        s = self.spec
        end = 0
        for i, width in enumerate(s.widths):
            end += width
            if not prior < end <= len(raw):
                continue
            part = raw[end - width : end]
            value = int.from_bytes(part, "little")
            divisor = divisor_for(s, i)
            if not 0 < value < 65535 * divisor:
                raise ComponentTrip(i, "触及 ADC 端点或累加无效，停止换档")
            count = single(value) if 1 <= i <= 3 else word(part)
            v = single(s.offset(count, single(divisor), single(s.adc_zero)) / single(s.adc_gain))
            if not abs(single(v * s.sensitivity)) < self.limit:
                raise ComponentTrip(i, "按当前档折算达到电流限值，停止换档")

    def decide(self, raw, index):
        """0x72d58c compares the two uncorrected peak words, not the plotted amplitude."""
        if len(raw) != self.spec.size:
            raise ValueError("交流自动量程采样未收齐")
        self.protect(raw)
        high, low = self.spec.sample(raw, index, 0).auxiliary
        if high < low:
            raise ValueError("交流上下限原码次序异常")
        factor = (40, 2)[self.code] if self.code < 2 else 1
        peak = max(high, -low)
        if peak >= single(self.spec.overflow_at / factor):
            if not self.code:
                raise ValueError("交流自动档已达最大电流量程")
            return self.code - 1
        # Once the gain has been reduced, the native host will not increase
        # it again during this sweep. At most six upward changes from code 3.
        if peak < single(single(0.6) / factor) and not self.descended and self.code < 9:
            return self.code + 1
        checked_point(self.spec, raw, index, self.limit)
        return self.code

    def trial(self, raw, index, elapsed, next_code):
        relay = _relay(next_code, self.frequency)[0]
        return dict(
            index=index + 1,
            code=self.code,
            raw_hex=raw.hex(),
            elapsed_s=elapsed,
            control_hex=bytes([1, relay]).hex(),
        )

    def switch(self, trial, next_code):
        self.digest.update(pack("<IBBd", trial["index"], self.code, next_code, trial["elapsed_s"]))
        self.digest.update(bytes.fromhex(trial["raw_hex"] + trial["control_hex"]))
        self.descended |= next_code < self.code
        self.code = next_code
        self.spec = at_range(self.spec, self.code)
