"""Map the form into the checked, port-free 660E timing and range models.

These are predictions for the supported profile. Never turn the resulting
words into a live request here. The returned values are for the chart only.
"""

import math

from voltlab.acquisition.checks.chronopotentiometry import cp
from voltlab.acquisition.checks.current_ramp import ramp
from voltlab.acquisition.checks.galvanostatic import sequence
from voltlab.acquisition.checks.stripping import psa
from voltlab.acquisition.decoders.adc import single


def interval_factor(requested, actual):
    """The host can only double the original binary32 interval."""
    first = single(float(requested))
    factor = int(actual / first)
    if factor < 1 or factor & (factor - 1) or actual != first * factor:
        raise ValueError("采样时钟与原厂倍增规则不符")
    return factor


def interval_label(us):
    if us < 1000:
        return f"{us} µs"
    return f"{us / 1000:.6g} ms" if us < 1000000 else f"{us / 1e6:.9g} s"


def _settings(form, us, rows):
    raw = {k: v[1] for k, v in form.potentials.items()}
    d = form.d
    if form.tech == "psa":
        return psa(raw["ei"], raw["ef"], form.current("current"), form.num("deposit", 0), form.quiet, us)
    limits = dict(low=raw["el"], high=raw["eh"])
    if form.tech == "cpcr":
        return ramp(form.current("current"), form.current("final"), form.num("rate"), us, **limits)
    limits["shared"] = d["controlRange"] == "shared"
    if form.tech == "istep":
        return sequence(
            [(ma, t * 1000) for ma, t in rows],
            us,
            form.num("cycles", 1, 10000, True),
            legacy=form.legacy_clock,
            **limits,
        )
    return cp(
        form.current("current"),
        form.current("anodic"),
        form.num("cathTime"),
        form.num("anTime"),
        form.num("segments", 1, 1e6, True),
        us,
        first=d["initial"],
        low_hold=form.num("lowT", 0),
        high_hold=form.num("highT", 0),
        timed=d["switch"] == "time",
        auxiliary=form.is_on("aux"),
        control_current=d["aux"] == "current",
        **limits,
    )


def assessed_clock(form, dt, rows=None):
    """Return checked plan + effective seconds, or explicitly mark an estimate."""
    us = round(dt * 1e6)
    try:
        if not math.isclose(dt * 1e6, us, rel_tol=0, abs_tol=1e-6):
            raise ValueError("记录间隔请用整微秒")
        plan = _settings(form, us, rows)
    except ValueError as exc:
        form.warnings.append(f"仅显示设定值。{exc}")
        form.recording.append(("时序", "尚未核对"))
        return None, dt
    actual = (
        round(plan.timing.interval * 1e6)
        if form.tech == "psa"
        else us * interval_factor(dt, plan.timing.interval)
    )
    if actual != us:
        form.warnings.append(
            f"按点数上限，记录间隔由 {interval_label(us)} 延长至 {interval_label(actual)}"
        )
        if form.tech != "psa":
            policy = "按原厂倍增" if form.d["clockPolicy"] == "native" else "保持输入间隔，需调整后采集"
            form.recording.append(("采样间隔策略", policy))
    form.recording.append(("预计间隔", interval_label(actual)))
    if form.tech in ("istep", "cp"):
        forced = form.tech == "cp" and not plan.shared and plan.primary_mode <= 2
        if forced:
            form.warnings.append("当前采样速度只支持共用量程。请延长记录间隔后再分段切换")
        fixed = plan.shared or forced
        form.recording.append(("电流量程", "共用" if fixed else "分段切换"))
    if form.tech == "istep":
        skipped = [str(s.number) for s in plan.steps if s.ms and not s.count]
        if skipped:
            form.warnings.append("第 " + "、".join(skipped) + " 步不足 1 ms 或一个完整采样周期，已跳过")
        changes = [
            str(s.number) for s in plan.steps if s.count and abs(s.ms * 1000 - s.count * actual) > 1e-5
        ]
        if changes:
            form.warnings.append("第 " + "、".join(changes) + " 步时长已按采样周期取整")
        zeros = [str(s.number) for s in plan.steps if s.count and s.ma and s.output == 32768]
        if zeros:
            form.warnings.append(
                "第 " + "、".join(zeros) + " 步电流低于当前量程的输出分辨率，可能变成零电流"
            )
        form.recording.append(("记录信号", "逐点电位"))
    elif form.tech == "cp":
        used = [i for i in range(2) if plan.segments > 1 or (i == 0) == (plan.first == "c")]
        if any(
            abs(plan.times[j] * 1e6 - actual * plan.counts[j]) > 1e-5 for i in used for j in (i, i + 2)
        ):
            form.warnings.append("恒流或保持时长已按实际采样周期取整，请核对时序")
        if any(plan.outputs[i] == 32768 and (plan.cathodic, plan.anodic)[i] for i in used):
            form.warnings.append("有非零设定低于当前量程的输出分辨率，可能变成零电流")
        form.recording.append(
            ("恒流段", f"电位 · {plan.voltage_count:,} 点" if plan.timed else "记录电位")
        )
        if plan.current_count:
            form.recording.append(
                ("限位保持", f"电流 · {plan.current_count:,} 点" if plan.timed else "记录电流")
            )
        if plan.control_current:
            form.recording.append(("控制电流监视", "与电位同步 · 原厂标度 A，和设定电流分列"))
        elif form.is_on("aux"):
            form.recording.append(("辅助电压", "与电位同步 · 独立标定，不做参比换算"))
    elif form.tech == "psa":
        if plan.depositing:
            form.recording.append(("沉积", "按读数时刻记录电流"))
        form.recording.append(("溶出", "电位至终点"))
        if plan.ma and plan.drive == 32768:
            form.warnings.append("溶出电流低于当前量程的输出分辨率，可能变成零电流")
    else:
        form.recording.append(("记录信号", "电位 · 含有效末点"))
    return plan, actual / 1e6
