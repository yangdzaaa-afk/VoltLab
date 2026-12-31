"""Channels with separate recording clocks in a single trial."""

from copy import copy

import numpy as np

from . import be
from .reference import reference

FORMAT = "VoltLab 分时试读/1"


def phased(name):
    meta = getattr(name, "metadata", None) or {}
    return (
        meta.get("格式") == FORMAT
        and meta.get("来源") == "合成自检"
        and name.technique in ("CP", "PSA", "BE")
    )


def sample_hold(name):
    meta = getattr(name, "metadata", None) or {}
    return (
        getattr(name, "technique", None) == "CP"
        and meta.get("格式") == "VoltLab 样品 USB"
        and meta.get("原码来源") in ("sample-usb", "sample-transport-replay")
        and meta.get("保持通道") is True
    )


def sample_stripping(name):
    meta = getattr(name, "metadata", None) or {}
    return (
        getattr(name, "technique", None) == "PSA"
        and meta.get("格式") == "VoltLab 样品 USB"
        and meta.get("原码来源") in ("sample-usb", "sample-transport-replay")
        and meta.get("通道") in ("沉积电流", "溶出电位")
    )


def sample_electrolysis(name):
    meta = getattr(name, "metadata", None) or {}
    return (
        be.trial(name)
        and meta.get("格式") == "VoltLab 样品 USB"
        and meta.get("原码来源") in ("sample-usb", "sample-transport-replay")
    )


def selected(items, context):
    channel = context.get("channel")
    if type(context.get("followPhase", False)) is not bool:
        raise ValueError("跟随阶段的标记无效")
    if type(channel) is not int or not 0 <= channel < len(items):
        raise ValueError("分时记录的显示通道无效")
    if not context.get("followPhase") and (
        len(items[channel][1][1]) >= 2 or not any(len(d[1]) >= 2 for _, d in items)
    ):
        return channel
    return max(
        range(len(items)),
        key=lambda i: items[i][0].source["接收序号"][-1] if len(items[i][1][1]) >= 2 else -1,
    )


def _check_columns(name, kind, x, y):
    columns = name.source
    order = columns["接收序号"]
    meta = name.metadata
    if meta["方法"] != name.technique or meta.get("有效点数") != len(x):
        return False
    stamp = columns["累计时间 / s"]
    if np.any(stamp <= 0) or np.any(np.diff(stamp) <= 0):
        return False
    if name.technique == "BE":
        return be.valid(name, kind, x, y)
    if name.technique == "PSA" and kind == "t":
        times = columns["沉积读数时刻 / ms"]
        if not (
            np.array_equal(times / 1000, x)
            and np.array_equal(stamp, x)
            and np.array_equal(order, np.arange(1, len(x) + 1))
            and np.all(times == np.floor(times))
        ):
            return False
        if len(x) and times[-1] > int(meta["沉积时长 / s"] * 1000):
            return False
        increments = (y[1:] + y[:-1]) * 0.5 * np.diff(times) / 1000
        measured = np.cumsum(np.r_[0.0, increments])[: len(x)]
        native = (
            np.cumsum(y, dtype=np.float32).astype(float) / order * np.r_[0.0, times[:-1]][: len(x)] / 1000
        ).astype(np.float32)
        return np.array_equal(measured, columns["首末点间梯形积分 / C"]) and np.array_equal(
            native, columns["原厂监测电量 / C"]
        )
    groups = columns["程序段号"]
    tag = columns["状态字节"]
    if np.any(np.diff(groups) < 0) or np.any(groups != np.floor(groups)) or np.any(groups < 1):
        return False
    dt = meta["电位采样间隔 / s"]
    local = (np.arange(1, len(x) + 1, dtype=float) * dt).astype(np.float32)
    if not np.array_equal(local, columns["通道内时间 / s"]):
        return False
    if name.technique == "PSA":
        return (
            np.all(groups == 1)
            and np.all((tag == 0) | (tag == 1))
            and np.array_equal(x, local)
            and np.array_equal(stamp, x + (meta["沉积时长 / s"] + meta["静置时间 / s"]))
        )
    if np.any(groups > meta["恒流段数"]) or len(meta["实际计数"]) != 4:
        return False
    polarity = (meta["首段状态"] + groups - 1) % 2
    level = "设定电流 / mA" if kind == "V" else "设定电位 / V"
    return (
        level in columns
        and np.array_equal(tag, polarity if kind == "V" else 3 - polarity)
        and np.array_equal(x, stamp)
        and np.array_equal(x, (order * dt).astype(np.float32))
    )


