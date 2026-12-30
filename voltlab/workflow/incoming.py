"""Which analysis settings are reusable for a new input file."""

from copy import copy, deepcopy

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


def _offline_reference(design):
    # Share the plan's exact missing-versus-invalid rules. An explicitly raw
    # plan can have an unknown offset, which is not a known offset of zero.
    from voltlab.experiments.station import reference_offset

    return reference_offset(design)


def measurement(source):
    """Freeze conditions of a checked synthetic experiment, never a view's options.

    Source.design is the plan used to generate this sample. Input setpoints may
    be RHE or current density, but the operational VLRX coordinates are raw
    reference volts and the measured current arrays are amperes.
    """
    design = getattr(source, "design", None)
    if design is None:
        return None
    offset = _offline_reference(design)
    area = design.get("area")
    if area is None or (isinstance(area, str) and not area.strip()):
        area = ""
    if isinstance(area, bool) or (area != "" and value(dict(area=area), "area") <= 0):
        raise ValueError("电极面积必须为正")
    return dict(
        basis="original" if offset is None else "raw",
        area=deepcopy(area),
        ref={
            key: "" if isinstance(v, str) and not v.strip() else deepcopy(v)
            for key, v in (design.get("ref") or {}).items()
        },
    )


def attach_measurement(items, conditions):
    """Copy trace names; neither source metadata nor later analysis can rewrite it."""
    if conditions is None:
        return items
    result = []
    for name, data in items:
        trace = copy(name)
        trace.metadata = dict(name.metadata or {}, 测量条件=deepcopy(conditions))
        result.append((trace, data))
    return result


def offline_profile(source, options, *, has_potential=True):
    """Default a known raw offset to RHE; keep unknown inputs in original volts.

    A real checked trial owns its area and reference. Other VLRX files have no
    recorded conditions: an explicitly shown main-window conversion may affect
    only the view, never the recorded measurement metadata.
    This helper does not relax profile() for live hardware or directory watches.
    """
    design = getattr(source, "design", None)
    selected = design if design is not None else options
    ref = selected.get("ref")
    if ref is None:
        ref = {}
    area = selected.get("area")
    if area is None or (isinstance(area, str) and not area.strip()):
        area = ""
    if isinstance(area, bool):
        raise ValueError("电极面积必须为正")
    offset = (
        _offline_reference(design)
        if design is not None
        else _offline_reference(dict(basis="raw", ref=ref))
        if has_potential
        else None
    )
    settings = profile(
        dict(options, ref=ref, area=area, basis="raw", currentSign="record"),
        has_potential=False,
    )
    if options.get("basis") == "original" or (offset is None and (design is not None or has_potential)):
        settings["basis"] = "original"
        offset = None
    return settings, offset
