"""Resolve raw-file current polarity separately from the plotted sign and potential reference."""


def positive(name, o):
    declared = o.get("currentSign")
    # Old VLT records used E-I*R and cathodic-positive peak directions. Preserve
    # both paths when re-running a recording that predates explicit polarity.
    if declared is None:
        return ("anodic" if float(o.get("r") or 0) else "cathodic"), "历史设置"
    if declared == "record":
        metadata = getattr(name, "metadata", None) or {}
        raw = metadata.get("电流方向")
        declared = {"还原为正": "cathodic", "氧化为正": "anodic"}.get(raw)
        if not declared and float(o.get("r") or 0):
            raise ValueError("原始记录未标明正号，请先选择还原为正或氧化为正，再做 iR 校正")
        source = "记录" if declared else "未标明，按还原为正"
        declared = declared or "cathodic"
    else:
        source = "手动"
    if declared not in ("anodic", "cathodic"):
        raise ValueError("电流符号约定无效")
    for step in o.get("recipe") or []:
        if step.get("op") == "reverse" or (
            step.get("op") == "multiply" and float(step.get("value") or 0) < 0
        ):
            declared = "anodic" if declared == "cathodic" else "cathodic"
            source += " · 已反号"
    return declared, source


def describe(items, o):
    rules = []
    for name, d in items:
        if d[0] != "E":
            continue
        key, source = positive(name, o)
        cathodic = key == "cathodic"
        word = "还原为正" if cathodic else "氧化为正"
        if float(o.get("r") or 0):
            word += " · " + ("E + iR" if cathodic else "E − iR")
        label = word if source == "手动" else word + "（" + source + "）"
        if label not in rules:
            rules.append(label)
    return "、".join(rules)


def scan_direction(name, o, x):
    requested = o.get("peakSign", "scan")
    if requested != "scan":
        return requested
    downscan = x[0] > x[-1]
    cathodic = positive(name, o)[0] == "cathodic"
    return "up" if downscan == cathodic else "down"
