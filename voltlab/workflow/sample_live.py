"""Record independent sample ADC acquisition in the ordinary desktop workspace."""

import json
from copy import deepcopy
from hashlib import sha256
from threading import Event, Lock, Thread
from time import monotonic
from types import SimpleNamespace

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.paired_adc import VOLTAGE, conversion_width
from voltlab.data import TraceName
from voltlab.experiments import continuous_pause, cv_reverse, runtime_origin, sample_route
from voltlab.workflow import (
    be_sample,
    current_sample,
    ecn_sample,
    impedance_sample,
    ocp_sample,
    psa_sample,
    pulse_sample,
    run_control,
    sample_bytes,
    ssf_sample,
)
from voltlab.workflow.incoming import attach_measurement, offline_profile
from voltlab.workflow.sessions import Recorder, describe_items, load
from voltlab.workflow.storage import long_rows, window_log
from voltlab.workflow.streaming import Stream


class SampleStream(Stream):
    def __init__(self, row, binding, port, envelope, *, settings, folder=None):
        self.native, self.program, self.audit = sample_route.resolve(row)
        self.binding, self.port, self.envelope = binding, port, deepcopy(envelope)
        self.trace = {}
        self._digest = sha256()
        self.label = (
            "样品 USB 传输回放（非实机）" if binding.origin == "sample-transport-replay" else "样品 USB"
        )
        self.sample_name = row["name"]
        self.spec = None
        # The acquisition thread writes successive immutable rows; the writer
        # takes a short count snapshot and never holds this lock during I/O.
        self._point_lock = Lock()
        self._updated, self._calibrated, self._armed, self._abort = (Event() for _ in range(4))
        self.count = 0
        self.charge = 0.0
        self.native_time = 0.0
        self.method = self.program["method"]
        self.origins = None
        self.reverse = None
        self.manual_pause = None
        self.operator_stop = (
            run_control.OperatorStop(envelope["maxCurrentA"]) if self.method in ("i-t", "BE") else None
        )
        self._rule_changed = Event()
        self.linear = self.program.get("control") == sample_route.sample_linear.CONTROL
        self.scan = self.method in ("CV", "LSV") or self.linear
        self.steps = self.program.get("control") == "potential-steps"
        fields = self.audit["operationalPlan"]["fields"]
        self.bulk = None
        self.stripping = None
        self.spectrum = None
        self.journal = window_log.Journal() if self.program.get("windowJournal") else None
        self.pulses = None
        self.mixed = None
        self._preview_until = 0.0
        if self.program.get("control") == "impedance":
            self.spectrum = impedance_sample.Spectrum(self.native, self.program, self.audit)
            self.interval = self.program["interval"]
        elif (
            self.method in ("BE", "SSF", "PSA")
            or self.linear
            or self.steps
            or self.program.get("control") in sample_route.sample_pulse.CONTROLS
        ):
            self.interval = self.program["interval"]
        else:
            self.interval = float(fields["si"]) / float(fields["v"]) if self.scan else float(fields["dt"])
        self.area = float(row["area"]) if str(row.get("area", "")).strip() else None
        self.current = None
        self.ocp = None
        self.noise = None
        self.matrix = None
        self.growth = long_rows.Growth()
        if self.method == "PSA":
            self.stripping = psa_sample.StrippingData(self.program, self.audit, self.area)
            self.width, self.words = self.stripping.width, 1
        elif self.method == "BE":
            self.bulk = be_sample.ElectrolysisData(self.program, self.audit, self.area)
            self.width, self.words = (
                self.program["mode"] + int(self.program["automatic"]),
                self.program["group"],
            )
        elif self.spectrum:
            self.width, self.words = self.spectrum.compound.size, 0
        elif self.program.get("control") in sample_route.sample_pulse.CONTROLS:
            self.pulses = pulse_sample.PulseData(self.native, self.program, self.audit)
            self.width, self.words = self.pulses.compound.size, 1
        elif self.method == "SSF":
            self.mixed = ssf_sample.MixedData(self.native, self.audit)
            self.width, self.words = 0, 0
        elif self.method == "ECN":
            self.noise = ecn_sample.NoiseData(self.program, self.area)
            self.width, self.words = 5, self.noise.channels
        elif self.method == "OCPT":
            self.interval = self.program["interval"]
            self.width, self.words = max(2, self.native.timing.mode), 1
            self.ocp = ocp_sample.OpenCircuitData(self.program, self.audit["referenceOffsetV"])
        elif self.program.get("control") == "current":
            # Keep the entered decimal precision, as in the planned time axis.
            self.interval *= self.program.get("intervalFactor", 1)
            self.current = current_sample.CurrentData(
                self.program, self.interval, self.audit["referenceOffsetV"], self.area
            )
            self.width, self.words = current_sample.width(self.program), 1
        else:
            mode = self.native.timing.mode
            inputs = 2 if self.program.get("auxiliaryVoltage") else 1
            if self.method in ("CV", "LSV", "i-t", "CA"):
                self.width = conversion_width(self.method, mode) // inputs
            else:
                self.width = 3 if mode == 14 else mode
            self.words = self.native.reads * inputs
            self.extra_start = 14 if self.steps else 13 if self.scan else 9
            self.voltage_column = self.extra_start + self.words - 1
            columns = self.voltage_column + int(bool(self.program.get("auxiliaryVoltage")))
            n = self.native.timing.count
            self.matrix = np.empty((min(n, 4096) if self.method == "i-t" else n, columns))
        self.phases = self.current or self.bulk or self.stripping
        self.names = [
            f"原码字节 {i * self.width + 1}–{(i + 1) * self.width} / LE" for i in range(self.words)
        ]
        self.info = {
            "格式": "VoltLab 样品 USB",
            "来源": self.label,
            "原码来源": binding.origin,
            "硬件验收": False,
            "实验方案": deepcopy(row),
            "输入方案标度审核": deepcopy(self.audit),
            "采样间隔 / s": self.interval,
            "坐标来源": "方案间隔乘以序号；另存接收时钟和原厂累加时间",
            "电流方向": "氧化为正",
            "每点字节数": self.width * self.words,
            "计划点数": self.program["points"],
            "电流检查限值 / A": envelope["maxCurrentA"],
        }
        if self.spectrum:
            self.spectrum.metadata(self.info)
        elif self.noise:
            self.info.update(
                噪声通道=self.noise.signals,
                坐标来源="物理采样间隔乘以序号，另存原厂累加时间与主机接收时间",
                电压说明="电压噪声是补偿后的波动量，不加参比偏移或基线",
                静置秒数=self.native.quiet,
                电位增益=self.native.gain,
            )
            if "I" in self.noise.signals:
                self.info["灵敏度 / (A/V)"] = self.program["sensitivity"]
            else:
                self.info.pop("电流方向")
                self.info.pop("电流检查限值 / A")
        elif self.ocp:
            if self.program.get("intervalFactor"):
                self.info["输入间隔 / s"] = self.program["requestedInterval"]
                self.info["输入点数"] = self.program["requestedPoints"]
                self.info["间隔倍数"] = self.program["intervalFactor"]
                if "wrappedHostPoints" in self.program:
                    self.info["原厂回绕点数"] = self.program["wrappedHostPoints"]
            self.info.pop("电流方向")
            self.info.pop("电流检查限值 / A")
            self.info.update(
                {
                    "坐标来源": "开路实测电位，相对实际参比",
                    "开路提醒下限 / V": self.program["alertLowV"],
                    "开路提醒上限 / V": self.program["alertHighV"],
                    "提醒说明": "−1 低于下限，+1 高于上限。仅提醒，不控制电极。",
                }
            )
        elif self.stripping:
            self.info.update(
                坐标来源="沉积为主机读数开始时刻，溶出为仪器采样时钟。两段独立计时。",
                电流说明="只在沉积阶段测电流，溶出阶段保存实测电位与设定电流。",
                电量说明="原厂监测电量与首末读数间积分分列，不推算首点前电流。",
                **{
                    "沉积时长 / s": self.program["depositionSeconds"],
                    "沉积电位 / V": self.program["depositionV"],
                    "终止电位 / V": self.program["endpointV"],
                    "溶出保护时长 / s": self.program["guardSeconds"],
                },
            )
        elif self.bulk:
            self.info.update(
                坐标来源="两阶段各自从零计时，每点为完整记录窗平均，另存每次转换与主机接收时间",
                自动量程=self.program["automatic"],
                截止依据="主段原始电量或相对首窗的电流比。扣背景仅供分析。",
            )
            if "timeLimitS" in self.program:
                self.info["正式电解运行时间 / s"] = self.program["timeLimitS"]
                self.info["截止依据"] = (
                    "主段逐次累计时间、原始电量或相对首窗的电流比，逐窗判断。扣背景仅供分析。"
                )
            if not self.program["automatic"]:
                self.info["灵敏度 / (A/V)"] = 10.0**-self.native.main.range_code
        elif self.current:
            self.info.update(
                坐标来源="各通道独立计时，另存全程累计采样时间和接收时钟",
                保持通道=bool(self.program["holdPoints"]),
                控制电流说明=(
                    "同步监视列按原厂标度 A 记录，与设定电流分列，不参与电量积分。"
                    if self.program.get("controlCurrent")
                    else "设定电流为方案值，电位为实测值。仅电位保持时测电流。"
                ),
                结束方式="电位换向" if self.program["variable"] else "按计划结束",
                总保护点数=self.native.timing.count,
            )
            if self.program.get("intervalFactor"):
                self.info["输入间隔 / s"] = self.program["requestedInterval"]
                self.info["间隔倍数"] = self.program["intervalFactor"]
                self.info["坐标来源"] = "原厂倍增后的采样间隔乘以序号，另存接收时钟和原厂累加时间"
        else:
            self.info["名义设定电位 / V"] = float(fields["ei"])
            self.info["灵敏度 / (A/V)"] = float(fields["sens"])
        if self.pulses:
            self.info.update(
                坐标来源="原厂阶梯坐标，相对实际参比，非端子实测电位",
                电流保护="逐个采样分量检查，保存原码和分量电流",
                **{"扫描步长 / mV": self.program["incrementMV"]},
            )
            if self.program.get("openPhases"):
                self.info["每周期开路段序号"] = self.program["openPhases"]
                self.info["开路说明"] = (
                    "标记段不施加所列电位，接通和静置仍有电位设定"
                    if self.pulses.timed
                    else "每周期的基底开路，接通和静置仍有电位设定，两个脉冲均采样"
                )
            if self.method in ("DPV", "NPV", "DNPV"):
                self.info["输入采样窗 / µs"] = round(float(fields["sample"]) * 1e6)
                self.info["实际积分窗 / µs"] = self.program["integrationUS"]
                if self.program.get("correctedWindowUS"):
                    self.info["采样窗修正"] = "原厂 510 µs 计数缺失，使用四字节模式积分 255 次"
            if self.method == "SWV":
                self.info["输入频率 / Hz"] = float(fields["freq"])
                self.info["定时器折算频率 / Hz"] = self.program["clockHz"]
                self.info["定时器半周期 / s"] = self.program["halfPeriodS"]
            if self.pulses.hmv:
                self.info.update(
                    转速表="零转速，RDE 接口空置，无电机转速反馈",
                    坐标来源="逐步递增或递减的设定电位，相对实际参比",
                    电流方向="第一半周期与第二半周期之差的一半，另存两段校正电流",
                )
                self.info["调制频率 / Hz"] = self.program["modulationHz"]
                self.info["每步周期数"] = self.program["cycles"]
            if self.pulses.fourier is not None:
                from voltlab.data.fourier import Sampling

                g = self.pulses.fourier
                self.info.update(Sampling(g.points, g.frequency, g.count, g.segments).metadata())
                self.info.update(
                    坐标来源="按采集点号计算直流偏置，不含正弦激励。使用完整周期计算谐波。",
                    电流方向="采集负号 · FTACV",
                    电流保护="逐点检查原始电流和 ADC 过载",
                )
                self.info["时钟折算频率 / Hz"] = self.program["clockHz"]
                self.info["正弦幅度 / mV"] = self.program["pulseMV"]
            if self.pulses.sine:
                if self.program["automatic"]:
                    self.info.pop("灵敏度 / (A/V)")
                    self.info["自动量程"] = True
                    self.info["扫描起始灵敏度 / (A/V)"] = 1e-3
                    if self.program.get("quietSeconds"):
                        self.info["静置灵敏度 / (A/V)"] = 10.0**-self.native.quiet_code
                self.info.update(
                    {
                        "请求频率 / Hz": self.program["frequencyHz"],
                        "时钟折算频率 / Hz": self.program["clockHz"],
                        "交流振幅 / mV": self.program["pulseMV"],
                        "每点平均周期数": self.program["averagedCycles"],
                        "锁相通道": "幅值、同相、正交，共用每点 24 字节原码",
                        "电流保护": "按四组相位平均值和两个辅助读数核对。主机保护不能覆盖采样间隙",
                    }
                )
            if self.pulses.timed:
                self.info["坐标来源"] = (
                    "第三脉冲阶梯设定，相对实际参比"
                    if self.program["incrementMV"]
                    else "原厂逐周期累加时间"
                )
                if not self.program["incrementMV"]:
                    self.info.pop("扫描步长 / mV")
                self.info["各段时长 / s"] = self.program["seconds"]
                self.info["各段数字设定电位 / V"] = self.program["levelsV"]
                self.info["采样段序号"] = self.program["measured"]
                if self.pulses.integrated:
                    self.info.update(
                        坐标来源="周期序号乘以原厂单精度周期时长",
                        电量来源="各窗累计按积分平均电流和编码窗长计算，整周期折算另列，窗外电流未知",
                        积分窗计数=self.program["integrationTicks"],
                    )
                    self.info["积分窗长 / s"] = self.program["integrationS"]
        if self.mixed:
            self.info.pop("每点字节数")
            self.info.pop("采样间隔 / s")
            self.info.update(
                分段时序=ssf_sample.schedule(self.native, self.program),
                坐标来源="时间为各段采样时钟累计，原厂扫描电位与实际下发的数字设定值单独保存",
                原码说明="每点按本点字节数和原码个数恢复小端字，未使用的列补零",
                电量说明="阶跃电量各段独立累计，扫描段不累计。设定电位未经独立端子测量。",
            )
        if self.steps:
            self.info.update(
                坐标来源="原厂阶跃采样时钟，电位列为 DAC 数字设定值，非端子实测",
                阶跃段数=self.program["segments"],
                循环次数=self.program["cycles"],
            )
            if "actualDurationsS" in self.program:
                self.info["输入阶跃时长 / s"] = self.program["requestedDurationsS"]
                self.info["执行阶跃时长 / s"] = self.program["actualDurationsS"]
        if "quietSeconds" in self.program:
            self.info["静置时间 / s"] = self.program["quietSeconds"]
            if "quietSensitivityAV" in self.program:
                self.info["静置灵敏度 / (A/V)"] = self.program["quietSensitivityAV"]
            self.info["静置说明"] = (
                "溶出前静置，无电流采样。"
                if self.stripping
                else "起始电位下监测电流，静置读数不计入正式曲线、时间和电量。"
            )
        if self.scan:
            self.info["坐标来源"] = cv_reverse.SCAN_SOURCE
            self.info["扫描步长 / mV"] = float(fields["si"])
            if self.linear:
                self.info["扫描段数"] = self.program["segments"]
                self.info["每段点数"] = self.program["pointsPerLeg"]
                if self.method == "SCV":
                    self.info["阶梯周期 / s"] = self.program["periodS"]
                    self.info["采样窗 / s"] = self.program["sampleWindowS"]
                else:
                    self.info["扫速 / (mV/s)"] = float(fields["slow"])
                    self.info["折返停留 / s"] = self.program["vertexHoldS"]
            else:
                self.info["扫速 / (mV/s)"] = float(fields["v"])
            self.info["自动量程"] = self.program["automatic"]
            if self.info["自动量程"]:
                self.info.pop("灵敏度 / (A/V)")
        if binding.origin == "sample-transport-replay":
            self.info["时钟说明"] = "回放时钟不是实机时钟"
        source = SimpleNamespace(
            items=self._items("等待采集"),
            method=self.method,
            design=deepcopy(row),
            origin=binding.origin,
            planned=self.program["points"],
            sample_bytes=self.width * self.words
            if self.pulses or self.noise or self.program.get("auxiliaryVoltage")
            else self.width,
            path=None,
        )
        if self.bulk or self.stripping:
            source.phased, source.lengths = True, self.phases.lengths
        elif self.current and self.program["holdPoints"]:
            source.phased, source.lengths = True, self.current.lengths
        profile, _ = offline_profile(
            source,
            settings,
            has_potential=self.scan
            or self.pulses is not None
            and self.pulses.compound.kind == "E"
            or self.current is not None
            or self.method in ("IMPE", "OCPT", "PSA"),
        )
        super().__init__(
            source,
            dict(settings, **profile, conditionsFrom=deepcopy(row), sample=self.sample_name),
            folder=folder,
            follow_phase=bool(
                (self.bulk and self.program["prePoints"] or self.stripping and self.native.depositing)
                and profile.get("mode", "raw") == "raw"
                and not profile.get("recipe")
            ),
        )
        self.preview_deferred = False
        self.waiting = "正在核对固件与标定"
        self.thread.daemon = False

    def _window_progress(self, reading, current=None):
        if type(reading) is not bool:
            return self._hold_progress(reading, current)
        self._preview_until = monotonic() + 0.30 if reading else 0.0

    def defer_preview(self, state):
        # Never schedule a new chart render inside the final short receive
        # window. Polling, live values, recording and operator stop stay active.
        remaining = (self.total - self.count) * self.interval
        if self.mixed:
            remaining = self.program["acquisitionSeconds"] - self.mixed.clock
        self.preview_deferred = state == "running" and (
            self._cancel()
            or self.count >= self.total
            or (
                self.scan
                or self.pulses is not None
                or self.ocp is not None
                or self.mixed is not None
                or self.noise is not None
            )
            and self.count >= 2
            and remaining <= 0.15
            or self.spectrum is not None
            and monotonic() >= self._preview_until
        )
        return self.preview_deferred

    def _counts(self):
        with self._point_lock:
            if self.spectrum or self.pulses or self.noise:
                return [self.count] * (self.spectrum or self.pulses or self.noise).channels
            return self.phases.counts.copy() if self.phases else [self.count]

    def _items(self, status, *, counts=None):
        if counts is None:
            counts = self._counts()
        title = self.sample_name + " · " + self.method + " · " + self.label
        if self.spectrum or self.ocp or self.pulses or self.mixed or self.noise:
            items = (self.spectrum or self.ocp or self.pulses or self.mixed or self.noise).items(
                title, self.info, status, counts[0]
            )
            return attach_measurement(items, getattr(self, "measurement", None))
        if self.phases:
            items = self.phases.items(title, self.info, status, counts)
            return attach_measurement(items, getattr(self, "measurement", None))
        count = counts[0]
        name = TraceName(title)
        name.technique = self.method
        name.metadata = dict(self.info, 接收状态=status, 有效点数=count)
        a = self.matrix[:count].T.view()
        a.flags.writeable = False
        name.source = {
            self.names[0]: a[2],
            "主机收到时间 / s": a[3],
            "ADC 校正电压 / V": a[4],
            "接收累积电量 / C": a[5],
            "原厂累加时间 / s": a[6],
            "接收序号": a[7],
        }
        if self.linear:
            del name.source["接收累积电量 / C"]
            name.source["名义采样时间 / s"] = name.source.pop("原厂累加时间 / s")
        if self.area:
            name.source["方案折算电流密度 / (mA/cm²)"] = a[8]
        if self.scan:
            name.source["扫描段号"] = a[9]
            name.source["实际灵敏度 / (A/V)"] = a[10]
            if self.program["automatic"]:
                name.source["量程码"] = a[11]
            if self.audit["referenceOffsetV"] is not None:
                name.source["方案折算电位 / V vs. RHE"] = a[12]
        for index, label in enumerate(self.names[1:]):
            name.source[label] = a[self.extra_start + index]
        if self.program.get("auxiliaryVoltage"):
            name.source[VOLTAGE] = a[self.voltage_column]
        if self.steps:
            name.source.update({"循环序号": a[9], "阶跃序号": a[10], "设定电位 / V": a[11]})
            if self.audit["referenceOffsetV"] is not None:
                name.source["方案折算电位 / V vs. RHE"] = a[12]
            if self.method == "CC":
                name.source["电流 / A"] = a[13]
        kind = "C" if self.method == "CC" else "E" if self.scan else "t"
        items = [(name, (kind, a[0], a[1], None))]
        return attach_measurement(items, getattr(self, "measurement", None))

    def _ready(self, spec):
        self.spec = spec
        if self.method == "i-t" and runtime_origin.available(spec):
            self.origins = runtime_origin.Origins()
        if self.steps:
            actual = self.trace.get("step_levels", {})
            self.positions = sample_route.sample_steps.positions({**self.program, **actual})
            if actual:
                self.info["各段数字设定电位 / V"] = actual["levelsV"]
        if self.scan:
            if "scan_levels" in self.trace:
                self.info["扫描数字设定（实际参比）"] = dict(self.trace["scan_levels"])
            fields = self.audit["operationalPlan"]["fields"]
            if self.program.get("openCircuitCenter"):
                center = self.trace["lsv_center"]["potential_V"]
                start, end = sample_route.lsv_center.bounds(fields, center)
                fields = dict(fields, ei=start, ef=end)
                self.info.update({"实测开路电位 / V": center, "居中起点 / V": start, "居中终点 / V": end})
            self.axis, self.first, self.span = sample_route.sample_linear.coordinates(
                spec, fields, sample_route.scan_bounds(fields)
            )
            if cv_reverse.available(spec, fields):
                self.reverse = cv_reverse.Control(self.axis, fields)
        if self.method in ("CV", "LSV", "i-t") and continuous_pause.available(
            spec, self.audit["operationalPlan"]["fields"]
        ):
            self.manual_pause = continuous_pause.Control(spec, self.reverse, self._rule_changed)
        if self.program.get("auxiliaryVoltage") or self.program.get("controlCurrent"):
            self.info.update(
                {
                    "辅助 ADC 零点 / V": spec.aux_zero,
                    "辅助 ADC 增益": spec.aux_gain,
                    "辅助输入": "同步控制电流监视，原厂标度 A，不代替设定电流，不计入电量"
                    if self.program.get("controlCurrent")
                    else "同步外部电压，不做参比换算，不计入电量",
                }
            )
        self.info.update(
            {
                "ADC 零点 / V": spec.adc_zero,
                "ADC 增益": spec.adc_gain,
                "ADC 满标度 / V": spec.full_scale,
                "累积除数": spec.divider,
                "采样模式": getattr(spec, "wire_mode", spec.mode),
                "固件": self.trace["firmware"]["version"],
            }
        )
        if self.mixed:
            self.info["各段采样模式"] = [part.mode for part in self.native.parts]
            if self.native.auxiliary:
                self.info["原码说明"] = (
                    "每组依次为电流与辅助电压的两个 uint32 小端字，按本点原码个数读取，未使用的列补零"
                )
            self.info.pop("采样模式")
        if self.pulses and self.pulses.timed:
            self.info.pop("累积除数")
            self.info["各分量累积除数"] = (
                [1, 1, spec.divider] if self.pulses.integrated else list(spec.divisors)
            )
        if self.stripping and self.native.depositing:
            self.info["沉积标定"] = self.trace["series"]["deposition_calibration"]
        if self.journal is not None:
            # Keep the exact calibration and receiver even if the application
            # exits before a terminal receipt can be made. No completed exit is
            # implied by this initialization snapshot.
            self.info["样品采集核查"] = window_log.header(self.trace)
        self._calibrated.set()
        self._updated.set()
        # As in WE1, establish the initial durable record before enabling the
        # output. While waiting, cancellation is still observed by the driver.
        while not self._armed.wait(0.025):
            if self._cancel():
                return
        return self.manual_pause or self.reverse

    def _cancel(self):
        return self.stop.is_set() or self._abort.is_set()

    @property
    def empty_sweep_stopped(self):
        series = self.trace.get("series", {})
        return (
            self.method in ("IMP", "IMPE", "IMPT")
            and self.state == "stopped"
            and self.stop.is_set()
            and not self.error
            and self.count == 0
            and series.get("received") == 0
            and series.get("state") == "cancelled"
            and self.trace.get("exit_sequence") == "sent"
            and self.trace.get("closed") is True
        )

    @property
    def empty_adc_stopped(self):
        series = self.trace.get("series", {})
        return (
            (self.phases is not None or self.steps or self.method in ("i-t", "CV", "LSV"))
            and not self.quiet_stopped
            and self.state == "stopped"
            and self.stop.is_set()
            and not self.error
            and self.count == 0
            and series.get("received") == 0
            and series.get("state") == "cancelled"
            and self.trace.get("exit_sequence") == "sent"
            and self.trace.get("closed") is True
        )

    @property
    def quiet_stopped(self):
        return (
            self.state == "stopped"
            and self.count == 0
            and self.stop.is_set()
            and self.trace.get("quiet", {}).get("state") == "cancelled"
            and self.trace.get("exit_sequence") == "sent"
            and self.trace.get("closed") is True
            and "stop" not in self.trace
        )

    def _can_change_stop(self):
        series = self.trace.get("series", {})
        return bool(
            self.operator_stop
            and (not self.manual_pause or self.manual_pause.phase == "running")
            and not self.operator_stop.closed
            and not self._cancel()
            and self.accepting
            and self.state == "running"
            and self.count < self.total
            and "stop" not in self.trace
            and "endpoint" not in series
            and (self.bulk.counts[-1] and series.get("main_started") if self.bulk else self.count)
        )

    def change_stop(self, revision, mode, value):
        with self._point_lock:
            if self.manual_pause and self.manual_pause.phase not in ("running", "closed"):
                raise ValueError("暂停或恢复期间不能修改运行截止条件，请先恢复采集")
            if not self._can_change_stop():
                raise ValueError("仅可在 i-t 或正式电解接收完整读数后修改本次截止条件")
            count = self.bulk.counts[-1] if self.bulk else self.count
            state = self.operator_stop.change(count, revision, mode, value)
            self._rule_changed.set()
        self._updated.set()
        return state

    def _receiving_points(self):
        return bool(
            self.accepting
            and self.state == "running"
            and not self._cancel()
            and 0 < self.count < self.total
            and "stop" not in self.trace
            and self.trace.get("series", {}).get("state") == "receiving"
        )

    def _can_reverse(self):
        return bool(
            self.reverse
            and self._receiving_points()
            and (not self.manual_pause or self.manual_pause.phase == "running")
        )

    def _cutoff_active(self):
        return bool(
            self.program.get("chargeLimitC") is not None
            or self.operator_stop
            and self.operator_stop.edits
            and self.operator_stop.edits[-1]["mode"] != "off"
        )

    def _pause_status(self):
        blocked = self._cutoff_active()
        return dict(
            self.manual_pause.status(self._receiving_points() and not blocked),
            cutoff=blocked,
        )

    def pause_input(self, revision, action):
        with self._point_lock:
            if not self.manual_pause or not self._receiving_points():
                raise ValueError("当前不在可暂停或恢复的连续采集阶段")
            if self._cutoff_active():
                raise ValueError("已设电流或电量截止，需要连续接收读数，不能暂停")
            self.manual_pause.request(action, revision, self.count)
            status = self._pause_status()
        self._updated.set()
        return status

    def reverse_cv(self, revision, segment):
        with self._point_lock:
            if not self._can_reverse():
                raise ValueError("此时不能请求 CV 反扫")
            self.reverse.request(revision, segment)
        self._rule_changed.set()
        self._updated.set()
        return self.reverse.status(self._can_reverse())

    def _origin_status(self):
        editable = self._receiving_points() and (
            not self.manual_pause or self.manual_pause.phase == "running"
        )
        return self.origins.status(editable, self.count, *self.matrix[self.count - 1, :2])

    def reset_origin(self, revision, axis):
        with self._point_lock:
            if not self.origins or not self.count or not self._origin_status()["editable"]:
                raise ValueError("仅可在 i-t 连续接收完整读数时归零")
            self.origins.change(revision, axis, self.count, *self.matrix[self.count - 1, :2])
            status = self._origin_status()
            self._rule_changed.set()
        self._updated.set()
        return status

    def view(self):
        items, info, all_items, options = super().view()
        if self.origins and self.count:
            with self._point_lock:
                info["capture"]["runtimeOrigin"] = self._origin_status()
        if self.manual_pause:
            with self._point_lock:
                info["capture"]["manualPause"] = self._pause_status()
        if self.reverse:
            info["capture"]["manualReverse"] = self.reverse.status(self._can_reverse())
        if self.operator_stop:
            with self._point_lock:
                info["capture"]["operatorStop"] = self.operator_stop.status(self._can_change_stop())
        if self.method == "IMPT" and info["state"] == "running":
            windows = self.trace.get("series", {}).get("timed_windows")
            if windows:
                event = windows[-1]
                info["capture"]["timedWindow"] = dict(
                    complete=event["index"],
                    elapsed=event["received_s"],
                    logical=event["logical_ms"] / 1000,
                    target=self.native.duration_ms / 1000,
                )
        series = self.trace.get("series", {})
        if info["state"] == "running" and series.get("state") == "settling":
            info["capture"]["waiting"] = info["waiting"] = (
                f"滤波器稳定中 · 等待 {series['filter_wait_ms'] / 1000:g} s，尚未接通电极"
            )
        if self.noise and info["state"] == "running" and not self.count:
            msg = {
                "quiet": "ECN 静置中",
                "stabilizing": "正在等待参比初读稳定",
                "compensating": "正在补偿电压基线",
            }
            phase = self.trace.get("series", {}).get("state")
            if phase in msg:
                info["waiting"] = msg[phase]
        if self.program.get("variable") or self.program.get("adaptiveGrid") or self.stripping:
            info.update(total=None, variable=True)
        if self.stripping:
            series = self.trace.get("series", {})
            if info["state"] == "stopped" and not series.get("launched"):
                info["message"] = (
                    "沉积已停止｜溶出未启动" if self.native.depositing else "溶出启动前已停止"
                )
        if self.bulk:
            info.update(total=None, variable=True)
            if not self.trace.get("series", {}).get("main_started") and info["state"] == "stopped":
                info["message"] = (
                    "预电解已停止｜正式电解未启动" if self.program["prePoints"] else "电解启动前已停止"
                )
        if info["state"] == "stopped" and self.quiet_stopped:
            info["capture"]["quietStopped"] = True
        elif self.empty_sweep_stopped:
            info["capture"]["sweepEmpty"] = True
        elif self.empty_adc_stopped:
            info["capture"]["adcEmpty"] = True
        if (self.steps or self.method in ("CV", "LSV", "i-t")) and info["state"] == "stopped":
            series = self.trace.get("series", {})
            incomplete = len(series.get("window_prefix_hex", "")) // 2 + series.get("partial_bytes", 0)
            if incomplete:
                info["capture"]["unfinishedBytes"] = incomplete
        return items, info, all_items, options

    def _hold_progress(self, remaining, current):
        vertex = self.trace.get("series", {}).get("state") == "turning"
        if vertex:
            suffix = "" if current is None else f" · {current * 1000:+.5g} mA"
            self.waiting = "" if remaining is None else f"折返停留 · 剩余 {remaining:.1f} s{suffix}"
        elif remaining is None:
            self.waiting = "正在结束静置" if self._cancel() else "静置结束，正在核对采集状态"
        else:
            suffix = "" if current is None else f" · {current * 1000:+.5g} mA"
            self.waiting = f"起始电位静置 · 剩余 {remaining:.1f} s{suffix}"

    def _point(self, raw, elapsed):
        self._store_point(raw, elapsed)
        self._digest.update(raw.raw if self.phases else raw)

    def _store_point(self, raw, elapsed):
        if not self.count:
            self.waiting = ""
        if self.ocp or self.spectrum or self.pulses or self.mixed or self.noise:
            if self.pulses:
                code = self.trace["series"].get("range_code")
                self.pulses.append(self.spec, self.count, raw, elapsed, code)
            elif self.ocp or self.mixed or self.noise:
                (self.ocp or self.mixed or self.noise).append(self.spec, self.count, raw, elapsed)
            else:
                self.spectrum.append(self.spec, self.trace["series"], raw, elapsed)
            with self._point_lock:
                self.count += 1
            self._updated.set()
            return
        if self.phases:
            with self._point_lock:
                self.phases.append(raw, elapsed)
                self.count += 1
                if (
                    self.bulk
                    and not raw.pre
                    and self.operator_stop.reached(raw.index, raw.current, raw.charge)
                ):
                    self.request_stop()
            self._updated.set()
            return
        i = self.count
        if self.method == "i-t" and i == len(self.matrix) and i < self.native.timing.count:
            # Grow on receipt, not at approval of e.g. a multi-day charge cutoff.
            self.matrix = self.growth.extend(self.matrix, self.native.timing.count)
        point = self.spec.sample(raw, i, self.charge)
        self.charge = point.charge
        if self.steps:
            x = self.native_time = single((i + 1) * self.spec.interval)
            cycle, segment, potential = next(self.positions)
            self.matrix[i, 9:14] = (
                cycle,
                segment,
                potential,
                potential + (self.audit["referenceOffsetV"] or 0),
                point.value,
            )
        else:
            self.native_time = single(self.native_time + self.spec.interval)
            if self.scan:
                segment = (
                    self.axis.segment
                    if self.reverse and self.reverse.applied
                    else (1 if i < self.first else 2 + (i - self.first) // self.span)
                )
            x = next(self.axis) if self.scan else (i + 1) * round(self.interval * 1_000_000) / 1_000_000
        self.matrix[i, :9] = (
            x,
            point.charge if self.method == "CC" else point.value,
            int.from_bytes(raw[: self.width], "little"),
            elapsed,
            point.volts,
            0.0 if self.linear else point.charge,
            self.native_time,
            i + 1,
            point.value * 1000 / self.area if self.area else 0.0,
        )
        if self.scan:
            self.matrix[i, 9:13] = (
                segment,
                point.sensitivity,
                point.code or 0,
                x + (self.audit["referenceOffsetV"] or 0),
            )
        for j in range(1, self.words):
            self.matrix[i, self.extra_start + j - 1] = int.from_bytes(
                raw[j * self.width : (j + 1) * self.width], "little"
            )
        if self.program.get("auxiliaryVoltage"):
            self.matrix[i, self.voltage_column] = self.spec.voltage(raw)
        with self._point_lock:
            self.count += 1
            if self.operator_stop and self.operator_stop.reached(self.count, point.value, point.charge):
                self.request_stop()
        self._updated.set()

    def _save(self, state=None, *, description=None, terminal=False):
        self._rule_changed.clear()
        counts = self._counts()
        items = self._items(description or ("正在采集" if state is None else state), counts=counts)
        if self.origins and self.origins.events:
            with self._point_lock:
                origins = self.origins.record(counts[0])
            if origins["events"]:
                items[0][0].metadata[runtime_origin.FIELD] = origins
        if self.manual_pause and self.manual_pause.events:
            items[0][0].metadata[continuous_pause.FIELD] = self.manual_pause.record(counts[0])
            items[0][0].metadata["暂停说明"] = (
                "指令无独立回执，电极仍可能带电。主机接收时钟包含暂停，采样时间及电量只按实际收到的采样窗计算。"
            )
        if self.reverse and self.reverse.events:
            events = self.reverse.record(counts[0])
            if events:
                items[0][0].metadata[cv_reverse.FIELD] = events
                items[0][0].metadata["坐标来源"] = cv_reverse.coordinate_source(events)
        if self.operator_stop:
            with self._point_lock:
                evidence = self.operator_stop.record(counts[-1])
            if evidence:
                items[-1][0].metadata[run_control.FIELD] = evidence
        if self.journal is not None:
            feed = self.trace.get("series", {}).get("timed_windows")
            items[0][0].metadata[window_log.FIELD] = self.journal.checkpoint(
                feed, counts[0], final=terminal
            )
        meta = describe_items(items, planned=self.source.lengths if self.phased else self.total)
        if self.recorder is None:
            self.recorder = Recorder(
                self.path,
                meta,
                self.initial,
                "capture" if self.binding.origin.endswith("replay") else "instrument",
                flexible=tuple(range(len(items)))
                if self.method == "IMPT" or self.stripping
                else (len(self.bulk.lengths) - 1,)
                if self.bulk
                else (0,)
                if self.program["chargeLimitC"] is not None
                or self.program.get("variable")
                or self.program.get("adaptiveGrid")
                else (),
                temporary_id=self.temporary_id,
            )
        self._commit(self.recorder, counts, state, items=items, meta=meta, publish_state=False)

    def _matches(self, items):
        if self.ocp or self.mixed or self.noise:
            return (self.ocp or self.mixed or self.noise).matches(items, self.count)
        if self.spectrum:
            return self.spectrum.matches(items)
        if self.pulses:
            return self.pulses.matches(items, self.count)
        if self.phases:
            return self.phases.matches(items)
        name, (_, x, y, _) = items[0]
        return (
            len(items) == 1
            and long_rows.equal(x, self.matrix[: self.count, 0])
            and long_rows.equal(y, self.matrix[: self.count, 1])
            and (
                not self.program.get("auxiliaryVoltage")
                or long_rows.equal(name.source[VOLTAGE], self.matrix[: self.count, self.voltage_column])
            )
            and all(
                long_rows.equal(
                    name.source[label],
                    self.matrix[: self.count, 2 if not i else self.extra_start + i - 1],
                )
                for i, label in enumerate(self.names)
            )
        )

    def _work(self):
        self.recorder = None
        done = False
        received_done = Event()
        driver_error = None

        def acquire():
            nonlocal driver_error
            try:
                sample_route.execute(
                    self.binding,
                    self.port,
                    self.native,
                    self.program,
                    self.audit,
                    self.envelope,
                    trace=self.trace,
                    ready=self._ready,
                    received=self._point,
                    cancel=self._cancel,
                    progress=self._window_progress if self.spectrum else self._hold_progress,
                )
            except Exception as exc:
                driver_error = exc
            finally:
                if self.operator_stop:
                    with self._point_lock:
                        self.operator_stop.closed = True
                received_done.set()
                self._updated.set()

        worker = Thread(target=acquire, name="VoltLab sample USB")
        last = 0.0
        try:
            worker.start()
            while not received_done.is_set():
                self._updated.wait(0.05)
                self._updated.clear()
                if self.recorder is None and self._calibrated.is_set() and not self._cancel():
                    self._save(description="准备采集")
                    self.waiting = "正在采集"
                    self._armed.set()
                if self.recorder is None or monotonic() - last < 0.075:
                    continue
                with self._point_lock:
                    count = self.count
                with self.lock:
                    changed = count != (sum(self.counts) if self.phased else self.counts[0]) or bool(
                        self.pending
                    )
                if self.journal is not None:
                    feed = self.trace.get("series", {}).get("timed_windows")
                    changed |= isinstance(feed, window_log.Feed) and feed.ready(count)
                if changed or self._rule_changed.is_set():
                    self._save()
                    last = monotonic()
            if driver_error is not None:
                raise driver_error
            series = self.trace.get("series", {})
            if self.method in ("IMPE", "IMPT") and "phase_abort" in series:
                window = series["phase_abort"]["index"]
                self.info["停止阶段"] = f"第 {window} 个相位积分窗中止，已存 {self.count} 点。"
            if self.method == "IMP" and "phase_abort" in series:
                phase = "自动量程试读" if series["phase_abort"]["probe"] else "积分"
                self.info["停止阶段"] = f"第 {self.count + 1} 个频点在{phase}时中止，仅保留完整频点。"
            if self.ocp and series.get("post_stop_input_hex"):
                self.info["停止阶段"] = "中止后首次可读的一个字与末点相同，已单独保存，不计入曲线及提醒。"
            if (
                (self.pulses or self.steps or self.linear or self.mixed or self.noise)
                and series.get("state") == "cancelled"
                and series.get("partial_bytes")
            ):
                self.info["停止阶段"] = (
                    f"停止前收到的最后 {series['partial_bytes']} 字节不足一个采样点，已另存，未计入曲线。"
                )
            if self.linear and "tafel_turn" in series:
                if "vertex" in self.trace:
                    self.info["折返停留监测次数"] = self.trace["vertex"]["count"]
                    self.info["折返停留峰值 / A"] = self.trace["vertex"]["peak_abs_A"]
                if series["state"] == "cancelled" and len(series["tafel_turn"]["commands"]) < 3:
                    self.info["停止阶段"] = "首段已结束，返程未启动"
            endpoint = series.get("endpoint")
            if endpoint and self.method == "i-t":
                self.info["截止原因"] = endpoint["reasons"]
                self.info["截止电量 / C"] = endpoint["charge_C"]
            if self.bulk and endpoint:
                self.info["截止原因"] = endpoint["reasons"]
                self.info["截止电量 / C"] = endpoint["charge_C"]
                self.info["截止电流比 / %"] = endpoint["ratio_pct"]
                if "elapsed_s" in endpoint:
                    self.info["截止累计时间 / s"] = endpoint["elapsed_s"]
                if self.bulk.counts[-1] < 2:
                    raise IOError("电解首个记录窗已达到截止，保留原码和电量，未补造第二点")
            variable = self.method == "i-t" and self.program["chargeLimitC"] is not None
            charge_end = (
                variable
                and endpoint
                and "charge" in endpoint["reasons"]
                and endpoint["index"] == self.count
                and endpoint["charge_C"] == self.charge
                and abs(self.charge) >= self.program["chargeLimitC"]
            )
            if charge_end and self.count < 2:
                raise IOError("首个采样窗已达到电量限值，已停止。保留原码，未补造曲线。")
            done = (
                series.get("state") == "complete"
                and self.trace.get("closed") is True
                and self.trace.get("exit_sequence") == "sent"
                and (
                    self.count == self.total
                    or bool(charge_end)
                    or self.program.get("variable")
                    and endpoint
                    and endpoint["counts"] == (self.current.counts + [0])[:2]
                )
            )
            if self.stripping:
                done = bool(
                    series.get("state") == "complete"
                    and self.trace.get("closed") is True
                    and self.trace.get("exit_sequence") == "sent"
                    and series.get("terminal_hex") == "63"
                    and endpoint
                    and series["received"] == self.count
                    and endpoint["stripping"] == self.stripping.counts[-1]
                    and endpoint["deposition"] == self.count - self.stripping.counts[-1]
                    and max(self.stripping.counts) >= 2
                )
                if done:
                    self.info["截止原因"] = "仪器溶出结束标记"
                elif self.stop.is_set() and not series.get("launched"):
                    self.info["停止阶段"] = (
                        "沉积已停止｜溶出未启动" if self.native.depositing else "溶出启动前已停止"
                    )
                elif endpoint and max(self.stripping.counts) < 2:
                    raise IOError("溶出结束，读数不足以绘图，原码已保留")
            if self.bulk:
                done = bool(
                    series.get("state") == "complete"
                    and self.trace.get("closed") is True
                    and self.trace.get("exit_sequence") == "sent"
                    and endpoint
                    and series["received"] == self.count
                    and endpoint["index"] == self.bulk.counts[-1]
                )
                if (
                    not done
                    and self.stop.is_set()
                    and self.program["prePoints"]
                    and not series.get("main_started")
                ):
                    self.info["停止阶段"] = "预电解已停止｜正式电解未启动"
            if self.program.get("adaptiveGrid"):
                last = series.get("last_frequency_Hz")
                done = bool(
                    series.get("state") == "complete"
                    and self.trace.get("closed") is True
                    and self.trace.get("exit_sequence") == "sent"
                    and 2 <= self.count <= self.total
                    and last is not None
                    and (self.count == self.total or last < single(self.native.low))
                )
            if self.method == "IMPT":
                done = (
                    series.get("state") == "complete"
                    and self.trace.get("closed") is True
                    and self.trace.get("exit_sequence") == "sent"
                    and series.get("timed_end") == "native-stored-time"
                    and 2 <= self.count <= self.total
                )
            manual_end = (
                self.reverse and self.reverse.end == self.count and series.get("manual_end") == self.count
            )
            if manual_end:
                self.info["停止阶段"] = "手动反扫后达到扫描段数，提前结束，序列停止"
            if not done and not self.stop.is_set() and not manual_end:
                raise IOError("样品未确认完整退出")
        except Exception as exc:
            self._abort.set()
            self.error = str(exc) or type(exc).__name__
            first_error = self.trace.get("series", {}).get("failure", {}).get("message")
            if first_error and first_error != self.error:
                self.trace["exit_error"] = self.error
                self.error = f"{first_error}。{self.error}"
        finally:
            if worker.ident is not None:
                worker.join()
            self.waiting = ""
            if self.reverse and self.reverse.applied:
                self.info["坐标来源"] = self.reverse.coordinate_source()
            if self.operator_stop and self.operator_stop.edits:
                self.trace["operator_stop"] = self.operator_stop.record(self._counts()[-1])
                if self.operator_stop.hit:
                    self.info["运行中截止点"] = self.operator_stop.hit["index"]
            self.info["样品采集核查"] = window_log.header(self.trace)
            self.info["采集退出"] = self.trace.get("exit_sequence", "未启动")
            if type(self.trace.get("closed")) is bool:
                self.info["端口关闭"] = self.trace["closed"]
            if self.trace.get("exit_sequence") is not None:
                self.info["退出序列"] = "已发送" if self.trace["exit_sequence"] == "sent" else "未确认"
            if self.trace.get("exit_sequence") == "pending" or self.trace.get("closed") is False:
                self.error = (self.error + "。退出未确认，请保持接线并核实工作站状态").strip("。 ")
                done = False
            try:
                keep_journal = self.journal is not None and self.recorder is not None
                if self.count or keep_journal:
                    final = "complete" if done else None if self.error else "stopped"
                    if final:
                        self.info[sample_bytes.FIELD] = self._digest.hexdigest()
                    self._save(final, description="异常中断" if self.error else None, terminal=True)
                longest = max(self._counts())
                lone_adc = longest == 1 and (
                    self.phases is not None or self.steps or self.method in ("CV", "LSV", "i-t")
                )
                if longest >= 2 or lone_adc:
                    items, settings, result = load(
                        self.path, single_input=lone_adc, raw_sample_channels=True
                    )
                    if (
                        self.operator_stop
                        and self.operator_stop.edits
                        and items[-1][0].metadata.get(run_control.FIELD) != self.trace["operator_stop"]
                    ):
                        raise IOError("样品运行中截止记录重开不一致")
                    if (
                        result != ("complete" if done else "incomplete" if self.error else "stopped")
                        or not self._matches(items)
                        or settings["conditionsFrom"] != self.audit["inputPlan"]
                    ):
                        raise IOError("样品记录重开不一致")
                elif not keep_journal:
                    path = self.path.parent / (self.path.stem + ".sample-usb.json")
                    path.write_text(
                        json.dumps(
                            dict(
                                trace=window_log.startup_evidence(self.trace),
                                count=self.count,
                                error=self.error,
                                row=self.audit["inputPlan"],
                                words=[raw.hex() for raw in self.spectrum.compound.frames]
                                if self.spectrum
                                else (self.pulses or self.mixed or self.noise).words(self.count)
                                if self.pulses or self.mixed or self.noise
                                else self.phases.words()
                                if self.phases
                                else self.ocp.rows[: self.count, 2].tolist()
                                if self.ocp
                                else self.matrix[: self.count, 2].tolist(),
                                other_words=self.matrix[
                                    : self.count, self.extra_start : self.voltage_column
                                ].tolist()
                                if self.scan
                                or (self.program.get("auxiliaryVoltage") and not self.current)
                                else [],
                            ),
                            ensure_ascii=False,
                            allow_nan=False,
                        ),
                        encoding="utf-8",
                    )
            except Exception as exc:
                done = False
                detail = str(exc) or type(exc).__name__
                self.error = f"{self.error}。记录核对失败，{detail}" if self.error else detail
                if self.recorder is not None:
                    with self.recorder.db:
                        self.recorder.db.execute("update run set state='incomplete'")
            finally:
                self.growth.close()
                if self.ocp or self.noise:
                    (self.ocp or self.noise).growth.close()
                if self.bulk:
                    for growth in self.bulk.growth:
                        growth.close()
                if self.recorder is not None:
                    self.recorder.close()
                    if not self.count and self.journal is None:
                        self.path.unlink(missing_ok=True)
                with self.lock:
                    self.state = "complete" if done else "error" if self.error else "stopped"
                    self.message = self.error
                    self.accepting = False

    def change(self, settings, note="", *, channel=None, persist=True):
        initial = json.loads(self.initial)
        for key in ("conditionsFrom", "plannedDeviceCheck", "sample", "deviceSequence"):
            if key in initial:
                settings = dict(settings, **{key: initial[key]})
        return super().change(settings, note, channel=channel, persist=persist)
