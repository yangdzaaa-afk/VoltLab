"""Which analysis settings are reusable for a new input file."""

from voltlab.data.reference import reference, value


def can_find_peaks(item):
    name, (kind, *_) = item
    return kind == "t" or (kind == "E" and name.technique != "SSF")


def profile(options, *, has_potential=True):
    """Only reusable quantities can accompany a new file, never a prior sample's fit or annotations."""
    basis = options.get("basis", "raw")
    current_sign = options.get("currentSign", "record")
    if basis not in ("raw", "rhe") or current_sign not in ("record", "anodic", "cathodic"):
        raise ValueError("请确认电位标度和原始电流方向")
    ref = options.get("ref", {})
    if basis == "raw" and has_potential:
        if not isinstance(ref, dict) or not ref.get("kind"):
            raise ValueError("请确认参比电极")
        reference(ref)
    area = options.get("area", "")
    if area != "" and value(options, "area") <= 0:
        raise ValueError("电极面积必须为正")
    keys = (
        "peakShape",
        "searchWidth",
        "peakSign",
        "minDuration",
        "maxDuration",
        "minCurrent",
        "timeSign",
    )
    peak = {key: options[key] for key in keys if key in options}
    return dict(basis=basis, currentSign=current_sign, ref=dict(ref), area=area, limit=100, **peak)
