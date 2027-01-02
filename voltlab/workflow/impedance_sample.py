"""One raw dual-channel window per stored sample, shared by all plotted components."""

from dataclasses import replace

import numpy as np

from voltlab.workflow.components import SpectralComponents, SweepComponents
from voltlab.workflow.storage.waveforms import FIELD

ARRIVAL = "主机收到时间 / s"


class Spectrum:
    def __init__(self, plan, program, audit):
        self.method = plan.method
        self.program, self.audit = program, audit
        self.timed = plan.method == "IMPT"
        self.paged = self.timed and plan.paged
        self.prior_code = None
        self.offset = audit["referenceOffsetV"]
        self.compound = (SweepComponents if plan.method == "IMP" else SpectralComponents)(plan, ARRIVAL)
        self.axis = None if self.timed else iter(plan.positions())
        self.channels = 1 if plan.method == "IMP" else 3

    def metadata(self, info):
        p = self.program
        if self.paged:
            info["分块原始窗"] = True
        info.pop("每点字节数")
        info.pop("采样间隔 / s")
        info.update(
            {
                FIELD: p["windowBytes"],
                "起始电位 / V": p["initialPotentialV"],
                "交流有效值 / mV": p["amplitudeMV"],
                "自动量程": p["automatic"],
                "坐标来源": {
                    "IMP": "原厂实际频点，Nyquist 纵轴为负虚部",
                    "IMPE": "原厂累加的直流偏置，相对实际参比",
                    "IMPT": "主机收到的实际秒数，原厂逻辑时间另存",
                }[self.method],
            }
        )
        if self.method == "IMP":
            mode = self.audit["operationalPlan"]["fields"]["impedance"]
            if mode in ("single", "ft"):
                info["高频测量方式"] = "单频（逐频 FFT）"
                if mode == "ft":
                    info["原方案高频测量方式"] = "傅里叶（旧版逐频设置）"
        if self.method == "IMP" and p["sensitivityAV"] is None:
            info["分段灵敏度 / (A/V)"] = [b["sensitivityAV"] for b in p["bandSettings"]]
        else:
            info["请求灵敏度 / (A/V)"] = p["sensitivityAV"]
        if "lineFrequencyHz" in p:
            info["低频积分工频 / Hz"] = p["lineFrequencyHz"]
            info["同步前计划频率 / Hz"] = p["nominalFrequencyHz"]
        if self.method != "IMP":
            info["设定频率 / Hz"] = p["frequencyHz"][0]
            if p.get("mode") == "phase48":
                info["首窗合成器频率 / Hz"] = p["synthesizedHz"][0]
                info["定频积分工频 / Hz"] = p["lineHz"]
                info["低频周期设置"] = p["phaseCycleSetting"]
            else:
                info["合成器频率 / Hz"] = p["synthesizedHz"][0]
        if p.get("adaptiveGrid"):
            info.update(
                {
                    "计划点数": None,
                    "频点上限": p["points"],
                    "坐标来源": "上一点的实际量程决定工频同步，以实际频点和周期为准",
                }
            )
        if self.timed:
            info.update(
                {
                    "定时策略": "native-timed-window",
                    "保护窗数": p["points"],
                    "计划点数": None,
                    "设定存点间隔 / s": p["spacingSeconds"],
                    "设定逻辑时长 / s": p["durationSeconds"],
                }
            )

    def append(self, spec, series, raw, elapsed):
        i = len(self.compound.frames)
        if self.program.get("mode") == "phase48" and self.method != "IMP":
            spec = replace(spec, code=series["range_code"], prior=series["phase_prior"])
        elif self.program.get("adaptiveGrid"):
            spec = spec.at_gain(series["range_code"], self.prior_code or spec.prior_code)
        elif self.program["automatic"]:
            spec = replace(spec, code=series["range_code"])
        point = spec.sample(raw, i + 1)
        if self.timed:
            event = series["timed_windows"][-1]
            if not event["stored"] or elapsed != event["received_s"]:
                raise ValueError("定时阻抗的交付时钟与原始窗不符")
            self.compound.append(i, elapsed, point, raw, elapsed, native_time=event["native_seconds"])
        elif self.program.get("adaptiveGrid"):
            self.compound.append(i, next(self.axis), point, raw, elapsed, tone=spec.tone(i + 1))
            self.prior_code = spec.code
        else:
            self.compound.append(i, next(self.axis), point, raw, elapsed)

    def items(self, title, info, status, n):
        items = self.compound.items(title, n, dict(info, 接收状态=status, 有效点数=n))
        for j, (name, (_, x, _, _)) in enumerate(items):
            if j:
                # Keep large timing receipts and unselected raw windows only once.
                name.metadata.pop("样品采集核查", None)
            if self.method == "IMPE" and self.offset is not None:
                name.source["方案折算电位 / V vs. RHE"] = x + self.offset
        return items

    def matches(self, items):
        expected = self.items("", {}, "", len(self.compound.frames))
        if len(items) != len(expected):
            return False
        for (name, data), (ref, values) in zip(items, expected):
            if (
                data[0] != values[0]
                or name.technique != self.method
                or name.frames != ref.frames
                or name.metadata.get("通道") != ref.metadata.get("通道")
                or any(not np.array_equal(a, b) for a, b in zip(data[1:], values[1:]))
                or any(not np.array_equal(name.source.get(k), v) for k, v in ref.source.items())
            ):
                return False
        return True
