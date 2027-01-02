"""Direct 660E current control on an independently reviewed sample connection."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from time import perf_counter

from . import ocpt_run, trailer
from .checks import chronopotentiometry, dac
from .decoders.potential_adc import PairedPotential


def parameters(plan, rows, ratio, envelope):
    """Resolve live calibration and preserve the factory and firmware words separately."""
    span = getattr(plan, "span", 10.0)
    matching = [r for r in rows if r["channel"] == 1 and r["span"] == span]
    if len(matching) != 1:
        raise ValueError("缺少本次电位量程的唯一标定")
    coeff = dict(matching[0], hold_gain=dac.scale(ratio))
    voltage = plan.channel(coeff)
    native = plan.request(coeff) if callable(plan.request) else plan.request
    packet = native
    hold = None
    if plan.method == "CP":
        packet = chronopotentiometry.firmware_request(plan, native)
        if plan.auxiliary:
            aux = [r for r in rows if r["channel"] == 2 and r["span"] == 10.0]
            if len(aux) != 1:
                raise ValueError("CP 同步辅助输入缺少独立的第二通道标定")
            voltage = PairedPotential(
                **asdict(voltage),
                wire_mode=plan.timing.mode,
                aux_zero=aux[0]["zero"],
                aux_gain=aux[0]["gain"],
            )
            if voltage.size != plan.frame_width:
                raise ValueError("CP 双路帧格式不一致")
        if plan.current_count:
            hold = plan.channel(coeff, True)
            for slot, count in ((4, plan.counts[3]), (6, plan.counts[2])):
                if not count:
                    continue
                code = int.from_bytes(packet[slot : slot + 2], "little")
                potential = (code - 32768) * (10 * coeff["hold_gain"] / 32767)
                if not envelope["minPotentialV"] <= potential <= envelope["maxPotentialV"]:
                    raise ValueError("保持电位数字设定超出核准保护范围")
    if plan.method in ("CP", "CPCR", "PSA"):
        lo, hi = (int.from_bytes(packet[i : i + 4], "little") for i in (68, 72))
        if not 0 <= hi < lo <= 65535 * voltage.divider:
            raise ValueError("标定后电位限值不能区分或超出 ADC 范围")
    return voltage, hold, native, packet


@dataclass(frozen=True, slots=True)
class Reading:
    order: int
    channel: int
    index: int
    raw: bytes
    value: float
    adc: float
    phase: int
    cycle: int
    setpoint: float
    range_code: int
    monitor_transition: bool = False
    auxiliary: float | None = None


class CurrentState:
    """Replay the actual status stream. A transition never manufactures a voltage."""

    def __init__(self, plan, voltage, hold, envelope):
        self.plan, self.voltage, self.hold = plan, voltage, hold
        self.envelope = envelope
        self.paired = isinstance(voltage, PairedPotential)
        self.counts = [0, 0]
        self.segment = 1
        self.in_phase = self.remaining = 0
        self.lengths = []
        self.transitions = []
        if plan.method == "CP":
            self.side = int(plan.first == "a")
        if plan.method == "ISTEP":
            self.schedule = plan.schedule()

    def _advance(self):
        self.segment += 1
        self.side ^= 1
        self.in_phase = 0

    def _hold_or_next(self):
        self.lengths.append(self.in_phase)
        self.remaining = self.plan.counts[self.side + 2]
        if not self.remaining:
            self._advance()

    def _cp(self, tag, value):
        p, side, seg = self.plan, self.side, self.segment
        if seg > p.segments:
            raise ValueError("CP 已收齐全部段，仍收到数据")
        transition = False
        if (
            not p.timed
            and not self.remaining
            and self.in_phase
            and tag == 3 - side
            and p.counts[side + 2]
        ):
            # A scheduled hold tag is explicit firmware evidence of a switch
            # between measured points. Do not claim that E reached a threshold.
            self.transitions.append(seg)
            transition = True
            self._hold_or_next()
        expected = 3 - side if self.remaining else side
        if tag != expected:
            raise ValueError(f"CP 第 {seg} 段换向或保持状态不符")
        if self.remaining:
            self.remaining -= 1
            if not self.remaining:
                self._advance()
            return seg, p.high if side else p.low, p.codes[side], transition
        self.in_phase += 1
        target = value >= p.high if side else value <= p.low
        if p.timed:
            if self.in_phase == p.counts[side]:
                self._hold_or_next()
        elif target:
            self._hold_or_next()
        elif self.in_phase >= p.counts[side]:
            raise ValueError(f"CP 第 {seg} 段达到保护时长，未收到换向证据")
        return seg, -(p.cathodic, p.anodic)[side], p.codes[side], transition

    def _validate(self, spec, point, channel, data):
        p = self.plan
        # Guard the exact integer as well as the rounded display value.
        width = max(2, spec.mode)
        end = spec.primary.size if isinstance(spec, PairedPotential) else spec.size
        word = int.from_bytes(data[end - width : end], "little")
        if word > 65535 * spec.divider:
            raise ValueError("恒流原码超出 ADC 累加范围")
        measured = point.values[0]
        middle = spec.divider * 32768
        exact = ((word - middle) * spec.full_scale / middle - spec.adc_zero) / spec.adc_gain
        if max(abs(exact), abs(point.volts[0])) >= spec.full_scale * 0.98:
            raise ValueError("恒流采样超出 ADC 有效量程")
        if channel:
            if max(abs(measured), abs(exact * point.sensitivity)) >= self.envelope["maxCurrentA"]:
                raise ValueError("CP 保持电流达到核准限值")
        else:
            for v in (measured, -exact / spec.amplification):
                if not self.envelope["minPotentialV"] <= v <= self.envelope["maxPotentialV"]:
                    raise ValueError("实测电位超出接线保护范围")
                if (p.method != "CP" or p.timed) and not p.low <= v <= p.high:
                    raise ValueError("实测电位超出方案限值，保留触发原码")
        if self.paired and len(point.volts) == 2:
            second = int.from_bytes(data[end:], "little")
            actual = ((second - middle) * spec.full_scale / middle - spec.aux_zero) / spec.aux_gain
            peak = max(abs(point.volts[1]), abs(actual))
            if peak >= spec.full_scale * 0.98:
                raise ValueError("CP 辅助读数超出 ADC 有效量程")
            if p.control_current and peak >= self.envelope["maxCurrentA"]:
                raise ValueError("CP 控制电流监视值达到核准限值")

    def inspect_prefix(self, data):
        """Check the electrode before waiting for the auxiliary input."""
        if not self.paired or not data:
            return
        if data[0] != self.side or self.segment > self.plan.segments:
            raise ValueError("CP 双路恒流段状态不符")
        primary = self.voltage.primary
        if len(data) >= primary.size:
            point = primary.sample(data[: primary.size], sum(self.counts) + 1, 0.0)
            self._validate(primary, point, 0, data)

    def accept(self, data):
        p = self.plan
        index = sum(self.counts) + 1
        if index > p.timing.count or len(data) != self.voltage.size:
            raise ValueError("恒流采样超过计划或原码不完整")
        channel = int(p.method == "CP" and data[0] in (2, 3))
        spec = self.hold if channel else self.voltage
        if spec is None:
            raise ValueError("当前方案未安排保持电流测量")
        point = spec.sample(data, index, 0)
        self._validate(spec, point, channel, data)
        measured = point.values[0]
        cycle, transition = 1, False
        if p.method == "CP":
            phase, target, code, transition = self._cp(data[0], measured)
        elif p.method == "ISTEP":
            cycle, step = next(self.schedule)
            phase, target, code = step.number, step.ma, step.code
        else:
            phase, target, code = 1, p.start_ma + (p.end_ma - p.start_ma) * (index / p.count), p.code
        self.counts[channel] += 1
        return Reading(
            index,
            channel,
            self.counts[channel],
            data,
            measured,
            point.volts[0],
            phase,
            cycle,
            target,
            code,
            transition,
            point.values[1] if self.paired else None,
        )

    def finish(self):
        p = self.plan
        if p.method == "CP":
            if (
                self.segment != p.segments + 1
                or self.remaining
                or len(self.lengths) != p.segments
                or self.counts[0] < 2
                or self.counts[1] != p.current_count
            ):
                raise ValueError("CP 终止字节前的换向、保持或有效电位点不足")
        elif self.counts != [p.timing.count, 0]:
            raise ValueError("电流程序未收齐电位读数")
        return dict(
            counts=self.counts.copy(),
            segments=self.lengths.copy(),
            holdTransitions=self.transitions.copy(),
        )


def _frame(port, decoder, series, deadline, cancel):
    spec = decoder.voltage
    tagged = spec.method in ("CP", "PSA")
    pending = bytearray()
    try:
        while len(pending) < spec.size:
            if cancel():
                return None
            size = 1 if tagged and not pending else spec.size - len(pending)
            previous = len(pending)
            pending.extend(port.read(size))
            if perf_counter() > deadline:
                raise TimeoutError("等待恒流电位或状态字节超时")
            if tagged and pending == b"\x63":
                pending.clear()
                return b"\x63"
            if (
                isinstance(spec, PairedPotential)
                and len(pending) < spec.size
                and (not previous or previous < spec.primary.size <= len(pending))
            ):
                try:
                    decoder.inspect_prefix(pending)
                except (ValueError, ArithmeticError) as exc:
                    series["rejected"] = dict(
                        raw_hex=pending.hex(), index=series["received"] + 1, error=str(exc), primary=True
                    )
                    raise
        frame = bytes(pending)
        pending.clear()
        return frame
    finally:
        if pending:
            series.update(partial_bytes=len(pending), partial_hex=pending.hex())


def collect(link, decoder, series, received, cancel):
    plan = decoder.plan
    tagged = plan.method == "CP"
    link.port.timeout = 0.05
    start = perf_counter()
    period = plan.timing.interval
    overall = start + (plan.timing.count + 1) * period * 1.01 + 2
    for index in range(plan.timing.count + int(tagged)):
        deadline = min(overall, perf_counter() + (2 if not index else 1) * period + 0.55)
        data = _frame(link.port, decoder, series, deadline, cancel)
        if data is None:
            return False
        if tagged and data == b"\x63":
            series["terminal_hex"] = "63"
            break
        elapsed = perf_counter() - start
        try:
            observation = decoder.accept(data)
        except (ValueError, ArithmeticError) as exc:
            series["rejected"] = dict(
                raw_hex=data.hex(), index=index + 1, elapsed_s=elapsed, error=str(exc)
            )
            raise
        received(observation, elapsed)
        series["received"] = index + 1
    if tagged and "terminal_hex" not in series:
        raise IOError("CP 缺少 0x63 结束字节")
    series["endpoint"] = decoder.finish()
    return True


def checked_stop(stop, method, completed):
    receipt = trailer.inspect(stop)
    abort = not completed or method == "CPCR"
    return (
        stop.get("format") == 1
        and stop["sent"] == (2 if abort else 0)
        and receipt.marker == (len(trailer.MARKER) if abort else 0)
        and not receipt.missing
        and 400 <= stop["quiet_ms"] <= 3500
        and (not abort or stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"]))
        and (not completed or not receipt.interrupted and not receipt.excess)
    )


def interrupted_word(receipt, decoder, series, *, stopped):
    """Account for one interrupted CP or PSA sample without publishing a partial point."""
    if series.get("partial_hex") != receipt.interrupted.hex() or series.get("partial_bytes", 0) != len(
        receipt.interrupted
    ):
        raise ValueError("停止回执与未交付的采样片段不一致")
    if not receipt.excess and not receipt.interrupted:
        return None
    if (
        stopped
        and not receipt.excess
        and isinstance(decoder.voltage, PairedPotential)
        and len(receipt.interrupted) < decoder.voltage.size
        and not ("rejected" in series or "failure" in series)
    ):
        decoder.inspect_prefix(receipt.interrupted)
        return None
    lost = receipt.interrupted + receipt.tail[: receipt.excess]
    if (
        decoder.plan.method not in ("CP", "PSA")
        or not stopped
        or "rejected" in series
        or "failure" in series
        or not receipt.interrupted
        or not receipt.excess
        or len(lost) != decoder.voltage.size
    ):
        raise IOError("恒流收尾存在未核对的字节")
    decoder.accept(lost)
    return lost.hex()


def execute(link, plan, program, envelope, rows, ratio, ready, received, cancel, baseline):
    trace = link.trace
    voltage, hold, native, packet = parameters(plan, rows, ratio, envelope)
    decoder = CurrentState(plan, voltage, hold, envelope)
    trace["applied_request_sha256"] = sha256(packet).hexdigest()
    trace["applied_setup_sha256"] = sha256(b"".join(pkt for pkt, _ in plan.setup)).hexdigest()
    if plan.method == "CP" and (
        plan.timing.mode != program["mode"]
        or plan.control_current != bool(program.get("controlCurrent"))
        or (plan.auxiliary and not plan.control_current) != bool(program.get("auxiliaryVoltage"))
    ):
        raise ValueError("CP 同步记录方式与核准的方案不符")
    if trace["applied_setup_sha256"] != program["setupSha256"]:
        raise ValueError("恒流配置与已核对计划不一致")
    series = trace["series"] = dict(
        spec=asdict(voltage),
        external=True,
        received=0,
        state="initializing",
        partial_hex="",
        factory_request_hex=native.hex(),
        request_hex=packet.hex(),
    )
    if hold is not None:
        series["hold_spec"] = asdict(hold)
    ready(voltage)
    launched = done = False
    if cancel():
        series["state"] = "cancelled"
        return
    trace["exit_sequence"] = "pending"
    try:
        series["state"] = "preparing"
        for command, delay in (*baseline, *plan.setup):
            if cancel():
                break
            if command[:2] == bytes((40, 0)):
                delay = max(delay, 200)
                series["range_settle_ms"] = delay
            link.request(command, wait_ms=delay)
        else:
            if not cancel():
                link.request(packet, stream=True)
                launched = True
                series["state"] = "receiving"
                done = collect(link, decoder, series, received, cancel)
    except Exception as exc:
        series["failure"] = dict(stage=series["state"], message=str(exc) or type(exc).__name__)
        raise
    finally:
        if link.aligned:
            if launched:
                ocpt_run._stop(link, abort=not done or plan.method == "CPCR")
                receipt = trailer.inspect(trace["stop"])
                if (not done or plan.method == "CPCR") and receipt.marker != len(trailer.MARKER):
                    raise IOError("恒流中止标记未确认")
            for pkt, delay in plan.finish:
                link.request(pkt, wait_ms=delay)
            if launched:
                if not checked_stop(trace["stop"], plan.method, done):
                    raise IOError("恒流程序停止或退出回执异常")
                lost = interrupted_word(receipt, decoder, series, stopped=not done and cancel())
                if lost is not None:
                    series["undelivered_hex"] = lost
            trace["exit_sequence"] = "sent"
    series["state"] = "complete" if done else "cancelled"
