"""Native PSA deposition monitor and variable-length stripping, on an external load."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from time import perf_counter, sleep

from . import ocpt_run, sample_current, trailer
from .checks import dac
from .checks.stripping import DepositionMonitor
from .decoders.adc import single

MONITOR = ocpt_run._packet(7, 0, 9999)


def parameters(plan, rows, ratio, limits):
    voltage, _, _, packet = sample_current.parameters(plan, rows, ratio, limits)
    gain = dac.scale(ratio)
    setup = list(plan.setup(dict(hold_gain=gain), int(plan.depositing)))
    current = None
    if plan.depositing:
        matching = [r for r in rows if r["channel"] == 1 and r["span"] == 10]
        if len(matching) != 1 or setup[15][0] != ocpt_run._packet(34, 0):
            raise ValueError("PSA 沉积监测标定或外接顺序异常")
        current = matching[0]
        # The native 21.02 external selector occurs only with deposition.
        setup.insert(16, (ocpt_run._packet(2), 17))
    for command, _ in setup:
        if command[0] in (3, 4):
            word = int.from_bytes(command[4:6], "little")
            if word == 32768:
                continue
            scale = single(0.0001) if command[0] == 3 else 10 * gain / 32767
            if not limits["minPotentialV"] <= (word - 32768) * scale <= limits["maxPotentialV"]:
                raise ValueError("PSA 校正后的电位控制字超过保护范围")
    return voltage, current, tuple(setup), packet


@dataclass(frozen=True, slots=True)
class Observation:
    deposition: bool
    index: int
    raw: bytes
    time: float
    value: float
    native_charge: float | None = None
    integral: float | None = None


class Decoder:
    def __init__(self, plan, program, voltage, current, envelope):
        self.plan, self.program, self.voltage, self.envelope = plan, program, voltage, envelope
        self.monitor = DepositionMonitor(plan, current) if plan.depositing else None
        self.deposited = self.stripped = 0

    def deposit(self, ms, raw):
        monitor = self.monitor
        if not monitor or self.stripped or self.deposited >= self.program["depositionGuardPoints"]:
            raise ValueError("沉积监测阶段、时间或接收容量不符")
        row = monitor.append(ms, raw)
        adc = ((row.raw / (9999 * 32768) - 1) * 10 - monitor.zero) / monitor.gain
        if (
            abs(adc) >= 9.8
            or max(abs(row.current), abs(adc * monitor.sensitivity)) >= self.envelope["maxCurrentA"]
        ):
            raise ValueError("沉积电流达到保护上限或接近满量程，未启动溶出")
        self.deposited += 1
        return Observation(
            True, self.deposited, raw, ms / 1000, row.current, row.native_charge, monitor.integral
        )

    def accept(self, raw):
        spec = self.voltage
        if self.monitor and not self.deposited:
            raise ValueError("沉积监测缺失")
        if len(raw) != spec.size or raw[0] not in (0, 1):
            raise ValueError("PSA 溶出状态或字宽不符")
        if self.stripped >= self.program["guardPoints"]:
            raise ValueError("已达溶出保护时长，未收到结束标记")
        code = int.from_bytes(raw[-max(2, spec.mode) :], "little")
        if code > 65535 * spec.divider:
            raise ValueError("PSA 溶出原码超过累积上限")
        i = self.stripped + 1
        sample = spec.sample(raw, i, 0)
        adc = ((code / (spec.divider * 32768) - 1) * spec.full_scale - spec.adc_zero) / spec.adc_gain
        if max(abs(adc), abs(sample.volts[0])) >= spec.full_scale * 0.98:
            raise ValueError("溶出电位接近 ADC 满量程")
        for value in (sample.values[0], -adc / spec.amplification):
            if not self.envelope["minPotentialV"] <= value <= self.envelope["maxPotentialV"]:
                raise ValueError("溶出电位超出接线保护范围")
        self.stripped = i
        return Observation(False, i, raw, single(i * spec.interval), sample.values[0])

    def endpoint(self):
        if not self.stripped:
            raise ValueError("溶出首点前已收到结束标记，未生成电位曲线。请核对起始响应与截止电位")
        return dict(deposition=self.deposited, stripping=self.stripped, ending="device-tagged-end")


def _deposit(link, decoder, series, received, cancel, start):
    series["state"] = "depositing"
    first = len(link.steps)
    while not cancel():
        elapsed = perf_counter() - start
        if elapsed >= decoder.plan.duration:
            series["deposition_elapsed_s"] = elapsed
            if not decoder.deposited:
                raise IOError("沉积结束前没有收到监测电流，未启动溶出")
            return True
        ms = max(1, int(elapsed * 1000))
        if ms <= decoder.monitor.prior:
            sleep(0.001)
            continue
        if decoder.deposited >= decoder.program["depositionGuardPoints"]:
            raise IOError("沉积记录达到接收容量，已停止")
        raw = link.request(MONITOR, size=4, timeout=0.55, wait_ms=1)
        poll = link.steps[-1]
        handshake = poll["echo"]
        # Completed repeats are compressed. Keep the slowest send and its
        # ordinal, rather than misrepresenting the first poll as typical.
        if poll["send_ms"] > series.get("slowest_poll", {}).get("send_ms", -1):
            series["slowest_poll"] = dict(
                poll=decoder.deposited + 1, send_ms=poll["send_ms"], echo=handshake
            )
        if handshake[-1]["rx"] == "55AA":
            series.setdefault("monitor_echoes", []).append(
                dict(poll=decoder.deposited + 1, echo=handshake)
            )
        if len(link.steps) > first + 1:
            # Only successful contiguous polls share a step. Each full word
            # and its actual read-start clock remain in the VLT.
            prior = link.steps[first]
            prior["repeat"] = prior.get("repeat", 1) + 1
            link.steps.pop()
        try:
            reading = decoder.deposit(ms, raw)
        except (ValueError, ArithmeticError) as exc:
            series["rejected"] = dict(raw_hex=raw.hex(), ms=ms, error=str(exc))
            raise
        received(reading, perf_counter() - start)
        series["deposited"] = series["received"] = decoder.deposited
    return False


def _prepare(link, decoder, setup, series, received, cancel):
    series["state"] = "preparing"
    origin = None
    for i, (packet, wait) in enumerate(setup):
        if cancel():
            return False
        if packet == MONITOR:
            if origin is None:
                raise ValueError("沉积监测缺少量程设置前的计时起点")
            if not _deposit(link, decoder, series, received, cancel, origin):
                return False
            series["state"] = "switching"
        else:
            if i + 1 < len(setup) and setup[i + 1][0] == MONITOR:
                # 21.02 reads GetTickCount just before slot 0, not after
                # the range has settled. The first observation is not I(0).
                if packet != ocpt_run._packet(0, decoder.plan.monitor_range):
                    raise ValueError("沉积监测量程设置不符")
                origin = perf_counter()
            if packet[0] == 40:
                series["range_settle_ms"] = wait = max(200, wait)
            link.request(packet, wait_ms=wait)
        series["prepared"] = i + 1
        if (
            decoder.plan.quiet
            and packet[0] in (5, 84)
            and setup[i + 1][0] == ocpt_run._packet(6, 1, 0, 1)
        ):
            series["state"] = "quiet"
            start = perf_counter()
            while (left := decoder.plan.quiet - (perf_counter() - start)) > 0:
                if cancel():
                    return False
                sleep(min(left, 0.01))
            series["quiet_elapsed_s"] = perf_counter() - start
            series["state"] = "switching"
    return not cancel()


def _collect(link, decoder, series, received, cancel):
    series["state"] = "stripping"
    link.port.timeout = 0.05
    origin = perf_counter()
    dt = decoder.voltage.interval
    end = origin + decoder.program["guardSeconds"] + 0.55
    while True:
        deadline = min(end, perf_counter() + dt * (1 if decoder.stripped else 2) + 0.55)
        data = sample_current._frame(link.port, decoder, series, deadline, cancel)
        if data is None:
            return
        if data == b"\x63":
            series["terminal_hex"] = "63"
            series["endpoint"] = decoder.endpoint()
            return
        elapsed = perf_counter() - origin
        try:
            reading = decoder.accept(data)
        except (ValueError, ArithmeticError) as exc:
            series["rejected"] = dict(
                index=decoder.stripped + 1, elapsed_s=elapsed, raw_hex=data.hex(), error=str(exc)
            )
            raise
        received(reading, elapsed)
        series["stripped"] = decoder.stripped
        series["received"] += 1


def execute(link, plan, program, envelope, rows, ratio, ready, received, cancel, baseline):
    voltage, current, setup, packet = parameters(plan, rows, ratio, envelope)
    decoder = Decoder(plan, program, voltage, current, envelope)
    t = link.trace
    t["applied_setup_sha256"] = sha256(b"".join(tx for tx, _ in setup)).hexdigest()
    t["applied_request_sha256"] = sha256(packet).hexdigest()
    series = t["series"] = dict(
        spec=asdict(voltage),
        load="sample",
        external=True,
        state="initializing",
        received=0,
        deposited=0,
        stripped=0,
        partial_hex="",
        request_hex=packet.hex(),
        prepared=0,
        launched=False,
    )
    if plan.depositing:
        series["deposition_calibration"] = dict(current)
    ready(voltage)
    if cancel():
        series["state"] = "cancelled"
        return
    t["exit_sequence"] = "pending"
    try:
        if _prepare(link, decoder, (*baseline, *setup), series, received, cancel):
            link.request(packet, stream=True)
            series["launched"] = True
            _collect(link, decoder, series, received, cancel)
    except Exception as exc:
        series["failure"] = dict(stage=series["state"], message=str(exc) or type(exc).__name__)
        raise
    finally:
        if link.aligned:
            ended = series.get("terminal_hex") == "63"
            if series["launched"]:
                ocpt_run._stop(link, abort=not ended)
                receipt = trailer.inspect(t["stop"])
                if not ended and receipt.marker != len(trailer.MARKER):
                    raise IOError("PSA 停止标记未确认")
            for tx, delay in plan.finish:
                link.request(tx, wait_ms=delay)
            if series["launched"]:
                if not sample_current.checked_stop(t["stop"], "PSA", ended):
                    raise IOError("PSA 停止或收尾异常")
                lost = sample_current.interrupted_word(
                    receipt, decoder, series, stopped=not ended and cancel()
                )
                if lost is not None:
                    series["undelivered_hex"] = lost
            t["exit_sequence"] = "sent"
    series["state"] = "complete" if "endpoint" in series else "cancelled"
