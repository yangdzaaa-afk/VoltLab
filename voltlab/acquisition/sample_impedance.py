"""Sample impedance codecs and execution with a per-connection safety window."""

from dataclasses import asdict, dataclass, field
from math import isfinite

from .checks import dac, fixed_phase, frequency, imp_range, lockin, quiet, spectral
from .checks.common import CHECK
from .decoders.adc import single
from .spot import reading


@dataclass(frozen=True)
class Limits:
    current: float
    headroom: float

    def __post_init__(self):
        if not all(isfinite(x) and x > 0 for x in (self.current, self.headroom)):
            raise ValueError("样品阻抗保护范围无效")


@dataclass(frozen=True)
class SweepInput(frequency.Input):
    limits: Limits = field(kw_only=True)


@dataclass(frozen=True)
class TrackingSweepInput(frequency.TrackingInput):
    limits: Limits = field(kw_only=True)


@dataclass(frozen=True)
class PotentialInput(spectral.Input):
    limits: Limits = field(kw_only=True)


@dataclass(frozen=True)
class TimedInput(spectral.TimedInput):
    limits: Limits = field(kw_only=True)


@dataclass(frozen=True)
class PhaseInput(spectral.WindowInput):
    method: str
    length: int
    frequency: float
    adc_zero: float
    adc_gain: float
    second_zero: float
    second_gain: float
    prior: int
    code: int
    voltage_gain: float
    phase: fixed_phase.Settings
    limits: Limits
    mode = "phase48"
    has_pilot = False
    size = lockin.LENGTH
    external = True

    def __post_init__(self):
        self.check_calibration()
        if self.phase.hz != self.frequency or self.method not in ("IMPE", "IMPT"):
            raise ValueError("相位积分与定频阻抗计划不匹配")
        imp_range.manual_sensitivity(self.code)

    @property
    def receiver(self):
        return self.phase.clock(self.prior)

    @property
    def sensitivity(self):
        return imp_range.manual_sensitivity(self.code)

    def tone(self, index):
        return self.receiver

    def validate(self, raw, index=1):
        return lockin.validate(
            raw,
            self.receiver,
            self.calibration(index),
            external=True,
            limits=self.limits,
            code=self.code,
            voltage_gain=self.voltage_gain,
        )

    def sample(self, raw, index):
        rx = self.receiver
        pkt, _ = lockin.sample(
            raw,
            index,
            rx,
            self.calibration(index),
            external=True,
            limits=self.limits,
            code=self.code,
            voltage_gain=self.voltage_gain,
        )
        return pkt, (rx.cycles, rx.synthesized, rx.ticks)


@dataclass(frozen=True)
class Hold:
    """Channel 1 on the startup range, before any frequency-specific gain."""

    method: str
    adc_zero: float
    adc_gain: float
    mode = 0
    sensitivity = single(0.001)
    overflow_at = 9.8


def monitored_setup(setup):
    # Insert one logical monitor step between the two initial filter
    # requests. The transport repeats slot 7 until the host time elapses.
    at = next(i for i, (p, _) in enumerate(setup) if p[0] == 2) + 1
    if [p[0] for p, _ in setup[9:11]] != [3, 4] or setup[at][0][0] != 6 or setup[at] != setup[at + 1]:
        raise ValueError("静置前后的阻抗启动电位或滤波器不一致")
    monitor = (setup[at][0][:-2] + bytes((5, 0)), 100)
    return (
        *setup[: at + 1],
        *setup[9:11],
        (quiet.AUX_ZERO, 2),
        monitor,
        (quiet.CURRENT, 1),
        *setup[at + 1 :],
    )


