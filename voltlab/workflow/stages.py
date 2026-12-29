"""Potential step statistics, restricted to samples actually present in the trace."""

from dataclasses import dataclass

import numpy as np

from voltlab.data.bench import internal
from voltlab.data.reference import reference
from voltlab.experiments.thresholds import charge_series


@dataclass(frozen=True)
class Span:
    cycle: int
    step: int
    points: int
    dt: float
    mv: float
    to_mv: float | None = None

    @property
    def sweep(self):
        return self.to_mv is not None


def _program(method, meta, bench):
    """Keep adjacent, equal-voltage steps separate and respect skipped SSF slots."""
    if method == "SSF" and bench:
        request = meta.get("检查设置") or {}
        pairs = request.get("pairs")
        if not pairs or len(pairs) > 6:
            return
        increment, period = request["increment"], request["sample_ms"]
        if type(increment) is not int or type(period) is not int or min(increment, period) <= 0:
            return
        for i, (start, end, rate, hold, duration) in enumerate(pairs):
            length = abs(end - start)
            if length:
                if rate <= 0 or length % increment:
                    raise ValueError
                yield Span(1, i * 2 + 1, length // increment, increment / rate, start, end)
            if duration:
                if duration < 0 or duration % period:
                    raise ValueError
                yield Span(1, i * 2 + 2, duration // period, period / 1000, hold)
    elif method == "STEP" and bench:
        cycles = meta.get("循环次数")
        counts = meta.get("各段点数")
        levels = meta.get("阶跃序列 / mV")
        if (
            type(cycles) is not int
            or not 1 <= cycles <= 600
            or not counts
            or not 1 <= len(counts) <= 12
            or len(counts) * cycles > 600
        ):
            return
        for c in range(1, cycles + 1):
            for i, (n, v) in enumerate(zip(counts, levels, strict=True), 1):
                yield Span(c, i, n, meta["采样间隔 / s"], v)
    elif method in ("CA", "CC"):
        key = "阶跃序列 / mV" if bench else "阶跃序列 / V vs. Ref."
        levels = meta.get(key)
        if not levels or len(levels) > 320:
            return
        for i, v in enumerate(levels, 1):
            yield Span(1, i, meta["每段点数"], meta["采样间隔 / s"], float(v) * (1 if bench else 1000))


def _matches(method, spans, x, source):
    """Reject incoherent metadata but never take away the original trace."""
    if not spans or not len(x) or len(x) > sum(s.points for s in spans):
        return False
    begin = 0
    elapsed = 0.0
    for span in spans:
        if (
            type(span.points) is not int
            or span.points <= 0
            or not (span.dt > 0 and np.isfinite([span.mv, span.dt]).all())
        ):
            return False
        if begin >= len(x):
            break
        stop = min(begin + span.points, len(x))
        idx = slice(begin, stop)
        order = np.arange(1, stop - begin + 1)
        if not np.allclose(x[idx], elapsed + span.dt * order, rtol=2e-6, atol=1e-10):
            return False
        if method == "SSF":
            level = span.mv + (span.to_mv - span.mv) * order / span.points if span.sweep else span.mv
            controls = {
                "程序段号": span.step,
                "段内点号": order,
                "扫描标志": int(span.sweep),
                "当前点间隔 / ms": span.dt * 1000,
                "设定电位 / mV": level,
            }
        elif method == "STEP":
            controls = {"循环号": span.cycle, "阶跃号": span.step, "名义阶跃电位 / V": span.mv / 1000}
        elif "名义阶跃电位 / V" in source:
            controls = {"名义阶跃电位 / V": span.mv / 1000}
        else:
            controls = {}
        for k, expected in controls.items():
            series = source[k]
            if len(series) < stop or not np.allclose(series[idx], expected, rtol=1e-7, atol=1e-10):
                return False
        elapsed += span.dt * span.points
        begin = stop
    return True


def _schedule(method, meta, x, source, bench):
    try:
        spans = list(_program(method, meta, bench))
        if _matches(method, spans, x, source):
            return spans
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError):
        pass
    return []


def _potential_scale(bench, options):
    if bench:
        return "mV", None
    if options.get("ref"):
        try:
            return "V vs. RHE", reference(options["ref"])
        except (KeyError, TypeError, ValueError):
            pass
    return "V vs. Ref.", None


def _average(y, q, start, stop, dt):
    """If only Q was measured, give a mean from its change, never invent an instantaneous I."""
    if stop <= start:
        return None
    if y is not None:
        return float(np.mean(y[start:stop]) * 1e6)
    change = q[stop - 1] - (q[start - 1] if start else 0.0)
    return float(change * 1e6 / ((stop - start) * dt))


def statistics(items, options):
    if (
        len(items) != 1
        or options.get("recipe")
        or options.get("mode", "raw") not in ("raw", "chargeTime", "ssfSweep", "ssfHold")
    ):
        return None
    name, trace = items[0]
    kind, x, y, _ = trace
    method = getattr(name, "technique", None)
    if method not in ("CA", "CC", "STEP", "SSF") or kind != ("C" if method == "CC" else "t"):
        return None
    meta = getattr(name, "metadata", None) or {}
    source = getattr(name, "source", None) or {}
    bench = internal(name)
    spans = _schedule(method, meta, x, source, bench)
    if not spans or len(y) != len(x) or not np.isfinite(y).all():
        return None
    fraction = options.get("stageTail", "20")
    if str(fraction) not in ("10", "20", "50", "100"):
        raise ValueError("请选择分段末尾的取样比例")
    fraction = int(fraction)
    if method == "SSF":
        q = source.get("阶跃段内累积电量 / C")
        basis = "阶跃段独立累计，扫描段不计"
    else:
        q, basis = charge_series(name, trace)
    if q is None or len(q) < len(x) or not np.isfinite(q[: len(x)]).all():
        return None
    current = source.get("电流 / A") if kind == "C" else y
    if current is not None and (len(current) < len(x) or not np.isfinite(current[: len(x)]).all()):
        return None
    flags = source.get("溢出标志")
    if flags is not None and len(flags) < len(x):
        return None
    unit, shift = _potential_scale(bench, options)
    data = []
    start = 0
    for span in spans:
        if start >= len(x):
            break
        stop = min(start + span.points, len(x))
        count = stop - start
        complete = count == span.points
        wanted = (span.points * fraction + 99) // 100
        overflow = int(np.count_nonzero(flags[start:stop])) if flags is not None else None
        invalid = bool(overflow or (flags is None and meta.get("溢出点数")))
        charge = mean = tail = sigma = None
        if not invalid:
            mean = _average(current, q, start, stop, span.dt)
            if not span.sweep:
                base = q[start - 1] if start and method != "SSF" else 0.0
                charge = float((q[stop - 1] - base) * 1e6)
                if complete:
                    tail = _average(current, q, stop - wanted, stop, span.dt)
                    if wanted > 1 and current is not None:
                        sigma = float(np.std(current[stop - wanted : stop], ddof=1) * 1e6)
        data.append(
            dict(
                cycle=span.cycle,
                step=span.step,
                sweep=span.sweep,
                first=start + 1,
                last=stop,
                t0=float(x[start]),
                t1=float(x[stop - 1]),
                dt=float(span.dt),
                n=count,
                planned=span.points,
                complete=complete,
                level=float(span.mv if bench else span.mv / 1000 + (shift or 0.0)),
                to=span.to_mv,
                rawV=float(span.mv / 1000),
                mean=mean,
                charge=charge,
                tail=tail,
                sigma=sigma,
                tailCount=wanted if tail is not None else None,
                overflows=overflow,
                invalid=invalid,
            )
        )
        start = stop
    return dict(
        method=method,
        unit=unit,
        shift=shift,
        estimated=current is None,
        chargeBasis=basis,
        groups=len(spans),
        cycles=spans[-1].cycle,
        complete=sum(row["complete"] for row in data),
        tailPercent=fraction,
        rows=data,
    )
