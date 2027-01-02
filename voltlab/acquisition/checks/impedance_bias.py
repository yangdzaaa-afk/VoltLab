"""21.02 current bias. The background ADC read and its DAC are not impedance points."""

from dataclasses import replace
from hashlib import sha256
from struct import pack

from ..decoders.adc import offset_voltage, range_value, single, word
from ..requests import packet
from .current_bias import Compensation, coarse_word

MODES = ("off", "below001", "below1", "below100", "on")


def measure_request(line_hz):
    if line_hz not in (50, 60):
        raise ValueError("直流电流偏置工频仅支持 50 或 60 Hz")
    return packet(7, 0, 8333 if line_hz == 60 else 9999)


def enabled(mode, rx, *, sweep):
    """The native switch is per receiver. The same nominal endpoint may
    belong to either of two bands, e.g. the 100 Hz FFT/integrator boundary.
    """
    if mode not in MODES:
        raise ValueError("阻抗直流电流偏置请选择原厂频段或关闭")
    band = getattr(rx, "decade", None)
    threshold = 4
    if band is not None:
        # Fixed-frequency integrations number the 10..100 Hz band from 0.
        band += int(not sweep)
        threshold = 3 if band <= 2 else 2 if band <= 4 else 1
    return MODES.index(mode) >= threshold


def options(fields, receivers, *, sweep):
    mode = fields["bias"]
    if mode == "off":
        return {}
    first = next((i for i, r in enumerate(receivers, 1) if enabled(mode, r, sweep=sweep)), None)
    line = fields.get("lineHz", "50")
    if line not in ("50", "60"):
        raise ValueError("请核对直流电流偏置工频")
    return dict(
        currentBiasMode=mode,
        currentBias=first is not None,
        firstBiasPoint=first,
        biasLineHz=int(line),
        biasRequest=measure_request(int(line)).hex() if first else None,
    )


def adjustment(raw, request, ratio, calibration, previous, relay, limit):
    """7C6410. Accumulate the offset at binary32 precision between windows."""
    divisor = int.from_bytes(request[-2:], "little")
    span, zero, gain = calibration
    if (
        len(raw) != 4
        or not 0 < int.from_bytes(raw, "little") < 65535 * divisor
        or span not in (2.5, 10.0)
        or not 0 <= relay < 128
    ):
        raise ValueError("阻抗偏置监测的累加原码或量程无效")
    code = (relay & 15) + (relay >> 4).bit_count()
    if not 1 <= code <= 12:
        raise ValueError("阻抗偏置继电器与电流档位不符")
    sensitivity = range_value(code)
    value = single(offset_voltage(word(raw), divisor, span, single(zero)) / single(gain))
    held = replace(previous, relay=relay)
    if abs(value) >= span * 0.98 or (abs(value) + held.bound(ratio)) * sensitivity >= limit:
        raise IOError("阻抗偏置读数达到输入或样品电流限值")
    # The native routine divides by the two post-gain stages at 20h and
    # 40h. Bit 10h affects the range but does not divide this correction.
    for _ in range((relay & 0x60).bit_count()):
        value = single(value / 10)
    level = single(held.level - value)
    if not -9.9 < level < 9.9:
        raise IOError("直流电流偏置超出可补偿范围，已停止")
    result = Compensation(relay, level, coarse_word(level, ratio))
    if result.bound(ratio) * sensitivity >= limit:
        raise IOError("阻抗直流电流偏置达到样品电流限值，未下发")
    return result


def position(phase_or_sweep, previous, slot):
    # After the final mux selection, before a phase integration or sweep
    # request. For fixed FFT it precedes pilot filters, never the data block.
    return previous == 123 and slot in ((53, 99, 100) if phase_or_sweep else (38, 6, 116))


