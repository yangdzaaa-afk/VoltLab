"""CHI 21.02 two-column exchange for verified VoltLab sample acquisitions."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from struct import pack

from voltlab.formats import vendor_direct as direct


def _number(value, divisor=1, *, note=False):
    # 0x4719D7 onwards: the parameter reader converts the first ten
    # characters to binary32. Keep exact text even for long RHE offsets.
    number = Decimal(str(value)) / divisor
    if not number.is_finite():
        raise ValueError("CHI TXT 需要有限的采集参数")
    fixed = format(number.normalize(), "f")
    if note or len(fixed) <= 10:
        return fixed
    compact = fixed.replace("0.", ".", 1) if fixed.startswith(("0.", "-0.")) else fixed
    scientific = format(number.normalize(), "e").replace("e+", "e")
    if len(scientific) <= 10:
        return scientific
    for token in (fixed, compact):
        if pack("<f", float(token[:10])) == pack("<f", float(number)):
            return token
    raise ValueError("原厂仅读取参数的前 10 个字符，当前精度下会改变设定值")


# 21.02 initially stores 256000 at 0xD91544. Startup at 0x4A2DA4
# selects 2^18 ... 2^24. 0x465413 allocates each float array from that
# setting. 0x4760B9 writes X by row, 0x4769AE advances until EOF.
def capacity(points):
    if not 1 <= points <= 2**24:
        raise ValueError("CHI 21.02 单条曲线需要 1 至 16777216 个点")
    return max(2**18, 1 << (points - 1).bit_length())


@dataclass(frozen=True)
class USB(direct.Original):
    warning_en: str = ""


def original(method, fields, x, y, *, program, stopped, manual, operator, charge_end):
    count = len(x)
    planned = program["points"]
    needed = capacity(count)
    notes = [
        "Stopped" if stopped else "Charge cutoff" if charge_end else "Complete",
        f"{count}/{planned} points",
    ]
    zh = ["来源为 VoltLab 样品 USB。首行是 TXT 生成时间，记录未提供采集日期。"]
    en = ["VoltLab sample USB. The first line gives TXT export time only. Acquisition date unavailable."]
    if count > 256000:
        zh.append(f"导入前请确认原厂单曲线容量至少为 {needed:,} 点，容量不足时勿导入。")
        en.append(f"Before import verify that CHI has room for at least {needed:,} points per curve.")
        notes.append(f"CHI capacity >= {needed}")
    if stopped or charge_end:
        zh.append(
            ("已停止" if stopped else "电量截止")
            + f"，实收 {count} 点，计划 {planned} 点。参数保留原计划，未补点。"
        )
        en.append(
            f"{notes[0]}. {count} of {planned} points recorded. Original plan retained without padding."
        )
    if count == 1:
        zh.append("仅一个点，VoltLab 常规 TXT 曲线重开需要至少两点。")
        en.append("One point only. VoltLab TXT curve import requires at least two.")
    if manual:
        notes.append("Manual reversal; inferred E")
        zh.append("手动反扫电位由指令和接收队列推算。TXT 不含反扫事件。")
        en.append("Potential inferred from manual reversal and queue. Turn events omitted.")
    if program.get("auxiliaryVoltage"):
        notes.append("Aux omitted")
        zh.append("仅导出主电流，辅助电压保留在 VLT。")
        en.append("Primary current only. Auxiliary voltage remains in the VLT.")
    if program.get("openCircuitCenter"):
        notes.append("OCP centered")
        zh.append("使用本次开路居中后的扫描起止电位。")
        en.append("Scan limits reflect the measured OCP center.")
    if str(fields.get("endE") or "").strip():
        notes.append("End E (V): " + _number(fields["endE"], note=True))
        zh.append("另设终点电位仅在备注中标明。")
        en.append("Custom end potential in Note only.")
    if program["chargeLimitC"] is not None:
        notes.append("Charge limit (C): " + _number(fields["charge"], note=True))
        zh.append("电量限值仅在备注中标明。")
        en.append("Charge limit in Note only.")
    if operator:
        notes.append("Live stop rule edited")
        zh.append("运行中修改的截止规则保留在 VLT。")
        en.append("Live stop rule changes remain in the VLT.")
    if program["automatic"]:
        notes.append("Auto range")
        zh.append("自动量程按逐点标定电流导出。原厂读回不恢复逐点档位。")
        en.append("Auto range. Calibrated currents exported without individual range codes.")

    start = _number(fields["ei"])
    if method == "i-t":
        values = [start, _number(fields["dt"]), _number(fields["duration"])]
    else:
        values = [start]
        if method == "CV":
            values.extend([_number(fields["eh"]), _number(fields["el"]), fields["pn"].upper()])
        else:
            values.append(_number(fields["ef"]))
        values.append(_number(fields["v"], 1000))
        if method == "CV":
            values.append(_number(fields["cl"]))
        values.append(_number(fields["si"], 1000))
    keys = direct.FIELDS[method]
    params = [direct._parameter(k, v) for k, v in zip(keys, values, strict=True)]
    params.append(direct._parameter(direct.TAIL[0], _number(fields["qt"])))
    # Native writer 0x59AC50 emits this literal. Reader 0x47544C only
    # processes numeric Sensitivity. Never assign a fixed gain to auto data.
    params.append(
        "Auto Sens"
        if program["automatic"]
        else direct._parameter(direct.TAIL[1], _number(fields["sens"]))
    )
    lines = [
        direct.TITLES[method],
        f"File: VoltLab-USB-{method}.txt",
        "Data Source:  VoltLab USB",
        "Header: VoltLab USB - TXT export time only",
        "Note: Acquisition date unavailable. " + "; ".join(notes),
        "",
        *params,
        "",
        ", ".join(direct._column(method)),
        "",
        "",
    ]
    zh.append(
        "仅导出原始双列及实际参比下的方案参数。原厂另存可能丢失来源、重建横轴或降低精度，请保留 VLT。"
    )
    en.append(
        "Raw columns and settings vs. physical reference. CHI may discard provenance, rebuild the axis or reduce precision. Keep the VLT. No BIN will be written."
    )
    return USB(method, "\r\n".join(lines), x, y, "".join(zh), " ".join(en))


def write(record, stream):
    # 21.02 requires a calendar line before the method. Label it on the same
    # line and in the retained Header/Note. Do not claim an instrument model.
    now = datetime.now()
    stamp = f"{direct.MONTHS[now.month - 1]} {now.day}, {now.year}   {now:%H:%M:%S} (TXT export only)"
    stream.write((stamp + "\r\n").encode("ascii"))
    direct.write(record, stream)
