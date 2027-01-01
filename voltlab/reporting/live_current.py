"""Small live views of one committed raw-current channel, independent of plot processing."""

import numpy as np

from .time_axis import visible_path


def snapshot(program, selected, channel):
    _, (axis, x, y, _) = selected
    if not len(x):
        return None
    if axis not in ("t", "E") or len(y) != len(x):
        raise ValueError("电流监视坐标不匹配")
    x = np.asarray(x)
    y = np.asarray(y)
    if not (np.all(np.isfinite(x)) and np.all(np.isfinite(y))):
        raise ValueError("电流监视数据不完整")
    # TPA can run from high to low potential. Keep potential increasing
    # on screen and the highlight at the most recent acquisition.
    last = [float(x[-1]), float(y[-1])]
    if x[-1] < x[0]:
        x, y = x[::-1], y[::-1]
    if not np.all(x[1:] > x[:-1]):
        raise ValueError("电流监视坐标非单调")
    if axis == "t":
        low, high = 0.0, program["points"] * program["interval"]
    else:
        low, high = sorted([program["startV"], program["endV"]])
    limits = [min(low, float(x[0])), max(high, float(x[-1]))]
    xx, yy = visible_path(x, y, limits, bins=240)
    return dict(
        axis=axis,
        channel=channel,
        method=program["method"],
        limits=limits,
        last=last,
        fullScale=program["nominalFullScaleA"],
        fractions=[0.01, 0.1, 1][: program["currentScales"]],
        x=xx.tolist(),
        y=yy.tolist(),
    )
