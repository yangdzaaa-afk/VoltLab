"""Human-readable nominal physical plans shared by the editor and offline audit.

Never returns a command, readiness decision or device token.
"""

from .methods import METHODS, OPTIONS
from .station import validate

SUPPORTED = {"cv": "CV", "lsv": "LSV", "it": "i-t"}


def nominal_sample(method, f, info, samples):
    """Human-scale raw setpoints and ideal timing shared by desktop and audit."""
    nominal = dict(
        sampleCount=samples,
        durationS=info["duration"],
        quietS=f["qt"],
        provenance="offline-nominal-plan",
        actualHardwareCountVerified=False,
    )
    if method in ("CV", "LSV"):
        if method == "CV":
            up = f["pn"] == "p"
            n = int(f["cl"])
            last = f.get("endE", f["eh" if up == bool(n % 2) else "el"])
            nominal.update(segments=n, lowV=f["el"], highV=f["eh"])
        else:
            last = f["ef"]
            up = last > f["ei"]
            if f.get("openCircuit") == "on":
                nominal.update(openCircuitCenter=True, openCircuitSpanV=last - f["ei"])
        nominal.update(
            startV=f["ei"],
            endV=last,
            scanRateVPerS=f["v"] / 1000,
            stepV=f["si"] / 1000,
            intervalS=f["si"] / f["v"],
            direction="increasing" if up else "decreasing",
            acquisitionDurationS=info["duration"] - f["qt"],
        )
    else:
        nominal.update(
            setpointV=f["ei"],
            intervalS=f["dt"],
            acquisitionDurationS=f["duration"],
            cutoff=dict(
                timeS=f["duration"],
                chargeC=f.get("charge"),
                firstConditionTarget=f.get("charge") is not None,
                verifiedHardwareStop=False,
            ),
        )
    return nominal


def prepare_sample_summary(audit, report):
    """Summarize the existing compiled coordinates; never rebase or route again."""
    row = audit["operationalPlan"]
    method = SUPPORTED[row["tech"]]
    fields = {
        key: row["fields"][key] if key in OPTIONS else float(row["fields"][key])
        for key in METHODS[row["tech"]][1]
        if str(row["fields"].get(key, "")).strip()
    }
    # Timing is a validated plan property, not a renderer side effect.
    info = report if "duration" in report else validate([row])[0]
    return nominal_sample(method, fields, info, audit["nominalPoints"])
