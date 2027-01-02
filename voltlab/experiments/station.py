"""Offline potential programs. No serial I/O. SI except where units are explicit."""

from voltlab.data.reference import TABLES, reference, shifted, value
from voltlab.experiments.methods import METHODS


def reference_offset(row):
    """Return a known offset, or None for an explicitly raw incomplete plan.

    Unknown offset is not the same as a measured zero offset. Never infer one
    from partial metadata, and never reinterpret RHE setpoints as raw.
    """
    basis = row.get("basis")
    ref = row.get("ref")
    if basis not in ("raw", "rhe"):
        raise ValueError("未知电位标度")
    if ref is None:
        ref = {}
    if not isinstance(ref, dict):
        raise ValueError("请核对参比条件")
    kind = ref.get("kind")
    if kind not in (None, "", "total", "she", *TABLES):
        raise ValueError("未知参比类型")
    required = (
        ("offset",) if kind == "total" else ("temp", "ph", "offset") if kind == "she" else ("temp", "ph")
    )
    missing = not kind
    if kind:
        limits = {
            "offset": (-10, 10),
            "temp": (0, 60) if kind in TABLES else (-273.14, 500),
            "ph": (-5, 20),
        }
        # Missing metadata permits an explicitly raw plan. Present but
        # invalid metadata is different: don't hide a typo behind another
        # missing field or accept True as an offset of 1 V.
        for key in required:
            entered = ref.get(key)
            if entered is None or not str(entered).strip():
                missing = True
                continue
            if isinstance(entered, bool):
                raise ValueError(f"参比条件 {key} 需要有效数字")
            try:
                value(ref, key, *limits[key])
            except OverflowError:
                raise ValueError(f"参比条件 {key} 需要有限数字") from None
    if missing:
        if basis == "raw":
            return None
        raise ValueError("RHE 输入需要完整参比换算条件；请补齐或明确改用原始参比输入")
    return reference(ref)


def program(row, summary=False):
    """Ideal setpoints only. There is no device traffic in this module."""
    from voltlab.experiments.profiles import Profile

    if (
        not isinstance(row, dict)
        or not isinstance(row.get("fields"), dict)
        or row.get("tech") not in METHODS
    ):
        raise ValueError("请检查方法和参数表")
    if row.get("basis") not in ("raw", "rhe"):
        raise ValueError("未知电位标度")
    data = Profile(row, reference_offset(row), summary).render()
    if row["tech"] == "it":
        from voltlab.experiments.long_it_evidence import audit

        native = audit(row, rebase(row, "raw"), data["samples"])
        if native is not None:
            data["nativeLongItAudit"] = native
    if row.get("macro"):
        m = row["macro"]
        data["notes"].insert(0, f"宏 {m['file']} · 第 {m['line']} 行 · 仅导入条件")
        data["notes"].extend(m.get("notes", []))
        if m.get("assumed"):
            from voltlab.experiments.methods import FIELDS

            keys = "、".join(FIELDS[k][0].split(" /")[0] for k in m["assumed"] if k in FIELDS)
            data["warnings"].append("原宏未指定，需核对" + keys)
        if m.get("unmapped"):
            data["warnings"].append("未映射的命令 " + ", ".join(m["unmapped"]))
    if row.get("legacyFields") is not None:
        data["warnings"].insert(0, "旧版方案包含简化参数，已保留旧值供核对，请先复核补充项")
    return data


def rebase(row, target):
    """Change just the input scale, preserving physical setpoints and increments."""
    from voltlab.experiments.methods import VOLTAGES
    from voltlab.experiments.profiles import steps

    if row.get("basis") not in ("raw", "rhe") or target not in ("raw", "rhe"):
        raise ValueError("未知电位标度")
    data = dict(row["fields"])
    if target == row["basis"]:
        return data
    # A changed input scale is a conversion, never a silent relabelling.
    shift = reference_offset(dict(row, basis="rhe")) * (-1 if target == "raw" else 1)

    def converted(a):
        return shifted(a, shift)

    for key in METHODS[row["tech"]][1]:
        if key in VOLTAGES and str(data.get(key, "")).strip():
            data[key] = converted(data[key])
        if key in ("steps", "sequence"):
            simple = key == "steps"
            rows = steps(data[key], 2 if simple else 5, 12 if simple else 6)
            columns = (0,) if simple else (0, 1, 3)
            data[key] = ",".join(
                ":".join(converted(v) if i in columns else format(v, ".14g") for i, v in enumerate(r))
                for r in rows
            )
    return data


