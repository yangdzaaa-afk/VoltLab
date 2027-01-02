"""Host-terminated BE, with independent pre-stage, grouped readings and physical interlocks."""

from dataclasses import asdict, dataclass

from voltlab.acquisition import ocpt_run, trailer
from voltlab.acquisition.checks import be_history
from voltlab.acquisition.checks.common import CHECK, settle_before_check
from voltlab.acquisition.checks.native_adc import timed_setpoint
from voltlab.acquisition.checks.pulse_scan import ScanInput
from voltlab.acquisition.spot import reading

ARITHMETIC = "21.02-x87-offset-v1"


def channel(stage, coeff, arithmetic=ARITHMETIC):
    """Use native precision for new reads and preserve historical VLT arithmetic."""
    spec = stage.channel(coeff)
    if arithmetic is None:
        return spec
    if arithmetic != ARITHMETIC:
        raise ValueError("未识别的 BE 电流换算版本")
    return ScanInput(**asdict(spec))


@dataclass(frozen=True)
class Window:
    pre: bool
    index: int
    raw: bytes
    current: float
    charge: float
    elapsed: float
    ratio: float | None
    background: float
    background_count: int
    first: float
    codes: tuple
    currents: tuple


class Reduction:
    """Decode each input before averaging. A trip cannot be hidden by opposite currents."""

    def __init__(self, spec, timing, limit, pre, background=0.0, background_count=0):
        self.spec, self.limit, self.pre = spec, limit, pre
        self.background = background
        self.background_count = background_count
        self.storage = be_history.Storage(timing)
        self.pending = bytearray()
        self.codes = []
        self.currents = []
        self.count = 0

    def feed(self, raw):
        s = self.storage
        if s.total >= self.spec.length:
            raise ValueError("BE 超出接收保护范围")
        ocpt_run.validate_counts(raw, self.spec)
        pt = self.spec.sample(raw, s.total, s.charge)
        if not abs(pt.volts[0]) < self.spec.overflow_at or not abs(pt.values[0]) < self.limit:
            raise ValueError("BE 单次读数达到电流或量程限值")
        self.pending.extend(raw)
        self.codes.append(pt.code)
        self.currents.append(pt.values[0])
        reading = s.feed(pt.values[0])
        if reading is None:
            return None
        self.count += 1
        result = Window(
            self.pre,
            self.count,
            bytes(self.pending),
            reading.current,
            reading.charge,
            reading.elapsed,
            reading.ratio,
            self.background,
            self.background_count,
            s.first,
            tuple(self.codes),
            tuple(self.currents),
        )
        self.pending.clear()
        self.codes.clear()
        self.currents.clear()
        return result


def endpoint(program, point):
    if point.pre:
        return None
    reasons = []
    seconds = program.get("timeLimitS")
    if seconds is not None and be_history.elapsed_limit(point.elapsed, seconds):
        reasons.append("time")
    if point.ratio is not None and point.ratio < program["ratioPercent"]:
        reasons.append("ratio")
    if program["chargeLimitC"] is not None and abs(point.charge) >= program["chargeLimitC"]:
        reasons.append("charge")
    if reasons:
        return dict(
            index=point.index,
            ratio_pct=point.ratio,
            charge_C=point.charge,
            reasons=reasons,
            **(dict(elapsed_s=point.elapsed, limit_s=seconds) if seconds is not None else {}),
        )
    return None


def _collect(link, reduction, program, received, cancel):
    series = link.trace["series"]
    offset = series["windows"]

    def receive(raw, elapsed):
        try:
            window = reduction.feed(raw)
        except (ValueError, OverflowError) as exc:
            series["rejected"] = dict(
                raw_hex=raw.hex(), elapsed_s=elapsed, index=reduction.storage.total + 1
            )
            raise IOError(str(exc)) from exc
        if window is not None:
            received(window, elapsed)
            series["windows"] += 1
            hit = endpoint(program, window)
            if hit:
                series["endpoint"] = hit

    try:
        full = ocpt_run._collect(
            link, reduction.spec, receive, lambda: "endpoint" in series or cancel(), retain_rejected=True
        )
        return full or "endpoint" in series
    finally:
        series["conversions"] += reduction.storage.total
        series["received"] = series["windows"]
        series["pre_received" if reduction.pre else "main_received"] = series["windows"] - offset
        if reduction.pending:
            series["window_prefix_hex"] = reduction.pending.hex()


