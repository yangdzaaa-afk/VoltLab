"""CHI 21.02 FTACV file settings and independently identifiable data sections."""

import math
import re

import numpy as np

from voltlab.data.fourier import REOPENED, SIGNAL, Sampling, reopen_axis


def as_integer(value):
    result = int(value)
    if result != value:
        raise ValueError("FTACV 采样数应为整数")
    return result


def bin_axis(a, info, n):
    """Header slots confirmed through 0x4676FD, 0x4E0654 and 0x598765."""
    a0, b, segments, step, points, amplitude, frequency, total = map(
        float, a[[185, 186, 192, 193, 199, 201, 202, 291]]
    )
    try:
        clock = Sampling(as_integer(points), frequency, as_integer(total), as_integer(segments))
    except (OverflowError, ValueError):
        return None, None
    if n != clock.total or not math.isclose((b - a0) * segments / n, step, rel_tol=2e-6, abs_tol=1e-12):
        return None, None
    axis = clock.potential(a0, b)
    old = reopen_axis(a0, step, n, segments)
    info.update(clock.metadata())
    info["坐标来源"] = "采集索引重建 · 另存原厂重开坐标"
    info["原厂重开最大差 / mV"] = float(np.max(np.abs(old - axis))) * 1000
    if 0.001 <= amplitude <= 0.5:
        info["交流幅值 / mV"] = float(f"{amplitude * 1000:.7g}")
    return axis, {REOPENED: old}


SECTIONS = {
    "absolute acv data": "原厂绝对交流",
    "dc voltammetry data": "原厂直流",
    **{
        f"{name} harmonic acv data": f"原厂第 {i} 次谐波"
        for i, name in enumerate("first second third fourth fifth sixth".split(), 1)
    },
}


def text_section(text):
    heading, sep, tail = text.partition(":")
    name = SECTIONS.get(" ".join(heading.lower().split()))
    if name and sep and re.fullmatch(r"(?i)e\s*/\s*v\s*[,;\t ]\s*i\s*/\s*a", tail.strip()):
        return name, tail.strip()
    return "", text


def text_metadata(info, section):
    if section:
        return {SIGNAL: section, "通道": section}
    fields = {k.casefold(): v for k, v in info.items()}
    try:
        clock = Sampling(
            as_integer(float(fields["data points per sine"])),
            float(fields["frequency (hz)"]),
            as_integer(float(fields["total data points"])),
            as_integer(float(fields["segment"])),
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return {}
    if info["每通道点数"] != clock.total:
        return {}
    return clock.metadata()
