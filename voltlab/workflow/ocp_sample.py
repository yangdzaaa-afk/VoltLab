"""Native open-circuit input. Range alerts are observations, not commands."""

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.data import TraceName

from .storage import long_rows


class OpenCircuitData:
    def __init__(self, program, offset):
        self.program = program
        self.offset = offset
        self.columns = [
            f"原码字节 1–{max(2, program['mode'])} / LE",
            "主机收到时间 / s",
            "ADC 校正电压 / V",
            "原厂采样时间 / s",
            "电位提醒方向",
            "累计提醒点数",
        ]
        if offset is not None:
            self.columns.append("方案折算电位 / V vs. RHE")
        self.growth = long_rows.Growth()
        self.rows = np.empty((min(4096, program["points"]), len(self.columns) + 2), dtype=float)
        self.alerts = 0

    def append(self, spec, index, raw, elapsed):
        p = self.program
        if index == len(self.rows) and index < p["points"]:
            self.rows = self.growth.extend(self.rows, p["points"])
        point = spec.sample(raw, index, 0)
        y = point.value
        direction = int(y > p["alertHighV"]) - int(y < p["alertLowV"])
        self.alerts += abs(direction)
        self.rows[index] = (
            (index + 1) * p["interval"],
            y,
            int.from_bytes(raw, "little"),
            elapsed,
            point.volts,
            single((index + 1) * spec.interval),
            direction,
            self.alerts,
            *((y + self.offset,) if self.offset is not None else ()),
        )

    def items(self, title, info, status, count):
        data = self.rows[:count].T.view()
        data.flags.writeable = False
        name = TraceName(title)
        name.technique = "OCPT"
        name.metadata = dict(
            info, 接收状态=status, 有效点数=count, 电位提醒点数=int(data[7][-1]) if count else 0
        )
        name.source = dict(zip(self.columns, data[2:], strict=True))
        return [(name, ("V", data[0], data[1], None))]

    def matches(self, items, count):
        if len(items) != 1:
            return False
        name, (kind, x, y, f) = items[0]
        data = self.rows[:count].T
        return (
            kind == "V"
            and f is None
            and name.technique == "OCPT"
            and long_rows.equal(x, data[0])
            and long_rows.equal(y, data[1])
            and name.metadata.get("电位提醒点数") == self.alerts
            and all(
                long_rows.equal(name.source.get(k, ()), v)
                for k, v in zip(self.columns, data[2:], strict=True)
            )
        )


def verify(native, program, audit, items, envelope, summary, state):
    from dataclasses import asdict
    from types import SimpleNamespace

    from voltlab.acquisition import ocpt_run, trailer
    from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
    from voltlab.experiments import sample_ocp, sample_route
    from voltlab.workflow.incoming import measurement

    name, (_, x, _, _) = items[0]
    n = len(x)
    meta = name.metadata
    trace = meta["样品采集核查"]
    series = trace["series"]
    row = audit["inputPlan"]
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    spec = sample_ocp.channel(native, trace["calibration"]["rows"])
    stop = trailer.inspect(trace["stop"])
    complete = state == "complete"
    count_end = complete and native.count_end
    if count_end:
        ocpt_run.verify_count_end(trace)
    if (
        not 2 <= n <= spec.length
        or complete
        and n != spec.length
        or summary["points"] != n
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
        or trace.get("source") != "sample-usb"
        or trace.get("envelope") != envelope
        or sample_route.checked(binding, row, program) != envelope
        or trace.get("opened") is not True
        or trace.get("closed") is not True
        or trace.get("exit_sequence") != "sent"
        or trace["firmware"]["version"] != "22.02"
        or trace["firmware"]["revision"] != "2022-10-11"
        or meta.get("原码来源") != "sample-usb"
        or meta.get("有效点数") != n
        or meta.get("每点字节数") != spec.size
        or meta.get("计划点数") != spec.length
        or (
            "intervalFactor" in program
            and (
                meta.get("输入间隔 / s") != program["requestedInterval"]
                or meta.get("输入点数") != program["requestedPoints"]
                or meta.get("间隔倍数") != program["intervalFactor"]
                or meta.get("采样间隔 / s") != program["interval"]
                or meta.get("原厂回绕点数") != program.get("wrappedHostPoints")
            )
        )
        or meta.get("实验方案") != row
        or meta.get("测量条件") != measurement(SimpleNamespace(design=row))
        or meta.get("输入方案标度审核") != audit
        or meta.get("开路提醒下限 / V") != program["alertLowV"]
        or meta.get("开路提醒上限 / V") != program["alertHighV"]
        or series.get("spec") != asdict(spec)
        or series.get("received") != n
        or series.get("state") != ("complete" if complete else "cancelled")
        or series.get("request_hex") != native.request.hex()
        or series.get("input_only") is not True
        or series.get("load") != "sample"
        or "rejected" in series
        or trace["stop"]["sent"] != (0 if count_end else 2)
        or stop.marker != (0 if count_end else len(trailer.MARKER))
        or count_end
        and stop.excess
        or stop.missing
        or complete
        and stop.interrupted
    ):
        raise ValueError("开路电位计划、输入状态或结束记录不完整")
    expected = (*native.setup, (native.request, 0), *native.finish)
    steps = trace["steps"]
    if (
        [s["slot"] for s in steps[:4]] != [112, 112, 112, 63]
        or len(steps) != 4 + len(expected)
        or any(s.get("complete") is not True for s in steps)
        or any(
            s["request_hex"] != cmd.hex() or s["slot"] != cmd[0]
            for s, (cmd, _) in zip(steps[4:], expected, strict=True)
        )
    ):
        raise ValueError("开路输入请求或退出序列异常")
    data = OpenCircuitData(dict(program, points=n), audit["referenceOffsetV"])
    try:
        previous = -1
        for i, (word, stamp) in enumerate(
            zip(name.source[data.columns[0]], name.source[data.columns[1]], strict=True)
        ):
            if (
                not 0 <= word < 1 << (8 * spec.size)
                or int(word) != word
                or not np.isfinite(stamp)
                or not stamp >= 0
                or stamp < previous
            ):
                raise ValueError("开路电位原码或接收时间异常")
            raw = int(word).to_bytes(spec.size, "little")
            ocpt_run.validate_counts(raw, spec)
            data.append(spec, i, raw, stamp)
            previous = stamp
        if count_end and series.get("final_input_hex") != raw.hex():
            raise ValueError("开路缓存末点与收尾原码不一致")
        if complete and (stop.excess or "post_stop_input_hex" in series):
            if (
                series.get("post_stop_input_hex") != raw.hex()
                or series.get("final_input_hex") != raw.hex()
                or not ocpt_run.repeated_ocp_word(trace, spec, raw)
            ):
                raise ValueError("开路停止后的额外字与原码或回执不一致")
        if (
            not data.matches(items, n)
            or max(abs(data.rows[:, 1].min()), abs(data.rows[:, 1].max())) >= spec.overflow_at
        ):
            raise ValueError("开路电位原码复算与测量、标度或提醒记录不符")
    finally:
        data.growth.close()