def validate(items):
    """Only this format permits a missing or single reading on a second clock."""
    if not 1 <= len(items) <= 2 or not all(phased(n) for n, _ in items):
        raise ValueError("分时记录的通道描述有误")
    method = items[0][0].technique
    kinds = [d[0] for _, d in items]
    if method == "BE":
        before = items[0][0]
        after = items[-1][0]
        if (
            kinds not in (["t"], ["t", "t"])
            or be.before(after)
            or (
                len(items) == 2
                and (
                    not be.before(before)
                    or before.metadata.get("预电解点数") != after.metadata.get("预电解点数")
                )
            )
            or (len(items) == 1 and before.metadata.get("预电解点数") != 0)
        ):
            raise ValueError("电解阶段记录不完整")
    elif kinds not in (["V"], ["V", "t"] if method == "CP" else ["t", "V"]):
        raise ValueError("分时记录的信号类型有误")
    total = sum(len(d[1]) for _, d in items)
    seen = np.zeros(total, dtype=bool)
    for name, (kind, x, y, _) in items:
        order = (name.source or {}).get("接收序号")
        if (
            name.technique != method
            or order is None
            or len(order) != len(x)
            or np.any(np.diff(order) <= 0)
            or np.any(order != np.floor(order))
            or np.any(order < 1)
            or np.any(order > total)
            or np.any(np.diff(x) <= 0)
        ):
            raise ValueError("分时记录的时间或接收序号异常")
        try:
            valid = _check_columns(name, kind, x, y)
        except (IndexError, KeyError, TypeError, AttributeError, ArithmeticError, ValueError):
            valid = False
        if not valid:
            raise ValueError("分时记录的时间、段号或监测列不一致")
        seen[order.astype(np.int64) - 1] = True
        name.metadata = dict(name.metadata, 分时总点数=total)
    if not np.all(seen):
        raise ValueError("分时记录中有遗漏或重复读数")


def available(items, options):
    """Never plot an absent channel. Preserve isolated raw readings as explicit metadata."""
    keep = [i for i, (_, (_, x, _, _)) in enumerate(items) if len(x) >= 2]
    if not keep:
        raise ValueError("分时接收中还没有足够的同类读数")
    context_requested = options["capture"].get("channel")
    initial = selected(items, options["capture"])
    retained = keep.index(initial) if initial in keep else 0
    options["capture"] = dict(options["capture"], channel=retained)
    if not options["capture"].get("followPhase") and context_requested not in keep:
        options.update(mode="raw", recipe=[], paper={})
    out = [items[i] for i in keep]
    if out[retained][1][0] != "V":
        options.pop("shift", None)
    elif options.get("basis") == "raw" and options.get("ref"):
        options["shift"] = str(reference(options["ref"]))
    for name, (k, x, y, _) in items:
        if len(x) == 1:
            row = {
                "通道": name.metadata["通道"],
                "时间 / s": float(x[0]),
                "电位 / V" if k == "V" else "电流 / A": float(y[0]),
                **{key: float(values[0]) for key, values in name.source.items()},
            }
            out = [(copy(target), d) for target, d in out]
            for target, _ in out:
                target.metadata = dict(target.metadata, 单独读数=row)
    return out


def gap_times(name):
    """One time strictly inside each span in which the *other* channel was sampled."""
    if getattr(name, "gap_times", None) is not None:
        return name.gap_times
    if not phased(name) or name.technique != "CP":
        return ()
    source = name.source
    t = source["累计时间 / s"]
    indices = np.flatnonzero(np.diff(source["接收序号"]) > 1)
    return (t[indices] + t[indices + 1]) / 2


def breaks(name, x):
    """Map gaps onto the current trace, including cropped or resampled data."""
    fixed = getattr(name, "gap_indices", None)
    if fixed is not None:
        return fixed
    inside = gap_times(name)
    if not len(inside):
        return np.empty(0, dtype=np.intp)
    edges = np.searchsorted(x, inside)
    return np.unique(edges[(edges > 0) & (edges < len(x))])


def sections(name, x):
    cuts = breaks(name, x)
    if not len(cuts):
        return [slice(0, len(x))]
    return [slice(int(i), int(j)) for i, j in zip(np.r_[0, cuts], np.r_[cuts, len(x)], strict=True)]


def integrate(name, x, y):
    """A singleton has a value but no measured time interval."""
    cuts = breaks(name, x)
    if not len(cuts):
        return np.trapezoid(y, x)
    if len(cuts) + 1 == len(x):
        return None
    areas = (y[:-1] + y[1:]) * np.diff(x) * 0.5
    areas[cuts - 1] = 0
    return float(np.sum(areas))
