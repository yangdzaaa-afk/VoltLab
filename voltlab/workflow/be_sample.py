"""Separate, restartable BE stage clocks with one lossless source column per conversion."""

import numpy as np

from voltlab.acquisition.checks import be_history
from voltlab.acquisition.decoders.adc import single
from voltlab.data import TraceName, phases
from voltlab.experiments.sample_be import requested_clock

from . import record_quality, sample_bytes
from .storage import long_rows


def labels(timing, automatic, subtract, area, offset):
    result = [
        "接收序号",
        "累计时间 / s",
        "主机收到时间 / s",
        "原厂累加时间 / s",
        "接收累积电量 / C",
        "首组电流和 / A",
        "设定电位 / V",
    ]
    if subtract:
        result.extend(["残余电流 / A", "背景取点数", "扣除电量 / C", "净电量 / C"])
    if area is not None:
        result.append("方案折算电流密度 / (mA/cm²)")
    if offset is not None:
        result.append("设定电位 / V vs. RHE")
    size = timing.width + int(automatic)
    for i in range(timing.group):
        result.extend(
            [f"原码字节 {i * size + 1}–{(i + 1) * size} / LE", f"量程码 {i + 1}", f"电流 {i + 1} / A"]
        )
    return result


def row(point, elapsed, program, timing, area, offset):
    prior = 0 if point.pre else program["prePoints"]
    voltage = program["preV"] if point.pre else program["mainV"]
    # Binary32 products can repeat after millions of windows. Preserve the
    # original accumulated cutoff clock separately in point.elapsed.
    t = point.index * timing.spacing
    if point.index <= 2**23:
        t = single(t)
    values = [
        t,
        point.current,
        prior + point.index,
        single(prior * be_history.PRE.interval) + t,
        elapsed,
        point.elapsed,
        point.charge,
        point.first,
        voltage,
    ]
    if prior:
        correction = point.background * t
        values.extend([point.background, point.background_count, correction, point.charge - correction])
    if area is not None:
        values.append(point.current * 1000 / area)
    if offset is not None:
        values.append(voltage + offset)
    size = timing.width + int(program["automatic"])
    for i in range(timing.group):
        word = point.raw[i * size : (i + 1) * size]
        values.extend([int.from_bytes(word, "little"), point.codes[i], point.currents[i]])
    return values


