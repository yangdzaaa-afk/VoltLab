"""Preserve the four inputs of a single DDPA block even when saving one channel."""

import numpy as np

COLUMNS = tuple(f"原表脉冲 {i} / A" for i in range(1, 5))


def pair(items):
    if len(items) != 4 or any(
        getattr(name, "technique", None) != "DDPA" or kind != "t" for name, (kind, *_) in items
    ):
        return items
    if any(not np.array_equal(data[1], items[0][1][1]) for _, data in items[1:]):
        return items
    columns = {key: data[2] for key, (_, data) in zip(COLUMNS, items, strict=True)}
    for name, _ in items:
        source = getattr(name, "source", None) or {}
        if not source.keys() & columns.keys():
            name.source = {**source, **columns}
    return items