def upgrade_plan(row):
    """Retain original simplified inputs and make changed fields reviewable."""
    from voltlab.experiments.methods import FIELDS

    if (
        not isinstance(row, dict)
        or not isinstance(row.get("fields"), dict)
        or row.get("tech") not in METHODS
    ):
        raise ValueError("无法识别方案结构")
    k = row["tech"]
    old = row["fields"]
    keys = METHODS[k][1]
    if row.get("version", 0) >= 2:
        if k in ("cp", "istep") and "controlRange" not in old:
            return dict(row, fields=dict(old, controlRange=FIELDS["controlRange"][1]))
        if k == "hmv" and "cycles" not in old:
            return dict(row, fields=dict(old, cycles="1"), legacyFields=old)
        return row
    fields = {key: old.get(key, FIELDS[key][1]) for key in keys}
    if k in ("ca", "cc") and "duration" in old:
        fields.update(count="1", pulse=old["duration"], fast=old["dt"])
        if k == "ca":
            start, stop = map(float, (old["ei"], old["ef"]))
            fields.update(el=min(start, stop), eh=max(start, stop), pn="p" if start < stop else "n")
    if k == "impt" and "dt" in old:
        fields.update(zdt=str(max(1.0, float(old["dt"]))))
    if k == "tafel" and "v" in old:
        fields.update(slow=str(min(10.0, float(old["v"]))))
    if k == "cp" and "duration" in old:
        fields.update(cathTime=old["duration"])
    if k == "cpcr" and "duration" in old:
        fields.update(rate=abs(float(old["current"]) - float(old["final"])) / float(old["duration"]))
    if k == "ssf" and "steps" in old:
        from voltlab.experiments.profiles import steps

        parts = steps(old["steps"], 2, 6)
        fields.update(
            sequence=",".join(
                f"{old['ei']}:{old['ef'] if not i else old['ei']}:{old['v']}:{v}:{t}"
                for i, (v, t) in enumerate(parts)
            )
        )
    return dict(row, version=2, legacyFields=old, fields=fields)


def delay_before(row):
    # Up to 50,000 expanded macro commands of at most 32,000 seconds.
    seconds = row.get("delayBeforeS", 0)
    if type(seconds) is not int or not 0 <= seconds <= 50_000 * 32_000:
        raise ValueError("序列延时须为有效的非负整数秒")
    return seconds


def wait_before(row):
    """Optional human instruction before an offline trial, never a command."""
    instruction = row.get("waitBefore", "")
    if (
        not isinstance(instruction, str)
        or len(instruction) > 160
        or any(ord(c) < 32 for c in instruction)
    ):
        raise ValueError("人工等待说明须为不超过 160 个字的单行文本")
    return instruction.strip()


