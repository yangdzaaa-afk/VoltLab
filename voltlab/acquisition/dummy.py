"""Small, bounded checks of the 660E internal dummy resistor.

Only for disconnected external leads and the verified high-speed 50 Hz
profile. No external cell, held output, pretreatment, custom byte input or
automatic command replay. Internal IMP permits one fresh handshake on a
silent first token. These readings belong to instrument checks, not samples.
"""

from dataclasses import asdict, dataclass

from . import ocpt_run
from .checks import (
    alternating,
    amperometric,
    chrono,
    frequency,
    ft_boundary,
    ft_resistor,
    hmv_resistor,
    integrated,
    linear_steps,
    multistep,
    pulse_scan,
    pulses,
    resistor,
    spectral,
    sweep_step,
)
from .checks.common import CHECK, RANGE, Internal, _finish, _setup, check_start
from .checks.common import SENSITIVITY as SENSITIVITY
from .chi660 import isolated
from .decoders.adc import single, sweep, timed
from .decoders.charge_adc import Charge
from .decoders.pulse_adc import Pulse
from .ocpt import Timing, _clock
from .ocpt_run import _packet
from .spot import reading

IMPEDANCE_CHECKS = (spectral.Check, frequency.Sweep)
CURRENT_LIMIT = 1e-4
LEVELS = (-10, -5, 0, 5, 10)
STEPS = ("CA", "CC")
STEP_MV = {"CA": (5, 10, 15, 20), "CC": (15, 20)}
HOLD_MS = (500, 1000, 2000)


@dataclass(frozen=True)
class Reading:
    value: float
    volts: float
    overflow: bool
    charge: float | None
    current: float | None
    values: tuple = ()
    components: tuple = ()


class Decoder:
    """Each invocation belongs to one run, in acquisition order."""

    def __init__(self, spec):
        self.spec = spec
        self.charge = 0.0
        self.cc = spec.converter() if isinstance(spec, Charge) else None

    def __call__(self, raw, index):
        if isinstance(self.spec, sweep_step.Input):
            pkt, levels, limit = self.spec.sample(raw, index, self.charge)
            self.charge = pkt.charge or 0.0
            strongest = max(levels, key=abs)
            return Reading(
                pkt.values[0],
                pkt.volts[0],
                pkt.overflow or abs(strongest) > limit,
                pkt.charge,
                single(strongest * pkt.sensitivity),
                pkt.values,
                levels,
            )
        if isinstance(self.spec, Pulse):
            pkt = self.spec.sample(raw, index + 1, self.charge)
            if pkt.charge is not None:
                self.charge = pkt.charge
            components = pkt.volts + pkt.auxiliary
            if self.spec.method == "IPAD":
                # A small integrated average can hide excessive transients.
                strongest = max(components, key=abs)
            elif self.spec.method in alternating.WAVE_COUNTS:
                # Do not let cancellation in the two differences conceal
                # an out-of-bounds DC input or extrema at the converter.
                strongest = max((*(4 * v for v in pkt.volts), *pkt.auxiliary), key=abs)
            else:
                strongest = max(pkt.volts, key=abs)
            return Reading(
                pkt.values[0],
                pkt.volts[0],
                abs(strongest) > self.spec.overflow_at if pkt.overflow is None else pkt.overflow,
                pkt.charge,
                single(strongest * pkt.sensitivity),
                pkt.values,
                components,
            )
        if self.cc is not None:
            pkt = self.cc(raw, index + 1, self.charge)
            self.charge = pkt.charge
            # The CC working accumulator and the anodic-positive display have
            # opposite signs. Use the measured current, not Q, for the guard.
            v = pkt.volts[0]
            return Reading(pkt.values[0], v, pkt.overflow, pkt.values[0], single(v * pkt.sensitivity))
        point = self.spec.sample(raw, index, self.charge)
        self.charge = point.charge or 0.0
        current = point.value if self.spec.method != "OCPT" else None
        return Reading(point.value, point.volts, point.overflow, point.charge, current)


def amperometry(mv, interval, points):
    """Fixed range and voltages in mV. No user-specified waveforms."""
    t = ocpt_run.plan(interval, points)
    if type(mv) is not int or mv not in LEVELS:
        raise ValueError("仅允许已核对的内部测试电位")
    if interval * points > 30 or points > 600 or interval > 0.5:
        raise ValueError("内置电阻测试限 30 秒、600 点，间隔最多 500 ms")
    dac = 32768 + 10 * mv
    return Internal(
        "i-t",
        mv,
        interval,
        points,
        t,
        _setup(ocpt_run.FILTER[interval], dac, 5 if interval == 0.02 else 6),
        ocpt_run._series(t, dac=dac, range_code=RANGE, direction=int(mv < 0)),
        _finish(),
    )


