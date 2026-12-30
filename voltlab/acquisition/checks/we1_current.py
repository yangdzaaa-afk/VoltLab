"""Finite mode-4 current programs on the original passive WE1 fixture."""

from ..decoders.adc import single
from . import chronopotentiometry, current_ramp, galvanostatic, we1_cp

METHODS = ("CP", "ISTEP", "CPCR")
COMMON = {"low_uv", "high_uv", "sample_us"}
CP = COMMON | {"cath_na", "an_na", "cath_us", "an_us", "shared"}
# The passive network's documented DC check is 1 mA through a nominal
# 1.1 kohm. Leave voltage headroom for the measured response.
MAX_NA = 1_000_000
MAX_UV = 1_250_000
MAX_POINTS = 4000


def validate(profile, levels):
    lo, hi = profile["low_uv"], profile["high_uv"]
    if not -MAX_UV <= lo < 0 < hi <= MAX_UV:
        raise ValueError("WE1 电位保护窗须含零，限 ±1.25 V 以内")
    if not levels or not any(levels) or max(map(abs, levels)) > MAX_NA:
        raise ValueError("WE1 设定电流须在 ±1 mA 内且不全为零")
    # nA × 1100 ohm = 1.1 microvolt per nA, compare without rounding.
    if any(not lo * 10 < i * 11 < hi * 10 for i in levels):
        raise ValueError("按 WE1 名义 1.1 kΩ 计算的稳态电位超出所设保护窗")
    return dict(low=lo / 1e6, high=hi / 1e6)


def build(method, profile, *, reverse, segments=2):
    if (
        type(profile) is not dict
        or not COMMON <= profile.keys()
        or any(type(v) is not int for v in profile.values())
        or type(reverse) is not bool
        or type(segments) is not int
    ):
        raise ValueError("WE1 恒流配置格式无效")
    dt = profile["sample_us"]
    if not 2000 <= dt <= 1_000_000:
        raise ValueError("WE1 恒流记录间隔支持 2 ms 至 1 s")
    if method == "CPCR" and profile.keys() == COMMON | {"start_na", "end_na", "rate_na_s"}:
        a, b, rate = profile["start_na"], profile["end_na"], profile["rate_na_s"]
        limits = validate(profile, [a, b])
        if reverse != (b < a) or not 1 <= rate <= 100_000_000:
            raise ValueError("斜坡方向与电流速率不符")
        p = current_ramp.ramp(a / 1e6, b / 1e6, rate / 1e6, dt, anodic=False, **limits)
    elif method == "ISTEP" and {"steps", "cycles", "shared"} <= profile.keys():
        n = profile["steps"]
        if (
            not 1 <= n <= 12
            or profile["shared"] not in (0, 1)
            or profile.keys()
            != (
                COMMON
                | {"steps", "cycles", "shared"}
                | {f"{field}{i}" for field in ("na", "us") for i in range(n)}
            )
        ):
            raise ValueError("多电流阶跃须明确 1–12 段和量程")
        levels = [profile[f"na{i}"] for i in range(n)]
        limits = validate(profile, levels)
        times = [profile[f"us{i}"] for i in range(n)]
        if reverse != (levels[0] < 0) or any(t < dt or t % dt for t in times):
            raise ValueError("阶跃时长须覆盖整数个采样周期，首段极性须一致")
        rows = [(i / 1e6, t / 1000) for i, t in zip(levels, times, strict=True)]
        p = galvanostatic.sequence(rows, dt, profile["cycles"], shared=bool(profile["shared"]), **limits)
        if [s.count for s in p.steps] != [t // dt for t in times]:
            raise ValueError("阶跃时钟会改变每段点数，请调整采样间隔")
    elif method == "CP" and profile.keys() - {"potential"} in (CP, CP | {"low_hold_us", "high_hold_us"}):
        a, b = profile["cath_na"], profile["an_na"]
        ct, at = profile["cath_us"], profile["an_us"]
        potential = "potential" in profile
        if potential:
            # Reachable switching thresholds, distinct from immutable fixture
            # protection. Check both steady-state extremes against the latter.
            guard = we1_cp.GUARD_UV
            validate(dict(profile, low_uv=-guard, high_uv=guard), [-a, b])
            lo, hi = profile["low_uv"], profile["high_uv"]
            if profile["potential"] != 1 or not 0 < -lo * 10 < 11 * a or not 0 < hi * 10 < 11 * b:
                raise ValueError("CP 换向电位须在原 WE1 两个方向各自可达的稳态电位以内")
            limits = dict(low=lo / 1e6, high=hi / 1e6)
        else:
            limits = validate(profile, [-a, b])
        if (
            min(a, b) <= 0
            or profile["shared"] not in (0, 1)
            or not 1 <= segments <= MAX_POINTS
            or any(t < 2 * dt or t % dt for t in (ct, at))
        ):
            raise ValueError("CP 须明确正负电流与量程，每段至少两个整采样周期")
        low = profile.get("low_hold_us", 0)
        high = profile.get("high_hold_us", 0)
        if "low_hold_us" in profile:
            # Bound even a polarity reversal across the 100 ohm branch
            # using the largest preceding charge on the parallel RC.
            limit = we1_cp.GUARD_UV if potential else max(abs(profile["low_uv"]), abs(profile["high_uv"]))
            if (
                not (low or high)
                or any(t and (t < 2 * dt or t % dt) for t in (low, high))
                or limit + max(limit, a, b) > 100_000
            ):
                raise ValueError("WE1 电位保持段需完整采样窗，换向瞬态按 100 Ω 限制在 1 mA 内")
        p = chronopotentiometry.cp(
            a / 1e6,
            -b / 1e6,
            ct / 1e6,
            at / 1e6,
            segments,
            dt,
            first="a" if reverse else "c",
            low_hold=low / 1e6,
            high_hold=high / 1e6,
            timed=not potential,
            shared=bool(profile["shared"]),
            **limits,
        )
        if (low or high) and not p.current_count:
            raise ValueError("所选起始方向及段数未包含保持段")
        if p.counts != (ct // dt, at // dt, low // dt, high // dt):
            raise ValueError("CP 时序与段点数不符")
    else:
        raise ValueError("恒流计划含无效参数")
    if (
        not 2 <= p.timing.count <= MAX_POINTS
        or p.timing.interval != single(dt / 1e6)
        or p.timing.mode != 4
    ):
        raise ValueError("WE1 恒流计划须为 2–4000 点，使用原间隔和四字节电位帧")
    return p
