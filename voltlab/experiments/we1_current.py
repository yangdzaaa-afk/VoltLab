"""Translate the physical editor values without rounding the requested currents."""

from decimal import Decimal, InvalidOperation

from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import we1_cp


def scaled(value, scale=1_000_000):
    try:
        n = Decimal(str(value)) * scale
        if n.is_finite() and abs(n) <= 10**14 and n == n.to_integral_value():
            return int(n)
    except InvalidOperation:
        pass
    raise ValueError("WE1 恒流参数请用整数 nA、µV 和 µs，段数及循环数为整数")


def resolve(tech, fields):
    def read(k, scale=1_000_000):
        return scaled(fields[k], scale)

    p = dict(low_uv=read("el"), high_uv=read("eh"), sample_us=read("dt"))
    method, segments = tech.upper(), 2
    if tech == "cpcr":
        p.update(start_na=read("current"), end_na=read("final"), rate_na_s=read("rate"))
        reverse = p["end_na"] < p["start_na"]
    else:
        if fields["controlRange"] not in ("shared", "separate"):
            raise ValueError("请选择共用或分段电流量程")
        p["shared"] = int(fields["controlRange"] == "shared")
        if tech == "istep":
            text = (
                str(fields["currents"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",")
            )
            parts = text.split(",")
            p.update(steps=len(parts), cycles=read("cycles", 1))
            for i, part in enumerate(parts):
                a, t = part.split(":")
                p[f"na{i}"], p[f"us{i}"] = scaled(a), scaled(t)
            reverse = p["na0"] < 0
        elif tech == "cp":
            if (
                fields["switch"] not in ("time", "potential")
                or fields["aux"] != "off"
                or fields["initial"] not in ("a", "c")
            ):
                raise ValueError("请核对 CP 换向方式与极性，并关闭辅助输入")
            if fields["switch"] == "potential":
                p["potential"] = 1
            segments = read("segments", 1)
            reverse = fields["initial"] == "a"
            p.update(
                cath_na=-read("current"),
                an_na=read("anodic"),
                cath_us=read("cathTime"),
                an_us=read("anTime"),
            )
            if read("lowT") or read("highT"):
                p.update(low_hold_us=read("lowT"), high_hold_us=read("highT"))
            # Preserve the original VLT identity only when the old compiler
            # represents the very same signed values, timings and limits.
            keys = ("cath_na", "an_na", "cath_us", "an_us", "sample_us")
            if (
                "potential" not in p
                and "low_hold_us" not in p
                and (p["low_uv"], p["high_uv"], p["shared"]) == (-50000, 50000, 1)
                and not any(p[k] % 1000 for k in keys)
            ):
                old = dict(
                    zip(
                        ("cath_ua", "an_ua", "cath_ms", "an_ms", "sample_ms"),
                        (p[k] // 1000 for k in keys),
                        strict=True,
                    )
                )
                try:
                    we1_cp.build(old, reverse=reverse, segments=segments)
                except ValueError:
                    pass
                else:
                    p = old
        else:
            raise ValueError("恒流方法无效")
    if segments <= 4 and segments > 0:
        fixed = we1_check.program(method, reverse=reverse, cp_segments=segments)
        proposed = we1_check.program(method, reverse=reverse, cp_segments=segments, profile=p)
        if fixed == proposed:
            p = None
    return we1_check.selection(method, reverse=reverse, cp_segments=segments, profile=p)
