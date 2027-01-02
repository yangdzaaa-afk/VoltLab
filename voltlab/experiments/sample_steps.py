"""External CA/CC/STEP. Convert a raw operating plan once, independent of its load."""

from fractions import Fraction
from struct import unpack_from

from voltlab.acquisition.checks import chrono, multistep, step_levels

from .bench_impedance import integer, number

METHODS = frozenset(("ca", "cc", "step"))


def _milliseconds(value):
    """Keep sub-millisecond schedules exact without changing legacy integer inputs."""
    us = integer(number(value) * 1_000_000, "阶跃时间 / µs")
    return us // 1000 if us % 1000 == 0 else Fraction(us, 1000)


def settings(row):
    f = row["fields"]
    m = row["tech"].upper()
    start = float(number(f["ei"]) * 1000)
    if m == "STEP":
        if f["electrode"] != "on":
            raise ValueError("660E 单电极 STEP 无独立断开项，旧设置已保留。请先核对工作电极状态")
        rows = str(f["steps"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",").split(",")
        pairs = [tuple(number(v) for v in entry.split(":")) for entry in rows]
        if any(len(pair) != 2 for pair in pairs):
            raise ValueError("STEP 每段均需填写电位和时间")
        return dict(
            method=m,
            start_mv=start,
            levels=[float(v * 1000) for v, _ in pairs],
            durations_ms=[_milliseconds(t) for _, t in pairs],
            sample_ms=_milliseconds(f["dt"]),
            cycles=integer(f["cycles"], "循环次数"),
        )
    if m == "CA":
        if (
            f["aux"] not in ("off", "on")
            or f["pn"] not in ("p", "n")
            or number(f["el"]) >= number(f["eh"])
        ):
            raise ValueError("CA 需要有效的上下限、方向和辅助输入设置")
        low, high = (float(number(f[k]) * 1000) for k in ("el", "eh"))
        first, second = (high, low) if f["pn"] == "p" else (low, high)
    elif m == "CC":
        first, second = float(number(f["ef"]) * 1000), start
    else:
        raise ValueError("仅支持 CA、CC 和 STEP 阶跃")
    return dict(
        method=m,
        start_mv=start,
        first_mv=first,
        second_mv=second,
        hold_ms=_milliseconds(f["pulse"]),
        sample_ms=_milliseconds(f["fast"]),
        segments=integer(f["count"], "阶跃次数"),
    )


def compile_adc(row, code, *, ratio=1.0):
    cfg = settings(row)
    policy = row["fields"].get("durationPolicy", "exact")
    if policy not in ("exact", "native"):
        raise ValueError("阶跃时长处理选项无效")
    options = dict(code=code, ratio=ratio, whole_windows=policy == "native")
    if cfg["method"] == "STEP":
        return multistep.compile_plan(cfg, **options)
    return chrono.compile_plan(cfg, auxiliary=row["fields"].get("aux") == "on", **options)


def start(native, ratio=1.0):
    if native.request[0] in (16, 82):
        return step_levels.startup(native, ratio)
    return (int.from_bytes(native.setup[9][0][4:6], "little") - 32768) / 10000


def describe(native, row, *, ratio=1.0):
    """Decode the actual 16-bit words, including the quantized RHE origin."""
    cfg = settings(row)
    if cfg["method"] == "STEP":
        words = unpack_from("<152H", native.request, 4)
        targets = cfg["levels"]
        levels = words[84 : 84 + len(targets)]
        sizes = words[72 : 72 + len(targets)]
        cycles = words[139]
        segments = len(targets)
    else:
        words = unpack_from("<37H", native.request, 4)
        targets = [cfg["first_mv"], cfg["second_mv"]]
        levels = words[5:7]
        sizes = (words[17],) * 2
        cycles = 1
        segments = words[24]
    if sum(sizes[i % len(sizes)] for i in range(segments)) * cycles != native.timing.count:
        raise ValueError("阶跃起点或时序与主请求不一致")
    durations = cfg["durations_ms"] if cfg["method"] == "STEP" else [cfg["hold_ms"]]
    effective = [sizes[i] * cfg["sample_ms"] for i in range(len(durations))]
    timing = {}
    if effective != durations:
        timing.update(
            requestedDurationsS=[float(t / 1000) for t in durations],
            actualDurationsS=[float(t / 1000) for t in effective],
        )
    return dict(
        control="potential-steps",
        **timing,
        requestedStartV=cfg["start_mv"] / 1000,
        requestedLevelsV=[v / 1000 for v in targets],
        **step_levels.describe(native, levels, ratio),
        samplesPerLevel=list(sizes),
        cycles=cycles,
        segments=segments,
    )


def applied(native, row, ratio, envelope):
    """Use the very same words for electrical checks, display and independent readback."""
    digital = describe(native, row, ratio=ratio)
    if "stepResolutionMV" not in digital:
        return None
    values = (
        start(native, ratio),
        digital["connectedV"],
        digital["initialProgramV"],
        *digital["levelsV"],
    )
    if not all(envelope["minPotentialV"] <= v <= envelope["maxPotentialV"] for v in values):
        raise ValueError("标定后的阶跃电位超出保护窗口，未启用输出")
    return {k: digital[k] for k in ("stepResolutionMV", "connectedV", "initialProgramV", "levelsV")}


def positions(program):
    levels, sizes = program["levelsV"], program["samplesPerLevel"]
    for cycle in range(1, program["cycles"] + 1):
        for i in range(program["segments"]):
            slot = i % len(levels)
            yield from ((cycle, i + 1, levels[slot]),) * sizes[slot]
