"""Ordinary potential-controlled electrolysis. Neither stage has a firmware point count."""

from dataclasses import dataclass
from hashlib import sha256

from voltlab.acquisition.checks import be_history, electrolysis
from voltlab.acquisition.checks.native_adc import timed_setpoint
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt_run import _packet

from .bench_impedance import number
from .methods import sensitivity_code

HIGH_GAIN_NOTE = (
    "BE 固定档 10–12 的附加增益控制字不同，但原厂 21.02 对预电解和主段均按第 9 档换算。"
    "ADC 标定不能确认附加增益，仅可预览。自动档按每次返回的量程码换算"
)

# Receiver capacity per stage, independent of storage grouping or a verification load.
MAX_WORDS = be_history.MAX_WORDS


@dataclass(frozen=True)
class Stages:
    main: electrolysis.Electrolysis
    pre: electrolysis.Electrolysis | None


def compile_stages(fields, ratio, *, budget=2):
    seconds = float(fields["preTime"])
    before = be_history.pre_count(seconds)
    if seconds and not before:
        raise ValueError("该时长会使原厂跳过预电解，请延长或设为 0")
    automatic = fields.get("auto", "off") == "on"
    code = sensitivity_code(number(fields.get("sens", "1e-4")))
    main = electrolysis.program(
        float(fields["ei"]),
        float(fields["dt"]),
        budget,
        ratio=ratio,
        automatic=automatic,
        after_pre=bool(before),
        code=electrolysis.RANGE if automatic else code,
    )
    pre = electrolysis.pre_stage(main, float(fields["pre"]), before, ratio) if before else None
    return Stages(main, pre)


def requested_clock(fields):
    return be_history.clock(float(fields["dt"]), automatic=fields.get("auto", "off") == "on")


def startup(stages, ratio):
    """Startup uses the main bias, even if the first measurement is the pre-stage."""
    from voltlab.acquisition.checks.dac import scale

    packets = stages.main.setup
    coarse = int.from_bytes(packets[9][0][4:], "little")
    high = int.from_bytes(packets[10][0][4:], "little")
    if packets[9][0] != _packet(3, coarse) or packets[10][0] != _packet(4, high):
        raise ValueError("BE 启动检查电位无法还原")
    return (coarse - 32768) * 0.0001 + (high - 32768) * (10 * scale(ratio) / 32767)


def resolve(audit):
    f = audit["operationalPlan"]["fields"]
    timing = requested_clock(f)
    ratio = single(float(f["ratio"]))
    charge = single(float(f["charge"])) if str(f["charge"]).strip() else None
    seconds = float(f["beRunTime"]) if str(f.get("beRunTime", "")).strip() else None
    if not ratio and not charge and seconds is None:
        raise ValueError("电解需要运行时间、正的电流比或电量作为截止条件")
    # All actual intervals below 100 ms comprise full 10 ms conversions.
    spacing = timing.group / 100 if timing.width == 3 else float(f["dt"])
    guard = float(f["beGuard"]) if str(f["beGuard"]).strip() else None
    maximum = MAX_WORDS // timing.group
    timed = {}
    if seconds is not None:
        windows = be_history.run_windows(timing, seconds)
        if windows is None:
            raise ValueError("BE 原厂单精度时钟在目标时间前停止递增，继续转换也无法到时，未更改间隔")
        timed = dict(timeLimitS=seconds, timeLimitPoints=windows)
        default = max(2, windows)  # A first-window hit retains raw data but cannot form a curve.
    else:
        # Blank new fields are also inserted on editing an old plan. Keep the
        # previous implicit guard unless a time or guard is explicitly set.
        default = min(5_000_000 // timing.group, int(500_000 / spacing + 1e-8))
    points = round(guard / spacing) if guard else default
    if not 2 <= points <= maximum:
        raise ValueError(f"BE 主段保护时长需容纳 2 至 {maximum} 个完整记录窗")
    if guard and abs(guard - points * spacing) > 1e-8:
        raise ValueError(f"请按实际记录间隔 {spacing:g} s 的整数倍填写保护时长")
    stages = compile_stages(f, 1.0, budget=points * timing.group)
    main, pre = stages.main, stages.pre
    if not main.automatic and main.range_code > 9:
        raise ValueError(HIGH_GAIN_NOTE)
    before = pre.count if pre else 0
    target = float(f["ei"])
    initial = float(f["pre"]) if before else None
    return (
        stages,
        dict(
            method="BE",
            control="electrolysis",
            mode=timing.width,
            automatic=main.automatic,
            **(
                dict(fixedRangeCode=main.range_code, fixedSensitivityAV=10.0**-main.range_code)
                if "sens" in f and not main.automatic
                else {}
            ),
            interval=spacing,
            requestedInterval=float(f["dt"]),
            group=timing.group,
            conversionInterval=timing.interval,
            points=points + before,
            guardPoints=points,
            guardSeconds=points * spacing,
            guardExplicit=bool(guard),
            **timed,
            chargeLimitC=charge,
            ratioPercent=ratio,
            mainV=target,
            preV=initial,
            prePoints=before,
            preInterval=be_history.PRE.interval,
            preSeconds=float(f["preTime"]),
            channels=2 if pre else 1,
            previewSetpointV=startup(stages, 1.0),
            requiresDeviceRatio=True,
            setupSha256=sha256(b"".join(p for p, _ in (pre or main).setup)).hexdigest(),
            hardwareVerified=False,
        ),
        audit,
    )


def checked(program, envelope, *, calibrated=None, ratio=1.0):
    stages = (calibrated.main, calibrated.pre) if calibrated else ()
    if any(stage.automatic != program["automatic"] for stage in stages if stage):
        raise ValueError("BE 量程模式与核准条件不符")
    if not program["automatic"]:
        code = program.get("fixedRangeCode", electrolysis.RANGE)
        if (
            type(code) is not int
            or code not in range(1, 10)
            or any(stage.range_code != code for stage in stages if stage)
        ):
            raise ValueError("BE 固定量程与核准的电流档位不符")
        # Slot 27 alone cannot distinguish fixed 9, 10 and 11. Check the
        # extra gain switches in the setup actually used before connection.
        if calibrated:
            setup = (calibrated.pre or calibrated.main).setup
            if (
                len(setup) < 4
                or setup[2][0] != _packet(0, code)
                or setup[3][0] != _packet(8, 0, 0, 0)
                or any(stage.request[18:22] != bytes((code, 0, 0, 0)) for stage in stages if stage)
            ):
                raise ValueError("BE 固定档位或附加增益指令与核准条件不符")
        sense = 10.0**-code
        if ("fixedRangeCode" in program) != ("fixedSensitivityAV" in program) or program.get(
            "fixedSensitivityAV", sense
        ) != sense:
            raise ValueError("BE 固定灵敏度与核准的电流档位不符")
        if envelope["maxCurrentA"] > 9.8 * sense:
            raise ValueError(f"BE 固定档 {sense:g} A/V 不能核验该电流限值，请检查保护条件或选自动档")
    targets = [program["mainV"]]
    if program["prePoints"]:
        targets.append(program["preV"])
    if calibrated:
        targets.extend((startup(calibrated, ratio), timed_setpoint(calibrated.main, ratio)))
        if calibrated.pre:
            targets.append(timed_setpoint(calibrated.pre, ratio))
    else:
        targets.append(program["previewSetpointV"])
    lo, hi = envelope["minPotentialV"], envelope["maxPotentialV"]
    if any(not lo - 1e-12 <= v <= hi + 1e-12 for v in targets):
        raise ValueError("BE 启动、预电解或主段电位超出样品核准范围")
    return envelope