def parameters(plan, program, rows, ratio, envelope):
    if [(r["channel"], r["span"]) for r in rows] != [(1, 10.0), (1, 2.5), (2, 10.0), (2, 2.5)]:
        raise ValueError("阻抗需同时核对电流、电压和两档 ADC 标定")
    positions = tuple(plan.positions()) if plan.method == "IMPE" else (plan.mv / 1000,)
    step = 10 * dac.scale(ratio) / 32767
    words = [dac.bias(v, ratio)[0] for v in positions]
    if plan.method == "IMPE" and len(set(words)) != len(positions):
        raise ValueError("标定后相邻的实际直流电位无法分辨")
    applied = [(word - 32768) * step for word in words]
    available = min(
        min(min(positions), min(applied)) - envelope["minPotentialV"],
        envelope["maxPotentialV"] - max(max(positions), max(applied)),
    )
    if type(plan) is frequency.Sweep and plan.drive_guard().get("driveGuardV") != program.get(
        "driveGuardV"
    ):
        raise ValueError("高频激励保护值与实际扫频设置不一致")
    if available <= max(program["peakV"], program.get("driveGuardV", 0)):
        raise ValueError("实际直流电位字加交流峰值超出保护窗口")
    limits = Limits(envelope["maxCurrentA"], available)
    if type(plan) is frequency.Sweep:
        receiver = TrackingSweepInput if plan.adaptive else SweepInput
        spec = receiver(**asdict(plan.from_adc(rows, external=True)), limits=limits)
    elif plan.phase:
        first, second = rows[0], rows[2]
        spec = PhaseInput(
            plan.method,
            plan.count,
            plan.frequency,
            first["zero"],
            first["gain"],
            second["zero"],
            second["gain"],
            plan.range_code,
            plan.range_code,
            plan.ac.gain,
            plan.phase,
            limits,
        )
    else:
        kind = TimedInput if type(plan) is spectral.Timed else PotentialInput
        index = int(plan.receiver.narrow)
        first, second = rows[index], rows[index + 2]
        spec = kind(
            plan.method,
            plan.count,
            plan.frequency,
            first["zero"],
            first["gain"],
            second["zero"],
            second["gain"],
            external=True,
            code=plan.range_code,
            voltage_gain=plan.ac.gain,
            limits=limits,
        )
    setup = spectral.relay_setup(plan, ratio)
    if program.get("quietSeconds"):
        setup = monitored_setup(setup)
    return spec, setup, applied


def startup(raw, coeff, target, envelope):
    check = reading(raw, coeff)
    measured = check["potential_V"]
    tolerance = envelope["startupToleranceV"]
    check.update(
        target_V=target,
        tolerance_V=tolerance,
        passed=abs(measured - target) <= tolerance
        and envelope["minPotentialV"] <= measured <= envelope["maxPotentialV"],
    )
    return check


def execute(link, plan, program, envelope, rows, ratio, ready, received, cancel, progress):
    spec, setup, applied = parameters(plan, program, rows, ratio, envelope)

    def preflight(conn, coeff, mv):
        raw = conn.request(CHECK, size=4, timeout=0.55)
        conn.trace["series"]["startup_raw_hex"] = raw.hex()
        check = startup(raw, coeff, applied[0], envelope)
        conn.trace["connection_check"] = check
        if not check["passed"]:
            raise IOError("阻抗启动读数超出接线保护或设定容差，未发出测量请求")

    wave = None
    if spectral.needs_wave(plan):
        wave = lockin.bound_wave(
            plan.amplitude_mv, link.trace["calibration"], spec.limits.headroom, fixed=plan.method != "IMP"
        )
    link.trace["dc_values_V"] = applied

    def hold():
        link.trace["quiet_setpoint_V"] = applied[0]
        return quiet.monitor(
            link,
            Hold(plan.method, spec.adc_zero, spec.adc_gain),
            program["quietSeconds"],
            spec.current_limit,
            cancel,
            progress,
        )

    monitor = None
    if program.get("currentBias"):
        from .checks.impedance_bias import Monitor

        monitor = Monitor(plan, program, ratio, rows, spec.current_limit)
    link.window_status = progress
    spectral.run_windows(
        link,
        plan,
        ratio,
        rows,
        ready,
        received,
        cancel,
        setup=setup,
        spec=spec,
        preflight=preflight,
        check=CHECK,
        wave=wave,
        hold=hold if program.get("quietSeconds") else None,
        bias=monitor,
    )
