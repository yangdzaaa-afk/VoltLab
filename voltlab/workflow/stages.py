"""Potential step statistics, restricted to samples actually present in the trace."""

from bisect import bisect_left, bisect_right
from itertools import accumulate

import numpy as np

from voltlab.data.bench import internal
from voltlab.data.potential_program import Span, parse
from voltlab.data.reference import reference
from voltlab.experiments.thresholds import charge_series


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
        for i, (n, v) in enumerate(zip(counts, levels, strict=True), 1):
            yield Span(1, i, n, meta["采样间隔 / s"], v)
    elif method in ("CA", "CC"):
        key = "阶跃序列 / mV" if bench else "阶跃序列 / V vs. Ref."
        levels = meta.get(key)
        if not levels or len(levels) > 320:
            return
        for i, v in enumerate(levels, 1):
            yield Span(1, i, meta["每段点数"], meta["采样间隔 / s"], float(v) * (1 if bench else 1000))


def _matches(method, spans, x, source, rtol):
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
        if not np.allclose(x[idx], elapsed + span.dt * order, rtol=rtol, atol=1e-10):
            return False
        if method == "SSF":
            level = span.levels(order)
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
        elapsed += span.seconds
        begin = stop
    return True


class _Segments:
    """Index one repetition, so a 10,000-cycle run does not allocate 120,000 spans."""

    def __init__(self, rows, cycles, length):
        self.rows = rows
        self.cycles = cycles
        self.ends = list(accumulate(s.points for s in rows))
        self.size = self.ends[-1]
        complete, last = divmod(length, self.size)
        self.total = cycles * len(rows)
        self.complete = complete * len(rows) + bisect_right(self.ends, last)
        # End positions are exclusive. A prefix ending on a boundary must not
        # open a new segment with zero samples.
        self.received = complete * len(rows) + (bisect_left(self.ends, last) + 1 if last else 0)

    def parts(self, begin, end):
        for i in range(begin, min(end, self.received)):
            c, j = divmod(i, len(self.rows))
            span = self.rows[j]
            start = c * self.size + (self.ends[j - 1] if j else 0)
            yield c + 1, span, start

    def same_repetitions(self, x, source, rtol):
        if len(x) <= self.size:
            return True
        # Only STEP can repeat. Compare the remaining readings, including
        # an unfinished last cycle, to the validated first cycle in bounded chunks.
        period = sum(s.seconds for s in self.rows)
        keys = ("阶跃号", "名义阶跃电位 / V", "循环号")
        if any(len(source[k]) < len(x) for k in keys):
            return False
        for begin in range(self.size, len(x), 65536):
            end = min(len(x), begin + 65536)
            cycle, pos = np.divmod(np.arange(begin, end), self.size)
            if not np.allclose(x[begin:end], x[pos] + cycle * period, rtol=rtol, atol=1e-10):
                return False
            if not np.array_equal(source["循环号"][begin:end], cycle + 1):
                return False
            for k in keys[:2]:
                if not np.array_equal(source[k][begin:end], source[k][pos]):
                    return False
        return True


def _schedule(method, meta, x, source, bench):
    try:
        if not bench and "分段时序" in meta:
            plan = parse(method, meta["分段时序"])
            rows, cycles = plan.rows, plan.cycles
        else:
            rows = list(_program(method, meta, bench))
            cycles = meta["循环次数"] if method == "STEP" and bench else 1
        if not rows or any(type(s.points) is not int or s.points <= 0 for s in rows):
            return None
        segments = _Segments(rows, cycles, len(x))
        # Only the synthetic timeline is generated entirely in double precision.
        # A binary32 instrument time needs its original tolerance.
        rtol = 5e-15 if not bench and "分段时序" in meta else 2e-6
        if (
            len(x) <= cycles * segments.size
            and _matches(method, rows, x[: segments.size], source, rtol)
            and segments.same_repetitions(x, source, rtol)
        ):
            return segments
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError):
        pass
    return None


def _potential_scale(bench, options):
    if bench:
        return "mV", None
    if options.get("basis") == "original":
        return "V vs. Ref.", None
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


PAGE_SIZE = 100


class StageReport(dict):
    """A preview can retain an immutable prefix for the detail sheet without sending every row."""

    page = None


def statistics(items, options, *, preview=False):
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

    def page(begin, end):
        data = []
        for cycle, span, start in spans.parts(begin, end):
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
                    cycle=cycle,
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
                    to=span.to_mv if bench or not span.sweep else span.to_mv / 1000 + (shift or 0.0),
                    rawV=float(span.mv / 1000),
                    rawToV=span.to_mv / 1000 if span.sweep else None,
                    mean=mean,
                    charge=charge,
                    tail=tail,
                    sigma=sigma,
                    tailCount=wanted if tail is not None else None,
                    overflows=overflow,
                    invalid=invalid,
                )
            )
        return data

    paged = preview and spans.received > PAGE_SIZE
    result = StageReport(
        method=method,
        unit=unit,
        shift=shift,
        estimated=current is None,
        chargeBasis=basis,
        groups=spans.total,
        cycles=spans.cycles,
        complete=spans.complete,
        received=spans.received,
        paged=paged,
        tailPercent=fraction,
        rows=page(spans.received - 6 if paged else 0, spans.received),
    )
    if paged:
        result.page = page
    return result
