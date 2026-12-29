"""Resolve editable trials separately from the fixed self-check recordings."""

from voltlab.acquisition.examples import demonstration
from voltlab.acquisition.source import Source


def _design(row):
    from copy import deepcopy

    from voltlab.experiments.station import validate

    if not isinstance(row, dict):
        raise ValueError("请先填写试读参数")
    design = deepcopy(row)
    name = str(row.get("name") or "").strip() or row["tech"].upper()
    design.update(name=name, version=2)
    validate([design])
    return design


def _trial_source(row, raw, title, note=""):
    design = _design(row)
    return Source(data=raw, title=design["name"] + " · " + title, design=design, note=note)


def create(key, row):
    if key in ("sweeps", "pulses", "impedance"):
        from voltlab.acquisition import impedance_trial, pulse_trial, sweep_trial
        from voltlab.experiments.station import resolve_trial

        module = {"sweeps": sweep_trial, "pulses": pulse_trial, "impedance": impedance_trial}[key]
        fields, n = resolve_trial(row, module.METHODS)
        return _trial_source(row, *module.trial(row["tech"], fields, n))
    if key == "timed":
        from voltlab.experiments.station import resolve_timed

        options = resolve_timed(row)
        if row["tech"] == "be":
            from voltlab.acquisition.phased.be_capture import Source as Electrolysis

            return Electrolysis(_design(row), **options)
        from voltlab.acquisition.timed_trial import trial

        raw, title, note = trial(row["tech"], **options)
        return _trial_source(row, raw, title, note)
    if key == "phases":
        from voltlab.acquisition.phased.source import Source as PhaseSource
        from voltlab.experiments.station import resolve_phases

        plan, n = resolve_phases(row)
        return PhaseSource(plan, n, _design(row))
    elif key == "stages":
        from voltlab.acquisition.potential_stream import trial
        from voltlab.experiments.station import resolve_stages

        raw, title = trial(*resolve_stages(row))
        return _trial_source(row, raw, title)
    elif key == "modulation":
        from voltlab.acquisition.examples import modulation_trial
        from voltlab.experiments.station import resolve_modulation

        raw, title = modulation_trial(resolve_modulation(row))
        return _trial_source(row, raw, title)
    elif key in ("drive", "driveLimit"):
        from voltlab.acquisition.examples import current_trial
        from voltlab.experiments.station import resolve_drive

        plan = resolve_drive(row)
        raw, title = current_trial(plan, trip=key == "driveLimit")
        return _trial_source(row, raw, title)
    else:
        raw, title = demonstration(key)
        return Source(data=raw, title=title)
