"""ACV/SHACV profile 0. A range change repeats the same staircase position."""

from dataclasses import dataclass, replace
from hashlib import sha256
from struct import pack

from voltlab.acquisition.checks.current_bias import Compensation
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


@dataclass(frozen=True)
class Feedback:
    code: int
    state: Compensation
    bias: bytes
    range_reply: bytes

    @property
    def repeat(self):
        return len(self.bias) == 4 or len(self.range_reply) == 2

    @property
    def blocks(self):
        """The slot-24 replies in order, before the paced point ACK."""
        if self.bias:
            yield self.bias[:3], 5 if len(self.bias) > 1 else 0
            if len(self.bias) == 4:
                yield self.bias[3:], 5
        if self.range_reply:
            yield self.range_reply, 0

    @property
    def control(self):
        return self.bias + self.range_reply


class Ranger:
    """Same decisions at acquisition and at VLT verification, including trial reads."""

    def __init__(self, native, spec, limit):
        if (
            spec.method.lower() not in SINE
            or spec.mode != int(native.parameters.automatic)
            or not native.feedback
        ):
            raise ValueError("交流量程与偏置需要对应的采样请求")
        self.frequency = native.range_frequency
        self.limit = limit
        self.automatic = native.parameters.automatic
        self.compensated = native.compensated
        self.ratio = native.ratio
        self.code = 3 if self.automatic else native.parameters.code
        self.spec = at_range(spec, self.code) if self.automatic else spec
        self.state = Compensation(_relay(self.code, self.frequency)[0])
        self.retries = 0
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
            residual = abs(single(v * s.sensitivity))
            allowance = self.state.bound(self.ratio) * s.sensitivity if self.compensated else 0
            if not residual + allowance < self.limit:
                raise ComponentTrip(i, "按当前档折算达到电流限值，停止换档")

    def decide(self, raw, index):
        """0x72d58c compares the two uncorrected peak words, not the plotted amplitude."""
        if len(raw) != self.spec.size:
            raise ValueError("交流分量未收齐")
        self.protect(raw)
        high, low = self.spec.sample(raw, index, 0).auxiliary
        if high < low:
            raise ValueError("交流上下限原码次序异常")
        state, bias = self.state, b""
        if self.compensated:
            state, bias = state.adjust(high, low, self.ratio)
        retry = len(bias) == 4
        if retry and self.retries >= 3:
            # Two possible gain redistributions, then a final offset-only
            # correction. Do not loop on a saturated input without bound.
            raise ValueError("交流直流电流偏置重测后仍饱和，已停止")
        code = self._range(high, low) if self.automatic and not retry else self.code
        reply = b""
        if code != self.code:
            state = replace(state, relay=_relay(code, self.frequency)[0])
            reply = bytes([1, state.relay])
        elif not retry:
            checked_point(self.spec, raw, index, self.limit)
            if self.automatic:
                reply = b"\0"
        if self.compensated and not state.bound(self.ratio) * range_value(code) < self.limit:
            raise ValueError("交流直流电流偏置达到电流限值，未发送调整指令")
        return Feedback(code, state, bias, reply)

    def _range(self, high, low):
        factor = (40, 2)[self.code] if self.code < 2 else 1
        peak = max(high, -low)
        if peak >= single(self.spec.overflow_at / factor):
            if not self.code:
                raise ValueError("交流自动档已达最大电流量程")
            return self.code - 1
        if peak < single(single(0.6) / factor) and not self.descended and self.code < 9:
            return self.code + 1
        return self.code

    def trial(self, raw, index, elapsed, feedback):
        return dict(
            index=index + 1,
            code=self.code,
            raw_hex=raw.hex(),
            elapsed_s=elapsed,
            control_hex=feedback.control.hex(),
        )

    def advance(self, feedback, trial=None):
        complete = not trial or trial["control_hex"] == feedback.control.hex()
        code = feedback.code if complete else self.code
        if trial:
            self.digest.update(pack("<IBBd", trial["index"], self.code, code, trial["elapsed_s"]))
            self.digest.update(bytes.fromhex(trial["raw_hex"] + trial["control_hex"]))
        if not complete:
            return
        self.retries = self.retries + 1 if len(feedback.bias) == 4 else 0
        self.state = feedback.state
        if code != self.code:
            self.descended |= code < self.code
            self.code = code
            self.spec = at_range(self.spec, self.code)