def validate(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("请选择 1 到 500 项实验")
    summaries = []
    for row in rows:
        if not isinstance(row, dict) or "fields" not in row:
            raise ValueError("旧版模板没有参比信息，请重新设置电位")
        if not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ValueError("请填写实验名称")
        if str(row.get("area", "")).strip() and value(row, "area") <= 0:
            raise ValueError("请填写正的电极面积")
        waiting = wait_before(row)
        data = program(row, summary=True)
        summary = {k: data[k] for k in ("values", "shift", "note", "duration", "warnings", "samples")}
        for key in ("stopCondition", "nativeLongItAudit"):
            if key in data:
                summary[key] = data[key]
        if seconds := delay_before(row):
            summary["delayBeforeS"] = seconds
            summary["note"] = f"运行前延时 {seconds} s · " + summary["note"]
        if waiting:
            summary["waitBefore"] = waiting
        summaries.append(summary)
    return summaries


def resolve_drive(row):
    """Re-use the exact waveform validation and conversion, including reference offset."""
    from dataclasses import replace

    from .profiles import Profile

    if (
        not isinstance(row, dict)
        or row.get("tech") not in ("istep", "cpcr")
        or row.get("basis") not in ("rhe", "raw")
        or not isinstance(row.get("fields"), dict)
    ):
        raise ValueError("请先填写多电流阶跃或电流斜坡方案")
    form = Profile(row, reference_offset(row), True)
    form.render()
    if not form.current_plan:
        raise ValueError("无法按当前条件试读。" + "。".join(form.warnings))
    # The limits in the offline word model are binary32. Keep full entry
    # precision for the independent receiver and for reversible RHE conversion.
    return replace(form.current_plan, low=form.potentials["el"][1], high=form.potentials["eh"][1])


def resolve_modulation(row):
    """Use the same validated sweep and reference as the preview."""
    from .profiles import Profile

    if (
        not isinstance(row, dict)
        or row.get("tech") not in ("ftacv", "hmv")
        or row.get("basis") not in ("rhe", "raw")
        or not isinstance(row.get("fields"), dict)
    ):
        raise ValueError("请先填写 FTACV 或 HMV 方案")
    form = Profile(row, reference_offset(row), True)
    form.render()
    return form.signal_plan


def resolve_stages(row):
    """Reuse the validated program, including skipped slots and the reference conversion."""
    from voltlab.data.potential_program import parse

    from .profiles import Profile

    if (
        not isinstance(row, dict)
        or row.get("tech") not in ("ca", "cc", "step", "ssf")
        or row.get("basis") not in ("raw", "rhe")
        or not isinstance(row.get("fields"), dict)
    ):
        raise ValueError("请先填写计时电流、计时电量、多电位阶跃或扫描与阶跃参数")
    form = Profile(row, reference_offset(row), True)
    form.render()
    if form.tech == "step" and not form.is_on("electrode"):
        raise ValueError("工作电极 1 设为断开。要试读阶跃电流，请先把方案中的工作电极 1 设为接通")
    method = form.tech.upper()
    description = dict(
        initial=form.potentials["ei"][1],
        quiet=form.quiet,
        cycles=form.num("cycles", 1, 10000, True) if form.tech == "step" else 1,
        rows=form.stage_rows,
    )
    plan = parse(method, description)
    if plan.count != form.samples:
        raise ValueError("分段点数和波形预览不一致，请核对采样周期")
    return plan, description, form.num("sens")


def resolve_phases(row):
    """Use the same current schedule and unshifted electrode limits as the editor."""
    from .profiles import Profile, intervals

    if (
        not isinstance(row, dict)
        or row.get("tech") not in ("cp", "psa")
        or row.get("basis") not in ("rhe", "raw")
        or not isinstance(row.get("fields"), dict)
    ):
        raise ValueError("请先填写计时电位或电位溶出参数")
    form = Profile(row, reference_offset(row), True)
    form.render()
    plan = form.current_plan
    if not plan:
        raise ValueError("无法按当前条件试读。" + "。".join(form.warnings))
    n = plan.voltage_count if form.tech == "cp" else intervals(form.num("duration"), plan.sample_us / 1e6)
    return plan, n


def resolve_timed(row):
    """Resolve timed acquisition inputs once in reference potential, volts and seconds."""
    from .profiles import Profile

    if (
        not isinstance(row, dict)
        or row.get("tech") not in ("it", "be", "ocp", "ecn")
        or row.get("basis") not in ("raw", "rhe")
        or not isinstance(row.get("fields"), dict)
    ):
        raise ValueError("请先填写恒电位、电解、开路或电化学噪声方案")
    form = Profile(row, reference_offset(row), True)
    form.render()
    # Use the very same potential text as the raw-scale editor. Otherwise
    # sub-nanovolt rounding on a scale switch changes synthetic ADC low bits.
    raw = rebase(row, "raw")
    settings = dict(interval=form.num("dt"), duration=form.num("duration"))
    if form.tech == "be":
        return dict(
            **settings,
            level=float(raw["ei"]),
            pre_level=float(raw["pre"]),
            pre_time=form.num("preTime", 0),
            ratio=form.num("ratio", 0, 100),
            **(dict(run_time=form.num("beRunTime")) if str(form.d.get("beRunTime", "")).strip() else {}),
        )
    settings.update(points=form.samples, quiet=form.quiet)
    if form.tech == "ocp":
        settings["interval"] = form.ocp_interval
        return dict(**settings, low=float(raw["el"]), high=float(raw["eh"]))
    if form.tech == "it":
        return dict(**settings, level=float(raw["ei"]), sensitivity=form.num("sens"))
    return dict(
        **settings, sensitivity=form.num("sens"), signal=form.d["signal"], gain=int(form.d["gain"])
    )


def resolve_trial(row, methods):
    """Return validated reference-scale fields shared by local acquisition trials."""
    from .current_units import current_rebase
    from .methods import OPTIONS

    if not isinstance(row, dict) or row.get("tech") not in methods:
        raise ValueError("请选择与试读类型相符的实验方法")
    plan = program(row, summary=True)
    raw = current_rebase(dict(row, fields=rebase(row, "raw")), "absolute")
    from voltlab.data import impedance_bands as bands

    fields = {
        key: bands.sensitivity_values(raw[key])
        if row["tech"] == "eis" and key == "sens" and ("," in str(raw[key]) or "，" in str(raw[key]))
        else bands.parse(key, raw[key])
        if key in bands.WIDTHS
        else raw[key]
        if key in OPTIONS
        else float(raw[key])
        for key in METHODS[row["tech"]][1]
        if str(raw.get(key, "")).strip()
    }
    return fields, plan["samples"]
