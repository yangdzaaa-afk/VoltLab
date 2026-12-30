"""Scale result columns and matching labels without loading any graphics backend."""

import numpy as np


def extrema_text(low, high, digits=5):
    """Add only enough digits to separate a narrow pair in the results panel."""
    for precision in range(digits, 18):
        left, right = (format(float(v), f".{precision}g") for v in (low, high))
        if left != right or low == high:
            return left, right
    return repr(float(low)), repr(float(high))


def _scale_extrema(note, values, factor, before, after):
    low, high = float(values.min()), float(values.max())
    old_low, old_high = extrema_text(low, high)
    new_low, new_high = extrema_text(low * factor, high * factor)
    old = f"最小 {old_low} / 最大 {old_high} {before}"
    if old not in note:
        # Keep compatibility with other result builders that use five
        # significant digits instead of the adaptive extrema formatter.
        old = f"最小 {low:.5g} / 最大 {high:.5g} {before}"
    return note.replace(old, f"最小 {new_low} / 最大 {new_high} {after}", 1)


def charge_unit(peak):
    return (
        "C"
        if peak == 0 or peak >= 1
        else "mC"
        if peak >= 1.0e-3
        else "µC"
        if peak >= 1.0e-6
        else "nC"
        if peak >= 1.0e-9
        else "pC"
    )


VOLTAGE_GAIN = {"V": 1.0, "mV": 1e3, "µV": 1e6, "nV": 1e9}


def voltage_unit(peak):
    if not peak or peak >= 0.1:
        return "V"
    if peak >= 1.0e-4:
        return "mV"
    return "µV" if peak >= 1.0e-7 else "nV"


def zoom_unit(settings, labels):
    """Keep the displayed unit while an automatic Y scale is manually bounded.

    The exact previous axis label is our dimension tag: a current-density
    range cannot be reused as absolute current, or voltage as potential.
    Clearing the range (full-range reset) restores automatic unit selection.
    """
    if any(settings.get(k) not in (None, "") for k in ("ymin", "ymax", "ystep")):
        tag = settings.get("rangeY")
        return labels.get(tag) if isinstance(tag, str) else None
    return None


def scale_current(result, settings):
    labels, rows, notes = result
    if labels[1] == "Voltage (V)":
        # Voltage noise is a difference signal. Never change V vs. RHE or
        # the original reference scale with a voltage-noise unit choice.
        legacy = any(settings.get(k) for k in ("ymin", "ymax", "ystep")) and not settings.get("rangeY")
        unit = settings.get("voltageUnit", "V" if legacy else "auto")
        if unit == "auto":
            unit = zoom_unit(settings, {f"Voltage ({u})": u for u in VOLTAGE_GAIN}) or voltage_unit(
                max(float(np.max(np.abs(row[2]))) for row in rows)
            )
            settings["voltageUnit"] = unit
        if type(unit) is not str or unit not in VOLTAGE_GAIN:
            raise ValueError("未知的电压单位")
        factor = VOLTAGE_GAIN[unit]
        adjusted = list(notes)
        for j, (_, _, y, _) in enumerate(rows[: len(notes)]):
            adjusted[j] = _scale_extrema(notes[j], y, factor, "V", unit)
        return (
            (labels[0], f"Voltage ({unit})"),
            [(n, x, y * factor, f) for n, x, y, f in rows],
            adjusted,
        )
    if labels[1] == "Charge (C)":
        legacy = any(settings.get(k) for k in ("ymin", "ymax", "ystep")) and not settings.get("rangeY")
        unit = settings.get("chargeUnit", "C" if legacy else "auto")
        if unit == "auto":
            unit = zoom_unit(
                settings, {f"Charge ({u})": u for u in ("C", "mC", "µC", "nC", "pC")}
            ) or charge_unit(max(float(np.max(np.abs(r[2]))) for r in rows))
            settings["chargeUnit"] = unit
        scale = {"C": 1.0, "mC": 1.0e3, "µC": 1.0e6, "nC": 1.0e9, "pC": 1.0e12}[unit]
        adjusted = list(notes)
        for i, (name, x, y, f) in enumerate(rows[: len(notes)]):
            adjusted[i] = _scale_extrema(notes[i], y, scale, "C", unit)
        return ((labels[0], f"Charge ({unit})"), [(n, x, y * scale, f) for n, x, y, f in rows], adjusted)
    density = labels[1] == "Current density (mA cm⁻²)"
    if labels[1] != "Current (A)" and not density:
        return result
    # Legacy analysis records without a unit selector stored mA cm^-2.
    unit = settings.get("unit", "mA" if density else "auto")
    original = 1.0e-3 if density else 1.0
    if unit == "auto":
        family = "Current density" if density else "Current"
        suffix = " cm⁻²" if density else ""
        unit = zoom_unit(settings, {f"{family} ({u}{suffix})": u for u in ("A", "mA", "µA", "nA", "pA")})
        if unit is None:
            peak = max(float(np.max(np.abs(r[2]))) for r in rows) * original
            unit = (
                "mA"
                if peak >= 0.001 or peak == 0
                else "µA"
                if peak >= 1e-6
                else "nA"
                if peak >= 1e-9
                else "pA"
            )
        settings["unit"] = unit
    factor = original * {"A": 1, "mA": 1e3, "µA": 1e6, "nA": 1e9, "pA": 1e12}[unit]
    before = "mA/cm²" if density else "A"
    after = unit + ("/cm²" if density else "")
    ylabel = f"Current density ({unit} cm⁻²)" if density else f"Current ({unit})"
    adjusted = list(notes)
    for i, (name, x, y, f) in enumerate(rows[: len(notes)]):
        adjusted[i] = _scale_extrema(notes[i], y, factor, before, after)
    return ((labels[0], ylabel), [(n, x, y * factor, f) for n, x, y, f in rows], adjusted)


def display_gain(kind, cfg):
    if kind == "U":
        return VOLTAGE_GAIN.get(cfg.get("voltageUnit"), 1.0)
    return {
        "auto": 1.0,
        "A": 1.0,
        "mA": 1.0e3,
        "µA": 1.0e6,
        "nA": 1.0e9,
        "pA": 1.0e12,
        "C": 1.0,
        "mC": 1.0e3,
        "µC": 1.0e6,
        "nC": 1.0e9,
        "pC": 1.0e12,
    }[cfg["chargeUnit"] if kind == "C" else cfg["unit"]]


def impedance_axis(names):
    """Fixed-frequency traces keep the sign of Im, unlike Nyquist plots."""
    labels = {"|Z|": "|Z|", "Re": "Z′", "Im": "Z″"}
    axes = set()
    for n in names:
        channel = (getattr(n, "metadata", None) or {}).get("通道")
        axes.add(labels.get(channel, "Z") if type(channel) is str else "Z")
    return (axes.pop() if len(axes) == 1 else "Z") + " (Ω)"
