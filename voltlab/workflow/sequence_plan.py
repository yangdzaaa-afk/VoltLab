"""Bounded experimental sequences: freeze on review, revalidate on start; never issue instrument commands here."""

from copy import deepcopy

from voltlab.experiments.station import wait_before

MAX_STEPS, MAX_POINTS = 32, 65_536


def freeze(row, resolver):
    if not isinstance(row, dict):
        raise ValueError("需要完整的实验方案")
    settings = deepcopy(row)
    note = wait_before(settings)
    settings.pop("waitBefore", None)  # scheduler metadata, never send to driver
    program, raw = resolver(settings)
    points = program.get("points")
    if type(points) is not int or not 2 <= points <= MAX_POINTS:
        raise ValueError(f"每项须为 2–{MAX_POINTS} 点")
    return dict(row=settings, program=program, raw=raw, wait=note)


def budget(steps):
    if not 1 <= len(steps) <= MAX_STEPS or sum(s["count"] for s in steps) > MAX_POINTS:
        raise ValueError(f"最多 {MAX_STEPS} 项、总计 {MAX_POINTS} 个点")
