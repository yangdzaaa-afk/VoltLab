"""Native numeric measurements separate from the plotted and raw XY data."""

from collections import defaultdict
from numbers import Real

import numpy as np


def _peaks(rows):
    """Group like measurements. A missing width/charge is never replaced by zero."""
    tables, records = [], []
    groups = defaultdict(list)
    for number, (name, stats) in enumerate(rows.metrics, 1):
        section = f"Measurement {number}"
        records.append((section, "Source", str(name)))
        numeric = {}
        for key, value in stats.items():
            if value is None:
                continue
            records.append((section, key, value))
            if isinstance(value, Real) and not isinstance(value, bool):
                numeric[key] = value
        if numeric:
            groups[tuple(numeric)].append((number, *numeric.values()))
    for keys, points in groups.items():
        values = dict(zip(("Measurement #", *keys), np.asarray(points, dtype=float).T, strict=True))
        # Keep each peak directly plottable, including a shifted potential or
        # an elapsed time and its signed height. Never substitute a density.
        x = next((k for k in ("Ep / V", "Ew / V", "tp / s", "tw / s") if k in values), None)
        y = next((k for k in ("ip / A", "iw / A", "净峰电流 / A") if k in values), None)
        if x and y:
            values = {x: values.pop(x), y: values.pop(y), **values}
        tables.append(("Measurements", list(values), tuple(values.values()), {}))
    return tables, records


def _impedance(rows):
    """Preserve acquisition order even when a plotted model is frequency sorted."""
    tables, records = [], []
    for i, (spectrum, info) in enumerate(zip(rows.spectra, rows.details, strict=True), 1):
        name, f, z, pred, used = spectrum
        group = f"Circuit {i}"
        # Raw and Nyquist use -Im. Diagnostics use signed Im, as in the
        # residual view. Never join on frequency (repeats are allowed).
        delta = pred - z
        columns = {
            "Frequency (Hz)": f,
            "Model − data Re (Ω)": delta.real,
            "Model − data Im (Ω)": delta.imag,
            "Original point #": np.arange(1, len(f) + 1),
            "Included (1=yes)": used.astype(int),
            "Data Re (Ω)": z.real,
            "Data Im (Ω)": z.imag,
            "Model Re (Ω)": pred.real,
            "Model Im (Ω)": pred.imag,
        }
        tables.append((group, list(columns), tuple(columns.values()), {}))
        summary = {
            "Source": str(name),
            "Status": "已拟合" if rows.fitted else "模型对照",
            "Included": info["n"],
            "RMSE (Ω)": info["rmse"],
            "Weighted RMS": info["weighted"],
            "Rank": info["rank"],
            "Free parameters": info["free"],
            "Condition number": info["condition"],
        }
        records.extend((group, key, value) for key, value in summary.items() if value is not None)
        for param in info["parameters"]:
            key = f"{param['name']} · {param['label']} ({param['unit']})"
            records.append((group, key, param["value"]))
            if param["se"] is not None:
                records.append((group, "SE " + key, param["se"]))
    return tables, records


def extracted(result):
    """Return independent numeric groups and readable record fields, with full precision."""
    labels, rows, _ = result
    tables, records = [], []
    if getattr(rows, "spectra", None):
        return _impedance(rows)
    if hasattr(rows, "peak_outline") and getattr(rows, "metrics", None):
        tables, records = _peaks(rows)
    if getattr(rows, "tafel", None) and getattr(rows, "fit_inputs", None):
        for (name, x, y, _), (m, b, _), (potential, current) in zip(
            rows, rows.tafel, rows.fit_inputs, strict=True
        ):
            predicted = m * x + b
            tables.append(
                (
                    str(name),
                    [
                        labels[0],
                        "Fitted η (mV)",
                        "Residual η (mV)",
                        rows.potential_label,
                        "j (mA cm⁻²)",
                    ],
                    (x, predicted, y - predicted, potential, current),
                    {},
                )
            )
    elif hasattr(rows, "capacitance"):
        _, rates, half, _ = rows[0]
        info = rows.capacitance
        inc, dec = rows.crossings.T
        unit = "mA cm⁻²" if "area_cm2" in info else "mA"
        m, b, _ = rows.display_fit
        predicted = m * rates + b
        tables.append(
            (
                "Cdl",
                [
                    labels[0],
                    f"Fitted ({unit})",
                    f"Residual ({unit})",
                    "I increasing E (A)",
                    "I decreasing E (A)",
                    "|ΔI|/2 (A)",
                    "Source #",
                ],
                (
                    rates,
                    predicted,
                    half - predicted,
                    inc,
                    dec,
                    np.abs(inc - dec) / 2,
                    np.arange(1, len(rates) + 1),
                ),
                {},
            )
        )
        summary = {
            "Target " + rows.potential_label: rows.target,
            "Cdl (mF)": 1000 * info["Cdl_F"],
            "Intercept (A)": info["intercept_A"],
            "R²": info["r2"],
        }
        if "area_cm2" in info:
            summary.update(
                {"Area (cm²)": info["area_cm2"], "Cdl/area (mF cm⁻²)": info["Cdl_F_cm2"] * 1000}
            )
        if "Cs_uF_cm2" in info:
            summary.update({"Cs (µF cm⁻²)": info["Cs_uF_cm2"], "ECSA (cm²)": info["ECSA_cm2"]})
        tables.append(("Cdl fit", list(summary), [[v] for v in summary.values()], {}))
        records.extend(("Cdl fit", key, val) for key, val in summary.items())
    return tables, records
