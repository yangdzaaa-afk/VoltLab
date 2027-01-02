"""Open-circuit input from the same connection used by ordinary experiments."""

from dataclasses import asdict

from voltlab.acquisition import ocpt_run
from voltlab.acquisition.checks.native_adc import open_circuit, open_clock
from voltlab.acquisition.decoders.adc import ExtendedChannel, single
from voltlab.data.potential_program import intervals


def count_mismatch(dt, seconds, host, expected):
    """Suggest an independently representable period without changing the plan."""
    detail = f"开路原厂计时产生 {host} 点，与输入时长的 {expected} 个完整间隔不符。"
    us = round(dt * 1e6)
    step = 1 if us < 10 or us >= 10000 else 5 if us < 100 else 50 if us < 1000 else 100
    for i in range(1, 17):
        candidate = ((us // step) + i) * step / 1e6
        try:
            plan = open_clock(candidate, seconds)
        except ValueError:
            continue
        if plan.multiplier == 1 and plan.timer.count == intervals(seconds, candidate):
            return detail + f"可将输入间隔改为 {candidate:.12g} s（{plan.timer.count} 点）"
    return detail + "请核对实际步长或时长"


def compile_fields(fields, expected):
    duration, interval = float(fields["duration"]), float(fields["dt"])
    program = open_circuit(interval, duration, policy=fields.get("clockPolicy", "exact"))
    t = program.timing
    if t.count != expected:
        raise ValueError(count_mismatch(interval * program.interval_factor, duration, t.count, expected))
    changes = {}
    if program.interval_factor > 1:
        changes.update(
            requestedPoints=intervals(duration, interval),
            requestedInterval=interval,
            intervalFactor=program.interval_factor,
        )
    if program.wrapped_count is not None:
        changes.update(wrappedHostPoints=program.wrapped_count)
    return program, changes


def resolve(audit):
    fields = audit["operationalPlan"]["fields"]
    duration, interval = float(fields["duration"]), float(fields["dt"])
    program, changes = compile_fields(fields, audit["nominalPoints"])
    t = program.timing
    if t.count > 5000000:
        raise ValueError("开路记录超过当前本机 500 万点容量，未改变输入间隔或时长")
    low, high = float(fields["el"]), float(fields["eh"])
    if not -10 <= low < high <= 10:
        raise ValueError("开路电位提醒范围应按实际参比递增并在输入量程内")
    return (
        program,
        dict(
            method="OCPT",
            control="open-circuit",
            points=t.count,
            mode=t.mode,
            **(dict(bufferedReadback=True, endByCount=program.count_end) if t.mode in (0, 1) else {}),
            interval=interval * program.interval_factor,
            **changes,
            durationSeconds=duration,
            finalSeconds=single(t.interval * t.count),
            alertLowV=low,
            alertHighV=high,
            alertOnly=True,
            automatic=False,
            chargeLimitC=None,
            variable=False,
            hardwareVerified=False,
        ),
        audit,
    )


def channel(native, rows):
    (coeff,) = [r for r in rows if (r["channel"], r["span"]) == (1, 10.0)]
    t = native.timing
    return ExtendedChannel(
        "OCPT",
        t.mode,
        t.count,
        10.0,
        coeff["zero"],
        coeff["gain"],
        single(9.8),
        t.interval,
        divider=1 if t.mode <= 2 else t.low + 65536 * t.high,
    )


def execute(link, native, rows, ready, received, cancel):
    spec = channel(native, rows)
    series = link.trace["series"] = dict(
        load="sample",
        input_only=True,
        spec=asdict(spec),
        received=0,
        request_hex=native.request.hex(),
        state="initializing",
    )

    def checked(raw, elapsed):
        point = spec.sample(raw, series["received"], 0)
        if abs(point.volts) >= spec.overflow_at:
            series["rejected"] = dict(index=series["received"] + 1, raw_hex=raw.hex(), elapsed_s=elapsed)
            raise IOError("开路电位 ADC 已接近饱和，已停止并保留原码")
        received(raw, elapsed)

    ocpt_run.receive(
        link,
        spec,
        native.setup,
        native.request,
        ready,
        checked,
        cancel,
        sample=True,
        count_end=native.count_end,
    )