SWEEPS = ("CV", "LSV", "TAFEL", "SCV")
RATES = (10, 20, 50, 100)
SPANS = (10, 20)


def sweep_check(method, width, rate, up):
    """Small scans on the built-in resistor. Width and rate are mV and mV/s."""
    if (
        type(method) is not str
        or method not in SWEEPS
        or type(width) is not int
        or width not in SPANS
        or type(rate) is not int
        or rate not in RATES
        or type(up) is not bool
        or (method == "SCV" and rate != 20)
    ):
        raise ValueError("仅支持已核对的内置电阻扫描条件")
    steps = 2 if method == "CV" else 1
    mv = 0 if steps == 2 else (-width if up else width)
    dac = 32768 + 10 * mv
    first = width if steps == 2 else 2 * width
    count = first + 2 * width * (steps - 1)
    args = [0] * 37
    args[0], args[1], args[7] = dac, 32768, RANGE
    args[24], args[25] = steps, int(up)
    if method == "SCV":
        # 4 mV steps, 200 ms per step, 16.7 ms integration time.
        count = 2 * width // 4
        period = 0.2
        args[4:7] = [40, 65535, 65495]
        args[9:12] = [177, 2, 306]
        args[17:19] = [1, count]
        args[21] = divider = 8350
        slot, k, pole = 20, 5, 1
    else:
        # The 0.1 mV DAC clock and the 1 mV sample clock differ by ten.
        period = 1 / rate
        reload, prescale, factor = _clock(single(period / 10))
        args[9:12] = [reload, prescale, factor or 0]
        args[17:19] = [first, 2 * width]
        args[20:22] = [10, 50000 // rate]
        divider = args[20] * args[21]
        args[23] = int(method == "TAFEL")
        slot, k, pole = 13, 5 if rate == 100 else 6, 6 if rate == 10 else 5
    args[15], args[19] = count, 4
    t = Timing(single(period), count, 4, args[9], args[10], args[11], divider, 0)
    return Internal(
        method,
        mv,
        period,
        count,
        t,
        _setup(k, dac, 6, pole),
        _packet(slot, *args),
        _finish(),
        width=width,
        rate=rate,
        up=up,
    )


def step_levels(plan):
    if plan.method not in STEPS:
        raise ValueError("需要阶跃检查设置")
    if isinstance(plan, chrono.Program):
        return tuple((plan.first_mv, plan.second_mv)[i % 2] for i in range(plan.segments))
    first = plan.width if plan.up else -plan.width
    return (first, 0 if plan.method == "CC" else -first)[: plan.segments]


def step_check(method, width, hold_ms, segments, up):
    """The verified CA/CC profile always has 100 conversions per step."""
    if (
        type(method) is not str
        or method not in STEPS
        or type(width) is not int
        or width not in STEP_MV[method]
        or type(hold_ms) is not int
        or hold_ms not in HOLD_MS
        or type(segments) is not int
        or segments not in (1, 2)
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻阶跃电位、脉宽、段数和方向")
    first = width if up else -width
    return chrono.resolve(
        dict(
            method=method,
            start_mv=0,
            first_mv=first,
            second_mv=0 if method == "CC" else -first,
            hold_ms=hold_ms,
            sample_ms=hold_ms // 100,
            segments=segments,
        )
    )


def coordinates(plan, spec):
    """Host convention: do not extend the measured series by one endpoint."""
    if plan.method == "i-t":
        yield from timed(spec)
    elif isinstance(plan, (ft_resistor.Program, hmv_resistor.Program)):
        yield from plan.coordinates()
    elif plan.method in alternating.WAVE_COUNTS:
        yield from alternating.coordinates(plan)
    elif plan.method in amperometric.MEASURED:
        yield from amperometric.coordinates(plan)
    elif isinstance(plan, (pulse_scan.Scan, linear_steps.Scan)):
        yield from plan.coordinates(spec)
    elif plan.method in pulses.PERIODS:
        yield from pulses.coordinates(plan)
    elif plan.method == "SSF":
        yield from (p.elapsed_ms / 1000 for p in plan.positions)
    elif plan.method in (*STEPS, "STEP", "IPAD"):
        for i in range(plan.count):
            yield single((i + 1) * spec.interval)
    elif plan.method in ("CV", "LSV"):
        from .checks import we1_scan
        if isinstance(plan, we1_scan.Scan):
            yield from plan.coordinates(spec)
        else:
            a = plan.width / 1000
            yield from sweep(spec, plan.mv / 1000, -a, a, plan.up)
    else:
        pos = single(plan.mv / 1000)
        step = single(0.004 if plan.method == "SCV" else 0.001)
        for _ in range(spec.length):
            yield pos
            pos = single(pos + (step if plan.up else -step))


def preflight(raw, coeff, mv):
    observed = reading(raw, coeff)
    start = single(mv / 1000)
    observed["passed"] = start - 0.1 <= observed["potential_V"] <= start + 0.1
    return observed


def execute(link, plan, coeff, ready, received, cancel, *, load_gate=None):
    if not isinstance(plan, Internal) or plan.method == "BE" or plan.request[:2] == b"\x1b\x00":
        raise ValueError("此计划未核对内置电阻选择，不能用于设备检查")
    if isinstance(plan, ft_resistor.Program):
        if (
            load_gate is None
            or not link.calibration
            or ft_resistor.recheck(plan, link.trace.get("dac"), link.calibration["words"]) != plan
        ):
            raise ValueError("FTACV 需要本次完整标定和内阻检查")
    if (
        plan.method == "HMV"
        or plan.request[:2] == b"\x33\x00"
        or any(k[:2] == b"\x32\0" for k, _ in plan.setup)
    ):
        if (
            type(plan) is not hmv_resistor.Program
            or not callable(load_gate)
            or not link.calibration
            or hmv_resistor.recheck(plan, link.trace.get("dac")) != plan
            or link.trace.get("ratio") != plan.native.ratio
        ):
            raise ValueError("HMV 必须先核对零转速条件、实读系数和内阻")
    spec = plan.channel(coeff)
    series = link.trace["series"] = dict(
        spec=asdict(spec),
        level_mV=plan.mv,
        width_mV=plan.width,
        rate_mV_s=plan.rate,
        hold_ms=plan.hold_ms,
        segments=plan.segments,
        period_ms=plan.period_ms,
        frequency_Hz=plan.frequency,
        up=plan.up,
        received=0,
        state="initializing",
        isolated=True,
        internal=True,
    )
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return

    decode = Decoder(spec)
    turn = [] if isinstance(plan, ft_resistor.Program) and plan.segments == 2 else None

    def checked_sample(raw, elapsed):
        p = decode(raw, series["received"])
        if turn is not None:
            turn.append(int.from_bytes(raw, "little"))
        received(raw, elapsed)
        if p.overflow or abs(p.current) >= CURRENT_LIMIT:
            series["received"] += 1
            raise IOError("电流超出内部测试预期，已中止并保留异常点")

    response = None
    if load_gate is not None:
        if not callable(load_gate) or not resistor.supported(plan):
            raise ValueError("计划不支持内阻响应核对")
        series["state"] = "checking"
        try:
            response = resistor.inspect(link, coeff, cancel)
        except InterruptedError:
            if not cancel() or link.trace.get("exit_sequence") != "sent":
                raise
            series["state"] = "cancelled"
            return
        except BaseException:
            series["state"] = "interrupted"
            raise
        if cancel():
            series["state"] = "cancelled"
            return
    launched = completed = False
    approved = False
    link.trace["exit_sequence"] = "pending"
    try:
        for packet, delay in plan.setup:
            if cancel():
                break
            if packet == hmv_resistor.UPLOAD:
                if not approved or type(plan) is not hmv_resistor.Program:
                    raise ValueError("HMV 尚未核对内置电阻")
                hmv_resistor.prepare(link, plan)
            elif packet == alternating.WAVE_QUERY:
                if isinstance(plan, ft_resistor.Program):
                    ft_resistor.prepare(link, plan)
                else:
                    alternating.prepare(link, plan)
            elif packet == alternating.PROFILE:
                if link.profile() != 0:
                    raise IOError("交流采集前的配置码发生变化，已取消测量")
            elif packet == CHECK:
                if response is None:
                    check_start(link, coeff, plan.mv, preflight)
                else:
                    report = resistor.verify_zero(link, response, coeff)
                    if cancel() or load_gate(report) is not True:
                        if not cancel():
                            raise IOError("内置电阻检查未收到确认，未启动采集")
                        break
                approved = True
            else:
                link.request(packet, wait_ms=delay)
        else:
            if not cancel():
                if not approved:
                    raise IOError("未完成启动核对，未启动采集")
                if isinstance(plan, hmv_resistor.Program):
                    hmv_resistor.check_wave(link.trace.get("wave"))
                link.request(plan.request, stream=True)
                launched = True
                series["state"] = "receiving"
                completed = ocpt_run._collect(link, spec, checked_sample, cancel)
    except BaseException:
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                if launched:
                    # Completed staircase and step methods return without ESC.
                    # Wait for the final conversion to settle before the echo.
                    ocpt_run._stop(
                        link,
                        abort=plan.method
                        not in ("SCV", *STEPS, "STEP", "SSF", "DPV", "NPV", "SWV", "HMV")
                        or not completed,
                    )
                for packet, delay in plan.finish:
                    link.request(packet, wait_ms=delay)
                link.trace["exit_sequence"] = "sent"
            except BaseException:
                series["state"] = "interrupted"
                raise
    if completed and link.trace.get("stop", {}).get("excess_bytes"):
        series["state"] = "review"
        if turn is None:
            raise IOError("内置电阻读数后有额外字节，请核对")
        # This never changes an ADC row, the raw trailer or its byte count.
        # Perform diagnostics only after the ordinary exit sequence succeeded.
        stop = link.trace["stop"]
        try:
            stop["ft_turn"] = ft_boundary.inspect(
                plan, spec, link.trace["firmware"]["version"], stop, turn
            )
        except ValueError as exc:
            raise IOError(f"内置电阻读数后有额外字节，{exc}") from exc
    series["state"] = "complete" if completed else "cancelled"


def resolve(settings, interval=None, points=None, *, external_step=False):
    if not isinstance(settings, dict):
        raise ValueError("请选择内置电阻检查方法")
    if set(settings) == {"method", "mv"} and settings["method"] == "i-t":
        return amperometry(settings["mv"], interval, points)
    if settings.get("method") == "HMV":
        p = hmv_resistor.resolve(settings)
    elif settings.get("method") == "FTACV":
        p = ft_resistor.resolve(settings)
    elif settings.get("method") == "SSF":
        p = sweep_step.resolve(settings)
    elif settings.get("method") == "IPAD":
        p = integrated.resolve(settings)
    elif settings.get("method") in STEPS and "start_mv" in settings:
        p = chrono.resolve(settings)
    elif settings.get("method") == "STEP":
        p = multistep.resolve(settings, external=external_step)
    elif settings.get("method") == "IMP":
        p = frequency.resolve(settings)
    elif settings.get("method") in spectral.METHODS and "frequency" in settings:
        p = spectral.resolve(settings)
    elif settings.get("method") in ("DPV", "NPV", "SWV", "DNPV") and "start_mv" in settings:
        p = pulse_scan.resolve(settings)
        if p.width > 15 or p.width + abs(p.amplitude_mv) > 50:
            raise ValueError("当前电阻夹具要求起止电位在 ±15 mV 内，含脉冲不超过 ±50 mV")
    elif settings.get("method") in ("SCV", "TAFEL") and "start_mv" in settings:
        p = linear_steps.resolve(settings,external=external_step)
    elif set(settings) == {"method", "width", "rate", "up"}:
        p = sweep_check(**settings)
    elif set(settings) == {"method", "width", "hold_ms", "segments", "up"}:
        p = step_check(**settings)
    elif "start_mv" in settings and settings.get("method") in ("ACV", "SHACV"):
        p = alternating.resolve(settings)
    elif set(settings) == {"method", "width", "frequency", "up"}:
        p = alternating.alternating_check(**settings)
    elif set(settings) in (
        {"method", "levels_mv", "times_ms", "cycles"},
        {"method", "width", "phase_ms", "cycles", "up"},
    ):
        p = amperometric.resolve(settings)
    elif set(settings) == {"method", "width", "period_ms", "up"}:
        p = pulses.pulse_check(**settings)
    else:
        raise ValueError("内置电阻检查参数不完整或有多余选项")
    if (
        interval is not None
        and (type(interval) not in (int, float) or interval != p.interval)
        or points is not None
        and (type(points) is not int or points != p.count)
    ):
        raise ValueError("采样点数或间隔与计划不符")
    return p


def acquire(
    port, *, confirmed, interval, points, internal, trace, ready, received, cancel, load_gate=None
):
    plan = resolve(internal, interval, points)
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("当前硬件配置与内置电阻检查不匹配")
        if isinstance(plan, IMPEDANCE_CHECKS):
            return spectral.execute(
                link, plan, ratio, rows, ready, received, cancel, preflight=preflight, check=CHECK
            )
        if isinstance(plan, hmv_resistor.Program):
            plan = hmv_resistor.resolve(plan.settings(), ratio)
            trace["dac"] = hmv_resistor.verification(plan)
        if isinstance(plan, ft_resistor.Program):
            plan = ft_resistor.calibrated(plan, ratio, link.calibration["words"])
            trace["dac"] = ft_resistor.verification(plan)
        if plan.method in alternating.WAVE_COUNTS:
            plan = alternating.calibrated(plan, ratio)
            trace["dac"] = alternating.verification(plan, ratio)
        if resistor.supported(plan):
            gate = load_gate if load_gate is not None else lambda report: report["passed"]
            return execute(link, plan, rows[0], ready, received, cancel, load_gate=gate)
        execute(link, plan, rows[0], ready, received, cancel)
