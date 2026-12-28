import re
import struct
from decimal import Decimal


def encode_mcr(text):
    """CHI 21.02 samples store the byte count before the ANSI body."""
    body = text.encode("gbk")
    return struct.pack("<I", len(body)) + body


def compile_plan(queue, runnable=False):
    if not 1 <= len(queue) <= 99:
        raise ValueError("队列需要 1–99 个实验")
    lines, seen = [], set()
    for row in queue:
        tech = row["tech"]
        name = row["name"].strip()
        if (
            tech not in ("cv", "lsv")
            or not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,23}", name)
            or name.lower() in seen
        ):
            raise ValueError("请选择 CV 或 LSV，名称需英文开头，限 24 位字母、数字或下划线，且不可重复")
        seen.add(name.lower())

        def val(key, lo, hi):
            s = str(row[key]).strip()
            if (
                not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?", s)
                or not lo <= Decimal(s) <= hi
            ):
                raise ValueError(f"{name} 的 {key} 需在 {lo} 到 {hi} 之间")
            return Decimal(s)

        start = val("ei", -10, 10)
        lines.extend([f"tech: {tech}", f"ei = {start:f}"])
        if tech == "cv":
            low, high = val("el", -10, 10), val("eh", -10, 10)
            segments = val("cl", 1, 999)
            pn = row["pn"]
            if (
                not low <= start <= high
                or low >= high
                or pn not in ("p", "n")
                or start == (high if pn == "p" else low)
                or segments != int(segments)
            ):
                raise ValueError("检查高低电位、起扫方向与整数段数")
            lines.extend([f"eh = {high:f}", f"el = {low:f}", f"pn = {pn}", f"cl = {int(segments)}"])
            span = high - low
        else:
            end = val("ef", -10, 10)
            lines.append(f"ef = {end:f}")
            span = abs(end - start)
        speed = val("v", Decimal("0.001"), 1000000) / 1000
        step = val("si", Decimal("0.001"), 1000) / 1000
        if step >= span:
            raise ValueError("采样间隔应小于扫描范围")
        lines.extend(
            [
                f"v = {speed:f}",
                f"si = {step:f}",
                f"qt = {val('qt', 0, 100000):f}",
                f"sens = {val('sens', Decimal('1e-12'), Decimal('0.1')):f}",
            ]
        )
        if runnable:
            lines.extend(["run", f"save: {name}", f"tsave: {name}"])
        lines.append("")
    return "\r\n".join(lines)