class ElectrolysisData:
    def __init__(self, program, audit, area):
        self.program, self.area, self.offset = program, area, audit["referenceOffsetV"]
        self.timings = [requested_clock(audit["operationalPlan"]["fields"])]
        self.lengths = (program["guardPoints"],)
        if program["prePoints"]:
            self.lengths = (program["prePoints"], *self.lengths)
            self.timings.insert(0, be_history.PRE)
        self.counts = [0] * len(self.lengths)
        self.labels = [
            labels(t, program["automatic"], bool(i), area, self.offset)
            for i, t in enumerate(self.timings)
        ]
        self.growth = [long_rows.Growth() for _ in self.lengths]
        self.rows = [
            np.empty((min(n, 256), 2 + len(lab)))
            for n, lab in zip(self.lengths, self.labels, strict=True)
        ]

    def append(self, point, elapsed):
        j = 0 if point.pre else len(self.rows) - 1
        n = self.counts[j]
        if n + 1 != point.index or n >= self.lengths[j] or j and self.counts[0] != self.lengths[0]:
            raise ValueError("电解阶段或采样顺序异常")
        a = self.rows[j]
        if n == len(a):
            # A long guard is a ceiling, never preallocate that many samples.
            self.rows[j] = a = self.growth[j].extend(a, self.lengths[j])
        a[n] = row(point, elapsed, self.program, self.timings[j], self.area, self.offset)
        self.counts[j] += 1

    def items(self, title, info, status, counts):
        result = []
        for j, n in enumerate(counts):
            pre = j + 1 < len(counts)
            label = "预电解" if pre else "正式电解"
            name = TraceName(f"{title} · {label}")
            name.technique = "BE"
            t = self.timings[j]
            size = (t.width + int(self.program["automatic"])) * t.group
            name.metadata = dict(
                info,
                接收状态=status,
                有效点数=n,
                计划点数=self.lengths[j] if pre else None,
                每点字节数=size,
                电解阶段=label,
                通道=label,
                每组读数=t.group,
                预电解点数=self.program["prePoints"],
                采样模式=t.width,
                累积除数=t.divider,
                **{
                    "记录间隔 / s": t.spacing,
                    "采样间隔 / s": t.spacing,
                    "原始间隔 / s": t.interval,
                    "阶段起点 / s": single(
                        (self.program["prePoints"] if j else 0) * be_history.PRE.interval
                    ),
                },
            )
            if not pre:
                name.metadata.update(
                    结束方式=record_quality.be_ending(self.program),
                    保护点数=self.lengths[j],
                )
            a = self.rows[j][:n].T.view()
            a.flags.writeable = False
            name.source = dict(zip(self.labels[j], a[2:], strict=True))
            result.append((name, ("t", a[0], a[1], None)))
        return result

    def matches(self, items):
        if len(items) != len(self.lengths):
            return False
        for i, (nm, (_, x, y, _)) in enumerate(items):
            actual = [x, y, *[nm.source[k] for k in self.labels[i]]]
            if any(
                not long_rows.equal(col, self.rows[i][: self.counts[i], k])
                for k, col in enumerate(actual)
            ):
                return False
        return True

    def words(self):
        return [
            [a[:n, i + 2].tolist() for i, k in enumerate(lab) if sample_bytes.WORD.fullmatch(k)]
            for n, a, lab in zip(self.counts, self.rows, self.labels, strict=True)
        ]


def validate(items, *, complete):
    from .phase_report import verify_background

    if len(items) not in (1, 2) or not all(phases.sample_electrolysis(n) for n, _ in items):
        raise ValueError("BE 样品阶段不完整")
    before = items[0][0].metadata["预电解点数"]
    if type(before) is not int or before < 0 or bool(before) != (len(items) == 2):
        raise ValueError("预电解点数与通道不符")
    for j, (name, (kind, x, y, _)) in enumerate(items):
        meta = name.metadata
        pre = j + 1 < len(items)
        n = len(x)
        prior = before if j else 0
        if (
            kind != "t"
            or meta["电解阶段"] != ("预电解" if pre else "正式电解")
            or meta["预电解点数"] != before
            or len(y) != n
            or pre
            and (n > before or (complete or len(items[-1][1][1])) and n != before)
            or not pre
            and (n > meta["保护点数"] or complete and n < 2)
        ):
            raise ValueError("BE 记录窗时钟、阶段或接收顺序异常")
        src = name.source
        for start in range(0, n, 32768):
            stop = min(start + 32768, n)
            sl = slice(start, stop)
            order = np.arange(start + 1, stop + 1)
            expected = order * meta["记录间隔 / s"]
            legacy = order <= 2**23
            expected[legacy] = expected[legacy].astype("f4")
            if (
                not np.array_equal(src["接收序号"][sl], prior + order)
                or not np.array_equal(x[sl], expected)
                or not np.array_equal(
                    src["累计时间 / s"][sl], single(prior * be_history.PRE.interval) + x[sl]
                )
            ):
                raise ValueError("BE 记录窗时钟、阶段或接收顺序异常")
            if prior:
                bg = src["残余电流 / A"]
                count = src["背景取点数"]
                correction = bg[sl] * x[sl]
                if (
                    not np.all(bg[sl] == bg[0])
                    or not np.all(count[sl] == count[0])
                    or not np.array_equal(correction, src["扣除电量 / C"][sl])
                    or not np.array_equal(src["接收累积电量 / C"][sl] - correction, src["净电量 / C"][sl])
                ):
                    raise ValueError("BE 扣背景或净电量不一致")
    verify_background(items)