class Monitor:
    """State shared by USB and VLT command verification. No transport on construction."""

    def __init__(self, plan, program, ratio, rows, limit):
        self.phase_or_sweep = plan.method == "IMP" or bool(plan.phase)
        self.first = program["firstBiasPoint"]
        self.request = measure_request(program["biasLineHz"])
        self.ratio = ratio
        self.rows = rows
        self.limit = limit
        self.offset = Compensation(0)
        self.digest = sha256()
        self.count = 0
        self.peak = 0.0
        self.extra_wait = 0
        self.relay = None
        self.adc = None

    def observe(self, command):
        if command[0] == 120:
            self.relay = int.from_bytes(command[4:6], "little")
        elif command[0] == 9:
            choice = int.from_bytes(command[4:6], "little")
            if choice not in (0, 1):
                raise ValueError("阻抗偏置输入量程未知")
            self.adc = self.rows[1 - choice]

    def update(self, raw):
        if self.adc is None or self.relay is None:
            raise ValueError("阻抗偏置缺少量程设置")
        cal = self.adc
        self.offset = adjustment(
            raw,
            self.request,
            self.ratio,
            (cal["span"], cal["zero"], cal["gain"]),
            self.offset,
            self.relay,
            self.limit,
        )
        self.count += 1
        self.peak = max(self.peak, self.allowance)
        self.digest.update(pack("<BB4sH", self.relay, int(cal["span"] == 2.5), raw, self.offset.word))
        return packet(11, self.offset.word)

    @property
    def allowance(self):
        s = self.offset
        return s.bound(self.ratio) * range_value((s.relay & 15) + (s.relay >> 4).bit_count())

    def guarded(self, spec):
        if not self.count:
            return spec
        if self.offset.relay != self.relay or not spec.sensitivity == range_value(
            (self.relay & 15) + (self.relay >> 4).bit_count()
        ):
            raise ValueError("阻抗补偿时的量程与实收窗口不一致")
        return replace(spec, limits=replace(spec.limits, current=self.limit - self.allowance))

    def summary(self):
        return dict(count=self.count, peak_bound_A=self.peak, sha256=self.digest.hexdigest())

    def before(self, link, slot, index, cancel, settle):
        if index < self.first or not position(self.phase_or_sweep, link.steps[-1]["slot"], slot):
            return True
        raw = link.request(self.request, size=4, timeout=0.55)
        link.steps[-1]["bias_read"] = True
        command = self.update(raw)
        link.trace["series"]["current_bias"] = self.summary()
        if cancel():
            link.steps[-1]["bias_cancelled"] = True
            return False
        link.request(command, wait_ms=12)
        link.steps[-1]["bias_write"] = True
        if self.extra_wait:
            settle(self.extra_wait, cancel)
            self.extra_wait = 0
        return not cancel()


def original_steps(plan, program, trace, limit, *, exit_at=None):
    """Check each calibration-dependent DAC, then yield only the ordinary
    measurement commands. A paged command log remains a one-pass stream.
    """
    series = trace["series"]
    active = program.get("currentBias", False)
    start = program.get("firstBiasPoint")
    if active:
        state = Monitor(plan, program, trace["ratio"], trace["calibration"]["rows"], limit)
        if plan.method == "IMP" and plan.automatic and start > 1:
            # Only the first tone has scouts. A non-phase scout follows its
            # pilot directly and therefore has no second mux selection.
            info = series["autorange"]
            skipped = len(info["pilots"]) + int(plan.tones[0].integrated)
            skipped += sum(t["index"] < start for t in info.get("repeats", ()))
            start += skipped
    last = 0
    pending = None
    seen = 0
    for index, step in enumerate(trace["steps"][4:], 4):
        slot = step["slot"]
        if step.get("bias_read") is True:
            if (
                not active
                or pending is not None
                or (exit_at is not None and index >= exit_at)
                or last != 123
                or slot != 7
                or step.get("request_hex") != state.request.hex()
                or step.get("bytes") != 4
            ):
                raise ValueError("阻抗电流偏置监测位置或工频错误")
            raw = bytes.fromhex(step.get("reply_hex", ""))
            pending = state.update(raw)
            if step.get("bias_cancelled") is True:
                pending = b""
            continue
        if step.get("bias_write") is True:
            if (
                type(pending) is not bytes
                or not pending
                or slot != 11
                or step.get("request_hex") != pending.hex()
            ):
                raise ValueError("阻抗电流偏置输出字与原码不符")
            pending = True
            continue
        if active:
            if position(state.phase_or_sweep, last, slot):
                seen += 1
                if (seen >= start) != (pending is True) or isinstance(pending, bytes):
                    raise ValueError("阻抗窗口的直流电流偏置步骤缺失或多余")
            elif pending is not None and not (index == exit_at and (pending is True or pending == b"")):
                raise ValueError("阻抗电流偏置与测量窗次序不符")
            pending = None
            state.observe(bytes.fromhex(step["request_hex"]))
        last = slot
        yield step
    if pending is not None or series.get("current_bias") != (
        state.summary() if active and state.count else None
    ):
        raise ValueError("阻抗电流偏置监测原码或次数不符")
