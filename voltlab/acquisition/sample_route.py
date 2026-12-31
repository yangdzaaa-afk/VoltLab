"""Independent sample ADC execution on a host-owned, validated connection.

No concrete physical binding is enabled yet. A host binding must establish
sample wiring and approved current/potential limits, own the existing device
lease, and return a calibrated-firmware-compatible CHI660 Link. Replay tests
inject a memory transport into that same Link rather than a mock recorder.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
from math import isfinite

from voltlab.experiments.bench_impedance import number
from voltlab.experiments.methods import METHODS
from voltlab.experiments.native_program import adc
from voltlab.experiments.operating_plan import compile_operating_plan

from . import device_gate, ocpt_run, trailer
from .checks.common import CHECK
from .checks.native_adc import timed_setpoint
from .chi660 import Link, _local_link
from .decoders.adc import Channel, single
from .spot import reading

SCOPE = "sample"
METHODS_SUPPORTED = frozenset(("it",))


def resolve(row):
    if not isinstance(row, dict) or row.get("tech") not in METHODS_SUPPORTED:
        raise ValueError("独立样品采集当前支持定时 i-t")
    if (
        set(row)
        - {
            "version",
            "name",
            "tech",
            "basis",
            "ref",
            "area",
            "currentBasis",
            "fields",
            "waitBefore",
            "macro",
            "legacyFields",
        }
        or row.get("version", 2) != 2
        or row.get("macro") is not None
        or row.get("legacyFields") is not None
        or row.get("waitBefore")
    ):
        raise ValueError("不执行宏、旧版参数或人工等待")
    if not isinstance(row.get("fields"), dict) or set(row["fields"]) != set(METHODS["it"][1]):
        raise ValueError("i-t 样品方案字段必须完整")
    audit = compile_operating_plan(row)
    raw = audit["operationalPlan"]
    f = raw["fields"]
    if number(f["qt"]) or f["aux"] != "off" or f["scales"] != "1" or str(f["charge"] or "").strip():
        raise ValueError("当前完整传输仅支持无静置、单主通道、单显示量程、定时截止；不省略未映射参数")
    native = adc(raw)
    t = native.timing
    if t.count != audit["nominalPoints"] or not 2 <= t.count <= 256_000:
        raise ValueError("采样点数不一致或超过原厂未合并记录范围")
    return (
        native,
        dict(
            method="i-t",
            interval=t.interval,
            points=t.count,
            mode=t.mode,
            requestSha256=sha256(native.request).hexdigest(),
            setupSha256=sha256(b"".join(p for p, _ in native.setup)).hexdigest(),
            hardwareVerified=False,
            requiresDeviceRatio=native.request[6:10] != bytes.fromhex("00800000"),
            previewSetpointV=timed_setpoint(native, 1.0),
        ),
        audit,
    )


def channel(native, audit, coeff):
    t = native.timing
    f = audit["operationalPlan"]["fields"]
    return Channel(
        "i-t",
        t.mode,
        t.count,
        10.0,
        coeff["zero"],
        coeff["gain"],
        single(10 * single(0.98)),
        t.interval,
        positive="anodic",
        sensitivity=single(float(f["sens"])),
        divider=t.low + 65536 * t.high,
    )


class Binding:
    """Host-only interface; never instantiated from JS flags or editor rows.

    review() returns independently reviewed electrical bounds. open() owns
    the actual port lease and checks sample connection, firmware and idle
    state; it must close the Link and preserve fault interlock on exit.
    """

    origin = None

    def review(self, row, program):
        raise NotImplementedError

    def open(self, port, *, row, envelope, trace):
        raise NotImplementedError


@dataclass(frozen=True)
class LocalProfile:
    """Explicit host-supplied result of a separately validated sample hookup.

    Not a user editor setting, not a fixture whitelist. Windows must supply
    actual reviewed conditions and evidence before constructing this profile.
    """

    port: str
    connection: str
    evidence: str
    max_current: float
    min_potential: float
    max_potential: float
    startup_tolerance: float

    def __post_init__(self):
        if (
            type(self.port) is not str
            or not self.port.startswith("COM")
            or not self.port[3:].isascii()
            or not self.port[3:].isdigit()
            or type(self.connection) is not str
            or not self.connection.strip()
            or type(self.evidence) is not str
            or not self.evidence.strip()
            or any(
                type(v) not in (int, float) or not isfinite(v)
                for v in (
                    self.max_current,
                    self.min_potential,
                    self.max_potential,
                    self.startup_tolerance,
                )
            )
            or self.max_current <= 0
            or self.startup_tolerance <= 0
            or not self.min_potential < self.max_potential
        ):
            raise ValueError("独立样品设备条件未核对")


class LocalBinding(Binding):
    """Production transport adapter. Deliberately has no default profile."""

    origin = "sample-usb"

    def __init__(self, profile):
        if type(profile) is not LocalProfile:
            raise ValueError("需要独立样品端子和保护条件的核准资料")
        self.profile = profile

    def review(self, row, program):
        p = self.profile
        return dict(
            maxCurrentA=p.max_current,
            minPotentialV=p.min_potential,
            maxPotentialV=p.max_potential,
            connection=p.connection,
            evidence=p.evidence,
            startupToleranceV=p.startup_tolerance,
        )

    def open(self, port, *, row, envelope, trace):
        if port != self.profile.port or self.review(row, None) != envelope:
            raise ValueError("样品接线或已核准本机端口已变化")
        trace["sample_profile"] = asdict(self.profile)
        # Same Windows CP210x selection, idle check, device lease, firmware
        # gate and close tracking as the existing bench transport.
        return _local_link(port, trace=trace)


def available(binding):
    return (
        isinstance(binding, Binding)
        and type(binding) is not Binding
        and (type(binding) is LocalBinding or binding.origin == "sample-transport-replay")
        and type(binding).review is not Binding.review
        and type(binding).open is not Binding.open
    )


def checked(binding, row, program):
    if not available(binding):
        raise ValueError("独立样品连接驱动尚未接入")
    limit = binding.review(row, program)
    if (
        type(limit) is not dict
        or limit.keys()
        != (
            {
                "maxCurrentA",
                "minPotentialV",
                "maxPotentialV",
                "connection",
                "evidence",
                "startupToleranceV",
            }
            if binding.origin == "sample-usb"
            else {"maxCurrentA", "minPotentialV", "maxPotentialV", "connection", "startupToleranceV"}
        )
        or type(limit["connection"]) is not str
        or not limit["connection"]
        or binding.origin == "sample-usb"
        and (type(limit["evidence"]) is not str or not limit["evidence"].strip())
        or any(
            type(limit[k]) not in (int, float) or not isfinite(limit[k])
            for k in ("maxCurrentA", "minPotentialV", "maxPotentialV", "startupToleranceV")
        )
        or limit["maxCurrentA"] <= 0
        or limit["startupToleranceV"] <= 0
        or limit["minPotentialV"] >= limit["maxPotentialV"]
    ):
        raise ValueError("样品端子、量程或保护条件未完整核对")
    raw = compile_operating_plan(row)["operationalPlan"]["fields"]
    if not limit["minPotentialV"] <= float(raw["ei"]) <= limit["maxPotentialV"]:
        raise ValueError("样品设定电位超出独立核准范围")
    if limit["maxCurrentA"] > float(raw["sens"]) * 9.8:
        raise ValueError("所选量程不能验证该电流限值")
    return limit


def execute(binding, port, native, program, audit, envelope, *, trace, ready, received, cancel):
    """Regenerate native program and run the existing Link and collection path."""
    row = audit["inputPlan"]
    if resolve(row) != (native, program, audit) or checked(binding, row, program) != envelope:
        raise ValueError("独立样品驱动、参数或保护条件已变化")
    trace.update(
        source=binding.origin, hardwareVerified=False, envelope=envelope, closed=False, opened=False
    )
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled", received=0))
        return
    if binding.origin == "sample-usb" and device_gate.blocked(port):
        raise IOError(device_gate.BLOCKED)
    with binding.open(port, row=row, envelope=envelope, trace=trace) as link:
        if type(link) is not Link or link.trace is not trace:
            raise ValueError("样品驱动必须返回独立连接的 CHI660 Link")
        fw = trace.get("firmware", {})
        if (fw.get("version"), fw.get("revision")) != ("22.02", "2022-10-11"):
            raise ValueError("样品固件版本或日期不符")
        ratio, rows = link.read_calibration()
        trace.update(ratio=ratio, calibration=link.calibration)
        if link.profile() != 0:
            raise ValueError("样品设备配置与当前 ADC 编码不符")
        trace["opened"] = True
        # The sample plan hashes are for the nominal ratio, not authority to
        # reuse a DAC word from another device. Bind only after calibration.
        native = adc(audit["operationalPlan"], ratio=ratio)
        target = timed_setpoint(native, ratio)
        trace["digital_setpoint_V"] = target
        trace["applied_request_sha256"] = sha256(native.request).hexdigest()
        trace["applied_setup_sha256"] = sha256(b"".join(p for p, _ in native.setup)).hexdigest()
        if not envelope["minPotentialV"] <= target <= envelope["maxPotentialV"]:
            raise ValueError("编码后的电位超出保护窗口，未启用输出")
        coeff = next(r for r in rows if r["channel"] == 1 and r["span"] == 10.0)
        spec = channel(native, audit, coeff)
        series = trace["series"] = dict(
            spec=asdict(spec),
            received=0,
            state="initializing",
            request_hex=native.request.hex(),
            partial_hex="",
        )
        ready(spec)
        setup = native.setup
        if int.from_bytes(setup[16][0][:2], "little") != 34:
            raise ValueError("外接选择位置不一致")
        # Existing 21.02 external ADC insertion, not a sample terminal approval.
        setup = (*setup[:17], (ocpt_run._packet(2), 17), *setup[17:])
        baseline = tuple(
            (ocpt_run._packet(k, *v), 17 if k == 1 else 3)
            for k, v in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,)))
        )
        launched = done = False
        trace["exit_sequence"] = "pending"
        series["state"] = "interrupted"

        def accept(raw, elapsed):
            point = spec.sample(raw, series["received"], 0.0)
            if point.overflow or abs(point.value) >= envelope["maxCurrentA"]:
                series["rejected"] = dict(raw_hex=raw.hex(), elapsed_s=elapsed, value_A=point.value)
                raise IOError("样品电流限值或 ADC 溢出，已停止")
            received(raw, elapsed)

        try:
            for pkt, ms in (*baseline, *setup):
                if cancel():
                    break
                if pkt == CHECK:
                    raw = link.request(pkt, size=4, timeout=0.55)
                    series["startup_raw_hex"] = raw.hex()
                    check = reading(raw, coeff)
                    check.update(
                        target_V=target,
                        tolerance_V=envelope["startupToleranceV"],
                        passed=abs(check["potential_V"] - target) <= envelope["startupToleranceV"],
                    )
                    trace["connection_check"] = check
                    if (
                        not check["passed"]
                        or not envelope["minPotentialV"]
                        <= check["potential_V"]
                        <= envelope["maxPotentialV"]
                    ):
                        raise IOError("样品启动电位核对失败")
                else:
                    link.request(pkt, wait_ms=ms)
            else:
                if not cancel():
                    link.request(native.request, stream=True)
                    launched = True
                    series["state"] = "receiving"
                    done = ocpt_run._collect(link, spec, accept, cancel, retain_rejected=True)
        finally:
            if link.aligned:
                if launched:
                    ocpt_run._stop(link)
                    receipt = trailer.inspect(trace["stop"])
                    if receipt.marker != len(ocpt_run.MARKER):
                        raise IOError("样品停止标记未确认")
                # A valid marker permits the native idle exchange even if
                # residual bytes require a failed/incomplete record.
                for pkt, ms in native.finish:
                    link.request(pkt, wait_ms=ms)
                if launched and receipt.excess:
                    raise IOError("样品停止后仍有异常余码，保留联锁")
                trace["exit_sequence"] = "sent"
        series["state"] = "complete" if done else "cancelled"
    if trace.get("closed") is not True:
        raise IOError("样品连接关闭未确认")