def _setup(link, sequence, coeff, target, envelope, cancel):
    for packet, delay in sequence:
        if cancel():
            return False
        if packet != CHECK:
            link.request(packet, wait_ms=delay)
            continue
        if not settle_before_check(sequence, link.trace["series"], cancel):
            return False
        raw = link.request(packet, size=4, timeout=0.55)
        link.trace["series"]["startup_raw_hex"] = raw.hex()
        check = reading(raw, coeff)
        link.trace["connection_check"] = check
        v = check["potential_V"]
        check.update(
            target_V=target,
            tolerance_V=envelope["startupToleranceV"],
            passed=abs(v - target) <= envelope["startupToleranceV"]
            and envelope["minPotentialV"] <= v <= envelope["maxPotentialV"],
        )
        if not check["passed"]:
            raise IOError("BE 样品启动电位核对失败")
    return not cancel()


def _stop(link):
    ocpt_run._stop(link)
    tail = trailer.inspect(link.trace["stop"])
    if tail.marker != len(trailer.MARKER) or tail.missing:
        raise IOError("BE 停止标记未确认")
    return tail


def execute(link, program, stages, envelope, rows, ratio, ready, received, cancel, baseline, target):
    main, pre = stages.main, stages.pre
    coeff = next(r for r in rows if r["channel"] == 1 and r["span"] == 10.0)
    spec = channel(main, coeff)
    trace = link.trace
    series = trace["series"] = dict(
        load="sample",
        external=True,
        state="initializing",
        spec=asdict(spec),
        arithmetic=ARITHMETIC,
        received=0,
        conversions=0,
        windows=0,
        main_received=0,
        pre_received=0,
        main_started=False,
        partial_hex="",
        main_V=timed_setpoint(main, ratio),
    )
    if pre:
        series["pre_V"] = timed_setpoint(pre, ratio)
        series["pre_spec"] = asdict(channel(pre, coeff))
    ready(spec)
    launched = stopping = False
    background, n = 0.0, 0
    limit = envelope["maxCurrentA"]
    trace["exit_sequence"] = "pending"
    series["state"] = "cancelled"
    try:
        if not _setup(link, (*baseline, *(pre or main).setup), coeff, target, envelope, cancel):
            return
        if pre:
            before = Reduction(channel(pre, coeff), be_history.PRE, limit, True)
            series.update(phase="pre", pre_request_hex=pre.request.hex())
            link.request(pre.request, stream=True)
            launched = True
            if not _collect(link, before, program, received, cancel) or cancel():
                return
            # Never fall through to the main potential after an operator stop.
            stopping = True
            _stop(link)
            link.request(pre.finish[0][0], wait_ms=pre.finish[0][1])
            trailer.check_be_handoff(trace["stop"])
            series["pre_stop"] = trace.pop("stop")
            stopping = launched = False
            background, n = before.storage.residual()
            series.update(background_A=background, background_count=n)
            if not _setup(link, pre.finish[1:], coeff, target, envelope, cancel):
                return
        stage = Reduction(
            spec, be_history.clock(main.interval, automatic=main.automatic), limit, False, background, n
        )
        if cancel():
            return
        series.update(phase="main", request_hex=main.request.hex())
        link.request(main.request, stream=True)
        launched = series["main_started"] = True
        if not _collect(link, stage, program, received, cancel):
            return
        if "endpoint" not in series:
            series["state"] = "guard"
            raise IOError("BE 到达保护时长，尚未达到电流比或电量截止，记录不完整")
        series["state"] = "complete"
    except Exception as exc:
        series["failure"] = dict(message=str(exc))
        if series["state"] != "guard":
            series["state"] = "interrupted"
        raise
    finally:
        if link.aligned and not stopping:
            tail = _stop(link) if launched else None
            for pkt, delay in main.finish:
                link.request(pkt, wait_ms=delay)
            if tail and tail.excess:
                series["state"] = "review"
                raise IOError("BE 停止阶段出现未确认余码，保留联锁")
            trace["exit_sequence"] = "sent"
