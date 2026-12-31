"""Profile-0 ECN input with separate current and baseline-compensated voltage channels."""

from dataclasses import asdict
from time import perf_counter, sleep

from . import ocpt_run, spot, trailer
from .checks import noise
from .checks.common import CHECK
from .decoders.adc import single

QUIET = ocpt_run._packet(5, 32768, 0)


def startup_check(raw, coefficient, envelope):
    initial = spot.reading(raw, coefficient)
    return dict(
        initial,
        passed=not initial["near_limit"] and abs(initial["potential_V"]) <= envelope["startupToleranceV"],
    )


def reference(raw, first, envelope):
    r = spot.reading(raw, first)
    if r["near_limit"] or not envelope["minPotentialV"] <= r["potential_V"] <= envelope["maxPotentialV"]:
        raise ValueError("ECN 参比初读超出输入范围，未开始噪声记录")
    return -r["potential_V"]


def decode(spec, raw, index, charge, envelope):
    point = spec.sample(raw, index, charge)
    if point.overflow:
        raise ValueError("电化学噪声输入达到 ADC 过载区")
    if spec.current and abs(point.values[0]) >= envelope["maxCurrentA"]:
        raise ValueError("噪声电流达到本次保护上限")
    return point


def _start(link, p, first, series, envelope, cancel):
    series["state"] = "preparing"
    for packet, delay in p.start:
        if cancel():
            return False
        if packet == CHECK:
            data = link.request(packet, size=4, timeout=0.55)
            result = link.trace["connection_check"] = startup_check(data, first, envelope)
            if not result["passed"]:
                raise ValueError("ECN 零点核对未通过，未开始噪声记录")
        else:
            link.request(packet, wait_ms=delay)
        if packet == QUIET:
            series["state"] = "quiet"
            start = perf_counter()
            while (left := p.quiet - (perf_counter() - start)) > 0:
                if cancel():
                    return False
                sleep(min(left, 0.02))
            series["quiet_elapsed_s"] = perf_counter() - start
            series["state"] = "preparing"
    if "U" in p.channel:
        series["state"] = "stabilizing"
        previous = 0.0
        while not cancel():
            raw = link.request(noise.REFERENCE, size=4, timeout=0.55)
            series["reference"].append(int.from_bytes(raw, "little"))
            baseline = reference(raw, first, envelope)
            if abs(single(baseline - previous)) <= 0.0001:
                return True
            previous = baseline
        return False
    return not cancel()


def execute(link, p, envelope, rows, ratio, ready, received, cancel):
    spec = p.spec(rows)
    first, _ = p.coefficients(rows)
    trace = link.trace
    series = trace["series"] = dict(
        spec=asdict(spec),
        load="sample",
        input_only=True,
        state="initializing",
        request_hex=p.request.hex(),
        reference=[],
        received=0,
        launched=False,
    )
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return
    charge = 0.0

    def accept(raw, elapsed):
        nonlocal charge
        i = series["received"] + 1
        try:
            point = decode(spec, raw, i, charge, envelope)
        except ValueError:
            series["rejected"] = dict(raw_hex=raw.hex(), index=i, elapsed_s=elapsed)
            raise
        charge = point.charge or 0.0
        received(raw, elapsed)

    def partial(data, prior, elapsed):
        # The current arrives first. Do not wait for a delayed voltage before
        # stopping an over-range input. No partial pair enters the plot.
        if spec.channel == "IU" and prior < 5 <= len(data):
            current = bytes(data[:5])
            if int.from_bytes(current, "little") > 65535 * spec.divider:
                series.update(partial_hex=bytes(data).hex(), partial_bytes=len(data))
                raise ValueError("ECN 电流累积原码超范围")
            from .decoders.adc import offset_voltage, word

            adc = single(
                offset_voltage(word(current), spec.divider, spec.full_scale, spec.adc_zero)
                / spec.adc_gain
            )
            if (
                abs(adc) > spec.overflow_at
                or abs(single(adc * spec.sensitivity)) >= envelope["maxCurrentA"]
            ):
                series.update(partial_hex=bytes(data).hex(), partial_bytes=len(data))
                raise ValueError("电压通道到达前噪声电流已达到保护上限")

    trace["exit_sequence"] = "pending"
    finished = False
    try:
        if not _start(link, p, first, series, envelope, cancel):
            series["state"] = "cancelled"
            return
        plan = p.configure(rows, ratio, series["reference"])
        series.update(state="compensating", baseline=plan.baseline)
        rest = plan.setup[len(p.start) + len(plan.reference) :]
        for packet, delay in rest:
            if cancel():
                series["state"] = "cancelled"
                return
            link.request(packet, wait_ms=delay)
        if cancel():
            series["state"] = "cancelled"
            return
        link.request(plan.request, stream=True)
        series.update(state="receiving", launched=True)
        finished = ocpt_run._collect(
            link, spec, accept, cancel, retain_rejected=True, inspect_partial=partial
        )
    except Exception as exc:
        series["failure"] = dict(stage=series["state"], message=str(exc) or type(exc).__name__)
        raise
    finally:
        if link.aligned:
            if series["launched"]:
                ocpt_run._stop(link)
                end = trailer.inspect(trace["stop"])
                if end.marker != len(trailer.MARKER) or end.missing:
                    raise IOError("ECN 停止标记不完整")
            for cmd, wait in noise.finish(p.channel):
                link.request(cmd, wait_ms=wait)
            if series["launched"] and (end.excess or finished and end.interrupted):
                raise IOError("ECN 停止后有未核对的额外原码")
            trace["exit_sequence"] = "sent"
    series["state"] = "complete" if finished else "cancelled"
