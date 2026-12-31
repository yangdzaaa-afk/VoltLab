"""Direct USB recording. The device finishes before a run can be marked complete."""

import json
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from threading import Lock
from time import monotonic
from types import SimpleNamespace

import numpy as np

from voltlab.acquisition import dummy, external_impedance, noise_input, ocpt_run, passive_program
from voltlab.acquisition.decoders.adc import single, timed
from voltlab.data import TraceName
from voltlab.data.fourier import Sampling
from voltlab.workflow.components import Components, MixedComponents, SpectralComponents, SweepComponents
from voltlab.workflow.sessions import Recorder, describe_items
from voltlab.workflow.storage import waveforms
from voltlab.workflow.streaming import Stream

ARRIVAL = "主机收到时间 / s"


def _adc_metadata(spec):
    if isinstance(spec, dummy.frequency.Input):
        result = {"标定说明": "启动检查使用 10 V 档。阻抗窗按每点满标度选择两路对应标定。"}
        for label, pair in zip(
            ("第一通道 10 V", "第二通道 10 V", "第一通道 2.5 V", "第二通道 2.5 V"),
            spec.coefficients(),
            strict=True,
        ):
            result[label + " 档零点 / V"] = pair["zero"]
            result[label + " 档增益"] = pair["gain"]
        return result
    result = {"ADC 满标度 / V": spec.full_scale, "ADC 零点 / V": spec.adc_zero, "ADC 增益": spec.adc_gain}
    if isinstance(spec, dummy.spectral.Input):
        result.update(
            {
                "第二通道满标度 / V": spec.second_scale,
                "第二通道零点 / V": spec.second_zero,
                "第二通道增益": spec.second_gain,
            }
        )
    return result


class InstrumentStream(Stream):
    """Own the device on the recording thread. Never wait for the GUI or chart."""

    record_source = "instrument"

    def __init__(
        self,
        *,
        port,
        confirmed,
        interval,
        points,
        settings,
        folder=None,
        driver=None,
        remote=False,
        internal=None,
        noise_current=False,
        channel=0,
        external_we1_impedance=False,
        external_we1_program=False,
    ):
        if (
            confirmed is not True
            or type(port) is not str
            or not (
                (port == "memory-usb" and callable(driver))
                if self.record_source == "capture"
                else (port.startswith("COM") and port[3:].isascii() and port[3:].isdigit())
            )
        ):
            raise ValueError("请核实仪器空闲、端口正确且电极夹已断开")
        if type(external_we1_impedance) is not bool or external_we1_impedance and (
            remote or internal is None or noise_current or self.record_source != "instrument"
        ):
            raise ValueError("外接 WE1 阻抗只允许本机已核对固定方案")
        if type(external_we1_program) is not bool or external_we1_program and (
            remote or driver is not None or internal is None or external_we1_impedance
            or noise_current or self.record_source != "instrument" or not settings.get("plannedDeviceCheck")
        ):
            raise ValueError("外接 WE1 程序只允许本机已核对的方案")
        self.external_program = external_we1_program
        self.adc_digest = sha256() if external_we1_program else None
        self.external_impedance = external_we1_impedance
        self.external_load = external_we1_impedance or external_we1_program
        self.noise = noise_input.resolve(noise_current, internal, interval, points)
        self.internal = None if internal is None else dict(internal)
        self.check = (
            passive_program.resolve(self.internal, interval, points) if self.external_program else
            external_impedance.resolve(self.internal, interval, points)
            if self.external_impedance else dummy.resolve(self.internal, interval, points)
            if self.internal is not None else None
        )
        if self.check:
            interval, points = self.check.interval, self.check.count
        self.schedule = None
        if isinstance(
            self.check,
            (
                dummy.amperometric.Sequence,
                dummy.integrated.Program,
                dummy.sweep_step.Program,
                dummy.ft_resistor.Program,
                dummy.hmv_resistor.Program,
            ),
        ):
            self.internal = self.check.settings()
        if isinstance(self.check, dummy.multistep.Program):
            # The caller's lists can change after validation. Only the frozen plan
            # may define hardware arguments, display metadata or segment labels.
            self.internal = self.check.settings()
            self.schedule = np.array(list(self.check.schedule()), dtype=float)
            self.schedule.flags.writeable = False
        self.spectral = isinstance(self.check, dummy.IMPEDANCE_CHECKS)
        self.timed_impedance = isinstance(self.check, dummy.spectral.Timed)
        timing = (
            self.check
            if self.spectral
            else self.check.timing
            if self.check
            else self.noise or ocpt_run.plan(interval, points)
        )
        self.method = self.check.method if self.check else "ECN" if self.noise else "OCPT"
        self.kind = {"OCPT": "V", "ECN": "t", "CA": "t", "i-t": "t", "STEP": "t", "CC": "C"}.get(
            self.method, "E"
        )
        self.axis = None
        self.decode = None
        self.overflows = 0
        self.port = port
        self.interval = interval
        self.batch_size = 1
        if self.method == "FTACV":
            self.batch_size = dummy.ft_resistor.BATCH
        elif self.method in (*dummy.STEPS, "STEP", "CV", "LSV", "TAFEL") and interval <= 0.020:
            self.batch_size = min(8, max(1, round(0.040 / interval)))
        self.driver = (
            driver
            if driver is not None
            else (
                passive_program.acquire if self.external_program else
                external_impedance.acquire if self.external_impedance else dummy.acquire if self.check
                else noise_input.acquire if self.noise else ocpt_run.acquire
            )
        )
        self.remote_noise = self.noise is not None and driver is not None
        self.trace = {}
        self._preview_until = 0.0
        self.preview_deferred = False
        self.recorder = None
        self.spec = None
        self.created = datetime.now().astimezone().isoformat(timespec="milliseconds")
        label = (
            "合成 USB 帧" if self.record_source == "capture" else "外接 WE1 阻抗" if self.external_impedance
            else "外接 WE1 模拟电解池" if self.external_program
            else "内置电阻" if self.check else "空载检查"
        )
        self.title = f"{self.method} · {label} " + self.created[11:19].replace(":", "-")
        self.compound = (
            Components(self.check, ARRIVAL)
            if self.check and self.check.pulse and self.schedule is None
            else None
        )
        if self.method == "SSF":
            self.compound = MixedComponents(self.check, ARRIVAL)
        elif self.method == "IMP":
            self.compound = SweepComponents(self.check, ARRIVAL)
        elif self.spectral:
            self.compound = SpectralComponents(self.check, ARRIVAL)
        if self.compound:
            self.kind = self.compound.kind
        self.matrix = None if self.compound else np.empty((points, 9), dtype=float)
        self.last_time = 0.0
        self.diagnostic = None
        self.count = 0
        # This lock is independent of rendering, history and disk writes. Count
        # only frames already decoded when the *first* stop request arrives.
        self._stop_lock = Lock()
        self._stop_at = None
        self._receiving = True
        self.raw_key = f"原码字节 1–{timing.mode} / LE"
        self.info = {
            "格式": "VoltLab USB",
            "来源": "CHI660E · 电极夹断开",
            "方法": "OCPT",
            "端口": port,
            "连接位置": "实验电脑 USB" if remote else "本机 USB",
            "接收时钟": "按工作站所连电脑的单调时钟，单位为秒，不含网络传送时间",
            "开始时间": self.created,
            "计划点数": points,
            "采样间隔 / s": interval,
            "坐标来源": "按原厂结束时的点号 × 间隔。另存主机收到时间。",
            "电位说明": "空载输入，非样品电位。RHE 换算仅供显示检查。",
        }
        if self.noise:
            self.info.pop("电位说明")
            self.info.update(
                {
                    "方法": "ECN",
                    "断夹电流输入": True,
                    "通道": "电流",
                    "电流方向": "氧化为正",
                    "灵敏度 / (A/V)": noise_input.noise.SENSITIVITY,
                    "电量说明": "按方向设置前电流逐点累积，与氧化为正的显示电流异号。",
                    "坐标来源": "单精度逐点累加间隔。另存主机收到时间。",
                    "测量说明": "电极夹断开，零电阻电流计输入。未连接样品，不用于评估电化学噪声水平。",
                }
            )
        if self.check:
            self.info.update(
                {
                    "方法": self.method,
                    "内置电阻": True,
                    "检查设置": self.internal,
                    "来源": "CHI660E · 内置 1 kΩ 电阻 · 电极夹断开",
                    "电位说明": "内置电阻测试，不代表电解池。不做 RHE 或面积换算。",
                    "坐标来源": "按原厂采集顺序计算，另存 USB 收到时间。",
                    "电流方向": "氧化为正",
                    "灵敏度 / (A/V)": self.check.sensitivity,
                    "起始电位 / mV": self.check.mv,
                }
            )
            if self.method in dummy.STEPS:
                self.levels = dummy.step_levels(self.check)
                self.per_step = self.check.count // self.check.segments
                self.info.update(
                    {
                        "阶跃序列 / mV": list(self.levels),
                        "脉宽 / ms": self.check.hold_ms,
                        "每段点数": self.per_step,
                        "设定值说明": "按采集计划标注，并非独立测得的端子电压",
                    }
                )
            elif self.schedule is not None:
                self.info.update(
                    {
                        "阶跃序列 / mV": list(self.check.levels),
                        "各段点数": list(self.check.samples),
                        "各段时长 / ms": [n * self.check.sample_ms for n in self.check.samples],
                        "循环次数": self.check.cycles,
                        "设定值说明": "按已接收的点号匹配设定阶跃，电位未经独立测量。",
                    }
                )
            if self.spectral:
                p = self.check
                self.info.pop("采样间隔 / s")
                self.info.update(
                    {
                        "交流幅值 / mV": getattr(p, "amplitude_mv", 5),
                        "每路窗长": dummy.spectral.N,
                        waveforms.FIELD: self.compound.size,
                        "每点读取次数": 2 * dummy.spectral.N,
                        "坐标来源": "电位为计划值，时间为 USB 实际收到完整采样窗的时间。",
                    }
                )
                self.info["起始直流电位 / mV"] = p.mv
                if p.method == "IMP" and p.automatic:
                    self.info.pop("灵敏度 / (A/V)", None)
                    self.info["自动量程"] = "首频试读及预读，逐点按上一窗阻抗模值选档"
                if p.method == "IMP":
                    sizes = self.compound.sizes
                    variable = len(set(sizes)) > 1
                    windows = [t.n for t in p.tones]
                    reads = [10 if t.integrated else t.n * 2 for t in p.tones]
                    self.info.update(
                        {
                            "频率下限 / Hz": p.low,
                            "频率上限 / Hz": p.high,
                            "每十倍频程点数": p.density,
                            "正负号": "存储 Z′ 和 −Z″，相位按 Z′ + jZ″ 计算。",
                            waveforms.FIELD: sizes if variable else sizes[0],
                            "每路窗长": windows if len(set(windows)) > 1 else windows[0],
                            "每点读取次数": reads if variable else reads[0],
                            "坐标来源": "列出原厂频率、按硬件设置字推算的频率及实收时间。原厂坐标在分路段用合成器频率、交织段用 FFT 目标、相位累加段用设定频率。",
                        }
                    )
                else:
                    self.info.update(
                        {"频率 / Hz": p.frequency, "电压放大倍数": p.ac.gain}
                    )
                    if self.external_impedance:
                        clock = dummy.spectral.fft_clock.details(p.frequency)
                        self.info["合成频率 / Hz"] = clock["synthesizedFrequencyHz"]
                        self.info["采样时钟周期数"] = clock["sampleClockTicks"]
                        self.info["定频量程"] = "逐窗自动试读" if p.automatic else "固定"
                        self.info["定频初始档"] = p.range_code
                if p.method == "IMPE":
                    self.info.update(
                        {
                            "扫描范围 / mV": "±10" if p.start_mv is None else f"{p.mv:g} → {p.end_mv:g}",
                            "计划末点 / V": tuple(p.positions())[-1],
                            "初始方向": "正向" if p.up else "负向",
                            "电位增量 / mV": p.step_mv,
                        }
                    )
            elif self.method in dummy.amperometric.MEASURED:
                p = self.check
                custom = isinstance(p, dummy.amperometric.Sequence)
                values = p.levels_mv if custom else dummy.amperometric.levels(p.method, p.width, p.up)
                self.info.update(
                    {
                        "电位序列 / mV": list(values),
                        "每步时长 / ms": list(p.times_ms) if custom else p.hold_ms,
                        "周期 / ms": p.period_ms,
                        "每点读数": len(self.compound.widths),
                        "采样步骤": [v + 1 for v in dummy.amperometric.MEASURED[p.method]],
                        "各分量累积除数": list(p.divisors),
                        "坐标来源": "每周期按原厂单精度累加时间，另存 USB 收到时间。",
                        "设定值说明": "电位按采集计划标注，未独立测量端子。",
                    }
                )
            elif self.method in dummy.alternating.WAVE_COUNTS:
                p = self.check
                self.info.update(
                    {
                        **p.metadata(),
                        "初始方向": "正向" if p.up else "负向",
                        "提取谐波": 2 if self.method == "SHACV" else 1,
                        "每点读数": len(self.compound.widths),
                        "每组相位计数": p.phase_count // 4,
                        "电压说明": "相位组电压为各分量平均电压的四分之一，与原厂求和前的数值相同。辅助读数单独保留。",
                    }
                )
            elif self.method == "HMV":
                p = self.check
                self.info.update(
                    {
                        "终点电位 / mV": p.width if p.up else -p.width,
                        "电位增量 / mV": 1,
                        "转速设定 / rpm": 0,
                        "转速调制参数 / rpm": 0,
                        "频率 / Hz": p.frequency,
                        "每步周期数": 1,
                        "检查范围": "背面 RDE 两孔空置，转速表全部为零转速设定。未测量真实转速。",
                        "电流说明": "记录两段有符号电流之差的一半。原始累积值按原厂 51 号分支换算，未另外扣除直流零偏。",
                        "原码说明": "每点两组五字节累加值和一个状态字节。仅检查内置电阻上的收发，不评价真实调制电流。",
                    }
                )
            elif self.method == "FTACV":
                p = self.check
                grid = Sampling(p.native.points, p.frequency, p.count, p.segments)
                self.info.update(grid.metadata())
                self.info.update(
                    {
                        "终点电位 / mV": p.width if p.up else -p.width,
                        "正弦幅度 / mV": dummy.ft_resistor.AMPLITUDE_MV,
                        "电流方向": "还原为正，按原厂 FTACV 读取分支",
                        "坐标来源": "按原厂采集点号计算直流偏置。首点为 0，不含叠加交流。另存逐点到达时间。",
                        "原码说明": "逐点保存小端 16 位读数。完整周期参与谐波计算，末尾不足一周期的点仍保留。",
                    }
                )
            elif self.method == "SSF":
                p = self.check
                self.info.pop("采样间隔 / s")
                if p.variable:
                    self.info["起始电位 / mV"] = p.mv
                    self.info["扫描阶跃序列"] = p.settings()["pairs"]
                self.info.update(
                    {
                        "扫描增量 / mV": p.increment,
                        "阶跃采样间隔 / ms": p.sample_ms,
                        "计划时长 / s": p.duration,
                        "坐标来源": "按每段实际计划间隔累加为整场时间。另存原厂逐步累加的扫描电位、段内时间与主机收到时间。",
                        "原码说明": "按每点的原码个数读取前 N 列小端无符号字，后面的零为占位。设定电位为名义值。",
                        "电量说明": "扫描标志为 0 时使用阶跃段内累积电量，每段单独起算。标志为 1 时使用原厂扫描坐标。非适用列填零。",
                    }
                )
            elif self.method == "IPAD":
                p = self.check
                self.info.update(
                    {
                        "起始电位 / mV": p.levels[0],
                        "连接检查设定 / mV": p.mv,
                        "电位序列 / mV": list(p.levels),
                        "各段时长 / ms": list(p.durations),
                        "周期 / ms": p.period_ms,
                        "积分窗 / ms": p.window_ms,
                        "积分计数": list(p.windows),
                        "电压说明": "每轮保存两项过载检查读数和一项电流累积原码。平均电压做标定换算，最高和最低电压为转换器读数。",
                        "电量说明": "整周期折算电量按原厂每轮平均电流乘以整轮时间累加。电流只在起始末尾 10 ms、正反扫描及保持起始 10 ms 积分，不能推算清洗电量。",
                    }
                )
            elif self.compound:
                self.info.update(
                    {
                        "扫描范围 / mV": f"±{self.check.width}",
                        "初始方向": "正向" if self.check.up else "负向",
                        "周期 / ms": self.check.period_ms,
                        "电位增量 / mV": 1,
                        "每点读数": len(self.compound.widths),
                    }
                )
                if isinstance(self.check, dummy.pulse_scan.Scan):
                    self.info.update(self.check.metadata())
                elif self.method == "SWV":
                    self.info["频率 / Hz"] = 1000 / self.check.period_ms
                else:
                    self.info.update({"脉宽 / ms": 50, "采样宽度 / ms": 16.7})
                if self.method != "NPV" and not isinstance(self.check, dummy.pulse_scan.Scan):
                    self.info["脉冲幅度 / mV"] = 5
                if self.method == "DPV":
                    self.info["电压说明"] = "两次读数按原厂差分路径仅校正增益，零点在相减时抵消。"
            elif isinstance(self.check, dummy.linear_steps.Scan):
                self.info.update(self.check.metadata())
            elif self.kind == "E":
                self.info.update(
                    {
                        "扫描范围 / mV": f"±{self.check.width}",
                        "扫速 / (mV/s)": self.check.rate,
                        "初始方向": "正向" if self.check.up else "负向",
                    }
                )
        if self.external_load:
            self.info.update({
                "内置电阻": False,
                "来源": "CHI660E · 外接原 WE1 无源模拟电解池",
                "外接模拟电解池": "原科思特 WE1",
                "外接阻抗": self.external_impedance,
                "电位说明": "仅无源 WE1，不是样品。不做 RHE 或面积换算。",
                "验证范围": "原 WE1 无源模拟电解池限定参数，未验证真实样品或端子精度。",
            })
            self.info["电流检查上限 / A"] = passive_program.limit(self.check) if self.external_program else 100e-6
            self.info["电位检查上限 / V"] = 0.05
        if self.timed_impedance:
            self.info.update({
                "计划点数": None, "保护窗数": self.check.count,
                "定时策略": "native-timed-window",
                "设定存点间隔 / s": self.check.spacing_ms / 1000,
                "设定逻辑时长 / s": self.check.duration_ms / 1000,
                "定时窗核查": [],
                "坐标来源": "实际收到完整且按原厂定时判据存点的 USB 秒数；原厂整数逻辑时间另列。",
            })
        if settings.get("plannedDeviceCheck") is not None:
            mapped = settings["plannedDeviceCheck"]
            expected_scope = ("external-we1-only" if self.external_load else
                              "internal-resistor-only" if self.check else "detached-input-only")
            if mapped["scope"] != expected_scope:
                raise ValueError("方案映射与本次台架接线不符")
            self.info["核对的实验方案"] = mapped
            if self.external_program:
                cfg = mapped["program"]
                if (cfg.get("externalProgram") != self.internal or cfg.get("currentTripA") != passive_program.limit(self.check)
                        or cfg.get("interval") != self.interval or cfg.get("points") != self.check.count):
                    raise ValueError("WE1 采集参数与审核条件不符")
            if self.external_load:
                self.info["实验方案"] = mapped["coordinateAudit"]["operationalPlan"]
                self.info["输入方案标度审核（非样品校正）"] = mapped["coordinateAudit"]
                self.info["原始参比计划参数"] = mapped["raw"]
            if self.method == "OCPT":
                self.info["未记录参比"] = True
                self.info["电位说明"] = "空载输入，非样品电位；方案上下限仅作原始电位提醒。"
        if self.batch_size > 1:
            self.info["每批最多点数"] = self.batch_size
        src = SimpleNamespace(
            items=self._items("等待连接"),
            method=self.method,
            planned=points,
            origin="synthetic"
            if self.record_source == "capture"
            else "we1-program"
            if self.external_program
            else "we1-impedance"
            if self.external_impedance
            else "internal"
            if self.check
            else "isolated",
            sample_bytes=self.compound.size if self.compound else timing.mode,
            path=None,
        )
        super().__init__(src, settings, folder=folder, channel=channel)
        self.waiting = "正在连接实验电脑并核对端口" if remote else "正在核对固件和标定"
        self.thread.daemon = False

    def _items(self, state):
        if self.compound:
            return self.compound.items(
                self.title,
                self.count,
                dict(self.info, 接收状态=state, 有效点数=self.count, 溢出点数=self.overflows),
            )
        name = TraceName(self.title)
        name.technique = self.method
        name.scan = self.check.rate if self.kind == "E" else None
        name.metadata = dict(self.info, 接收状态=state, 有效点数=self.count)
        a = self.matrix[: self.count].T.view()
        a.flags.writeable = False
        name.source = {self.raw_key: a[2], ARRIVAL: a[3], "ADC 校正电压 / V": a[4]}
        if self.noise:
            name.metadata["溢出点数"] = self.overflows
            name.source.update({"溢出标志": a[6], "方向设置前电流 / A": a[8], "接收累积电量 / C": a[5]})
        if self.check:
            name.metadata["溢出点数"] = self.overflows
            name.source["溢出标志"] = a[6]
            if self.schedule is not None:
                name.source["循环号"] = self.schedule[: self.count, 0]
                name.source["阶跃号"] = self.schedule[: self.count, 1]
            if self.method in (*dummy.STEPS, "STEP"):
                name.source["名义阶跃电位 / V"] = a[7]
                if self.method == "CC":
                    name.source["电流 / A"] = a[8]
            if self.method in ("CV", "LSV", "i-t", "CA", "STEP"):
                name.source["接收累积电量 / C"] = a[5]
        return [(name, (self.kind, a[0], a[1], None))]

    def _ready(self, spec):
        if (
            self.spec is not None
            or spec.method != self.method
            or spec.length != self.total
            or spec.interval
            != (
                # The host rounds every programmed phase to binary32 before
                # summing. Rounding the sum alone differs for e.g. 100+77+130 ms.
                self.check.timing.interval
                # CA/CC re-quantize intervals below 10 ms in 100 µs units.
                if self.method in ("IPAD", "FTACV", *dummy.STEPS)
                or isinstance(self.check, dummy.amperometric.Sequence)
                else single(self.interval)
            )
            or spec.size != self.source.sample_bytes
        ):
            raise ValueError("仪器采样设置与已选计划不符")
        if self.noise:
            self.noise.verify(spec)
            self.axis = timed(spec)
        elif self.spectral:
            codec = dummy.frequency.Input if self.method == "IMP" else dummy.spectral.Input
            if (not isinstance(spec, codec)
                    or spec != self.check.channel(*spec.coefficients(), external=self.external_impedance)):
                raise ValueError("双通道设置与阻抗测试条件不符")
            if self.method == "IMPE":
                self.axis = self.check.positions()
        elif self.check:
            if spec != self.check.channel(dict(zero=spec.adc_zero, gain=spec.adc_gain)):
                raise ValueError("通道与内置电阻测试条件不符")
            self.axis = dummy.coordinates(self.check, spec)
        self.spec = spec
        if self.trace.get("dac"):
            self.info["设备参考系数"] = self.trace["dac"]["ratio"]
            self.info["直流电位字"] = self.trace["dac"]["dc"]
            if "clocks" in self.trace["dac"]:
                self.info["合成器字与采样时钟"] = self.trace["dac"]["clocks"]
                if "integrations" in self.trace["dac"]:
                    self.info.update(
                        {
                            "相位累加设置": self.trace["dac"]["integrations"],
                            "波形表编号": self.trace["dac"]["wave_id"],
                            "相位累加说明": "53 号返回两路各 4 个 48 位累加值及两个单字节电流界限。窗长是每周期步数，频点编号 0 表示未使用 FFT。原厂分量未除周期数。",
                            "通道特征电压": "傅里叶段为采样绝对峰值，53 号为各相平均校正电压中绝对值最大的一相。",
                        }
                    )
                if "prescale" in self.trace["dac"]:
                    self.info["合成器分频"] = self.trace["dac"]["prescale"]
        if not self.spectral and not self.noise:
            self.decode = dummy.Decoder(spec)
        self.info.update(
            {
                "固件": self.trace["firmware"]["version"],
                "采样模式": spec.mode,
                "ADC 电压列版本": 1,
                "累积除数": spec.divider,
                "每点字节数": spec.size,
            }
        )
        self.info.update(_adc_metadata(spec))
        if self.method == "SSF":
            self.info.pop("累积除数")
            self.info["每点字节数"] = "4 × 本点原码个数"
        if self.method == "IMP" and self.check.low < 100:
            self.info["采样模式"] = "fft24+phase48" if self.check.high > 100 else "phase48"
        if getattr(spec, "divisors", ()) or (
            self.method == "IMP" and len({t.divider for t in self.check.tones}) > 1
        ):
            self.info.pop("累积除数")
        if self.method == "IMP" and len(set(self.compound.sizes)) > 1:
            self.info["每点字节数"] = self.compound.sizes
        self.recorder = Recorder(
            self.path,
            describe_items(self._items("准备采集"), planned=self.total),
            self.initial,
            self.record_source,
            flexible=tuple(range(len(self.items))) if self.timed_impedance else (),
            temporary_id=self.temporary_id,
        )
        with self.lock:
            self.waiting = (
                "正在准备低频波形，首次载入约 12 秒"
                if self.method == "IMP" and self.check.low < 100
                else "正在核对内阻响应和采集档零点"
                if not self.external_program and dummy.resistor.supported(self.check)
                else "初始化通道，等待首点"
            )

    def change(self, settings, note="", *, channel=None, persist=True):
        if self.external_load:
            # Live view edits and saved analysis revisions must not replace the
            # physical plan or allow a passive fixture's reference/area shift.
            settings = dict(settings, basis="original", area="", shift="", r="", currentSign="record")
            settings.pop("ref", None)
            initial = json.loads(self.initial)
            for key in ("plannedDeviceCheck", "conditionsFrom", "deviceSequence"):
                if key in initial:
                    settings[key] = initial[key]
                else:
                    settings.pop(key, None)
        return super().change(settings, note, channel=channel, persist=persist)

    def request_stop(self):
        with self._stop_lock:
            if self._receiving and not self.stop.is_set():
                self._stop_at = self.count
            self.stop.set()

    def _sample(self, raw, elapsed):
        i = self.count
        if self.spec is None or i >= self.total or not 0 <= elapsed < 3600 or elapsed < self.last_time:
            raise ValueError("采样点号或接收时间异常")
        if not i and self.check:
            evidence = self.trace.get("connection_check") or {}
            if self.external_load:
                route = self.trace.get("series", {}).get("external_route")
                if (route != {"slot": 2, "wait_ms": 17} or evidence.get("passed") is not True
                        or abs(evidence.get("potential_V", 1)) > 0.05):
                    raise ValueError("外接 WE1 没有本次接线切换或启动检查证据")
                if self.external_program:
                    series = self.trace["series"]
                    if self.method in passive_program.WAVE:
                        self.info["外接交流设置"] = deepcopy(self.trace["dac"])
                        self.info["交流波形核对"] = deepcopy(self.trace["wave"])
                        if self.method == "FTACV":
                            self.info["外接标定字"] = self.trace["dac_words"]
                    self.info["外接主请求"] = series["request_hex"]
                    self.info["启动原码"] = series["startup_raw_hex"]
                self.info["外接切换证据"] = route
                self.info["启动检查"] = evidence
                if self.method == "IMP" and self.check.low < 100:
                    wave = self.trace.get("wave")
                    dummy.frequency.validate_wave(wave)
                    self.info["交流波形核对"] = dict(wave)
            if not self.external_program and self.method in ("FTACV", "HMV") and evidence.get("kind") != "internal-1k":
                raise ValueError(f"{self.method} 缺少本次内阻核对原码")
            if evidence.get("kind") == "internal-1k":
                verified = dummy.resistor.recheck(evidence, self.spec)
                if not verified["passed"]:
                    raise ValueError("内置电阻核对未通过")
                self.info["启动检查"] = verified
                if self.method == "HMV":
                    physical = dummy.hmv_resistor.recheck(self.check, self.trace.get("dac"))
                    self.info["零转速设置"] = dummy.hmv_resistor.verification(physical)
                    self.info["设备参考系数"] = physical.native.ratio
                    self.info["直流电位字"] = self.info["零转速设置"]["dc"]
                if self.method == "FTACV":
                    # The remote worker supplies the calibration after ready().
                    physical = dummy.ft_resistor.recheck(
                        self.check, self.trace.get("dac"), verified["words"]
                    )
                    self.info["波形设置"] = dummy.ft_resistor.verification(physical)
                    self.info["设备参考系数"] = physical.native.ratio
                    self.info["直流电位字"] = self.info["波形设置"]["dc"]
        if self.noise:
            if not i:
                verified = noise_input.recheck(self.trace.get("connection_check"), self.spec)
                if not verified["passed"]:
                    raise ValueError("ECN 零偏核查未通过")
                self.info["启动检查"] = verified
            previous = float(self.matrix[i - 1, 5]) if i else 0.0
            p = noise_input.decode(self.spec, raw, i + 1, previous)
            x = next(self.axis)
        elif self.spectral:
            if self.method == "IMP" and self.check.automatic:
                from dataclasses import replace

                series = self.trace["series"]
                if not i:
                    self.info["自动量程预读"] = deepcopy(series["autorange"])
                p = replace(self.spec, code=series["range_code"]).sample(raw, i + 1)
            else:
                p = self.spec.sample(raw, i + 1)
            x = next(self.axis) if self.axis is not None else elapsed
        else:
            p = self.decode(raw, i)
            self.overflows += bool(p.overflow)
            x = next(self.axis) if self.axis is not None else single((i + 1) * self.spec.interval)
        if self.noise:
            self.matrix[i] = (
                x,
                p.values[0],
                int.from_bytes(raw, "little"),
                elapsed,
                p.volts[0],
                p.charge,
                int(p.overflow),
                0.0,
                p.auxiliary[0],
            )
        elif self.compound:
            if self.timed_impedance:
                windows = self.trace["series"]["timed_windows"]
                event = windows[-1]
                if not event["stored"] or event["received_s"] != elapsed:
                    raise ValueError("IMPT 实际交付的完整窗与原厂定时判定不符")
                self.info["定时窗核查"] = deepcopy(windows)
                self.compound.append(i, x, p, raw, elapsed, native_time=event["native_seconds"])
            else:
                self.compound.append(i, x, p, raw, elapsed)
        else:
            self.matrix[i] = (
                x,
                p.value,
                int.from_bytes(raw, "little"),
                elapsed,
                p.volts,
                p.charge or 0.0,
                int(bool(p.overflow)),
                self.schedule[i, 2] / 1000
                if self.schedule is not None
                else self.levels[i // self.per_step] / 1000
                if self.method in dummy.STEPS
                else 0.0,
                p.current or 0.0,
            )
        if self.external_program:
            if self.method == "TAFEL" and i == self.total // 2:
                if turn := self.trace["series"].get("tafel_turn"):
                    self.info["Tafel 段间切换"] = deepcopy(turn)
            self.adc_digest.update(raw)
            self.info["外接原码 SHA256"] = self.adc_digest.hexdigest()
        self.last_time = elapsed
        with self._stop_lock:
            self.count += 1
        # A synchronous SQLite transaction for every high-rate ADC word
        # cannot keep up. The final save below also commits a short last block.
        if self.count % self.batch_size and self.count != self.total and not p.overflow:
            # Publish each completed step, even where its boundary splits a batch.
            end_step = (self.method in dummy.STEPS and self.count % self.per_step == 0) or (
                self.schedule is not None
                and not np.array_equal(self.schedule[i, :2], self.schedule[i + 1, :2])
            )
            if not end_step:
                return
        self._save("采集中")
        with self.lock:
            self.waiting = "正在完成退出检查" if self.count == self.total else ""
            if self.method == "IMP" and self.count < self.total:
                f = self.check.tones[self.count].frequency
                label = "外接 WE1" if self.external_impedance else "内置电阻"
                self.waiting = f"{label} · 采集 {f:.5g} Hz"

    def _save(self, description, state=None):
        items = self._items(description)
        self._commit(
            self.recorder,
            [self.count] * len(items),
            state,
            items=items,
            meta=describe_items(items, planned=self.total),
            # Do not publish a successful terminal poll until the file
            # independently reopened. A queue may start its next step on it.
            publish_state=not (self.external_load and state == "complete"),
        )

    def _window_status(self, reading):
        # One assignment only on the USB thread. Never wait for a plot or
        # for the main thread. Limit starts to the early part of a full read.
        self._preview_until = monotonic() + 0.30 if reading else 0.0

    def defer_preview(self, state):
        # Keep poll and operator stop responsive, but publish the final
        # plot only after the exit result. Do not start a render at a turn.
        finishing = self.external_program and (
            self.count >= self.total
            or self.stop.is_set()
            or self.trace.get("series", {}).get("state") == "turning"
        )
        self.preview_deferred = state == "running" and (
            finishing or (self.external_impedance and monotonic() >= self._preview_until)
        )
        return self.preview_deferred

    def view(self):
        selected, info, items, opts = super().view()
        if self.timed_impedance:
            info.update(total=None, variable=True)
        if info["state"] in ("stopped", "complete") and self._stop_at is not None:
            from voltlab.acquisition.trailer import remaining

            info["capture"].update(stopAt=self._stop_at, afterStop=info["points"] - self._stop_at)
            if summary := remaining(self.info):
                info["capture"]["remainder"] = summary
        if self.diagnostic:
            info["capture"]["diagnostic"] = dict(self.diagnostic)
        return selected, info, items, opts

    def _failed_start(self):
        """No empty VLT. Keep a separate instrument-only diagnostic."""
        trace = self.trace
        check = trace.get("connection_check")
        details = {
            "开始时间": self.created,
            "方法": self.method,
            "位置": self.info["连接位置"],
            "计划点数": self.total,
            "已收点数": 0,
            "固件": trace.get("firmware", {}).get("version"),
            "退出指令": "已发送" if trace.get("exit_sequence") == "sent" else "未确认",
            "端口关闭": "已确认" if trace.get("closed") is True else "未确认",
            "失败环节": "启动电位超限"
            if check and not check["passed"]
            else "等待首点"
            if self.spec is not None
            else "连接与通道核对",
        }
        if self.check:
            details["外接阻抗设置" if self.external_impedance else "外接采集设置" if self.external_program else "内置电阻设置"] = self.internal
        if self.timed_impedance:
            details["计划点数"] = None
            details["保护窗数"] = self.total
            series = trace.get("series", {})
            details["定时窗核查"] = series.get("timed_windows", [])
            details["定时未完成窗"] = series.get("timed_pending_pilot")
            details["定时异常原码"] = series.get("timed_unaccepted")
        if self.external_impedance and (rejected := trace.get("series", {}).get("rejected")):
            details["拒绝的阻抗原码"] = rejected
        if self.external_impedance and (failed := trace.get("series", {}).get("failed_transaction")):
            details["阻抗通信中断"] = failed
        if self.external_impedance and trace.get("series", {}).get("autorange"):
            details["自动量程预读"] = trace["series"]["autorange"]
        if self.external_impedance and trace.get("wave"):
            details["交流波形核对"] = trace["wave"]
        if check and check.get("kind") == "internal-1k":
            details["失败环节"] = {
                "offset": "自检零偏超限",
                "clipped": "灵敏度检查过载",
                "deviation": "首档灵敏度超限",
                "polarity": "内阻响应方向异常",
                "levels": "内阻两点电平异常",
                "response": "内阻估算超限",
                "zero": "采集档零点未确认",
                "baseline": "采集档零点超限",
                "ok": "内阻核对后未收到首点",
            }[check["reason"]]
            details["启动检查"] = check
        elif check and self.noise:
            details["失败环节"] = "ECN 零偏超限" if not check["passed"] else "等待 ECN 首点"
            details["启动检查"] = check
        elif check:
            details["启动检查"] = {
                k: check[k] for k in ("raw", "zero", "gain", "potential_V", "passed") if k in check
            }
        path = self.path.parent / "诊断" / (self.path.stem + ".usb.json")
        try:
            path.parent.mkdir(exist_ok=True)
            raw = json.dumps(details, ensure_ascii=False, allow_nan=False, indent=2)
            with path.open("x", encoding="utf-8") as fp:
                fp.write(raw + "\n")
            details["诊断文件"] = str(path)
        except (OSError, ValueError, TypeError):
            details["诊断文件"] = ""
        self.diagnostic = details

    def _work(self):
        problem = ""
        try:
            try:
                self.driver(
                    self.port,
                    confirmed=True,
                    interval=self.interval,
                    points=self.total,
                    trace=self.trace,
                    ready=self._ready,
                    received=self._sample,
                    cancel=self.stop.is_set,
                    **(dict(internal=self.internal) if self.check else {}),
                    **(dict(window_status=self._window_status) if self.external_impedance else {}),
                    **(dict(noise_current=True) if self.remote_noise else {}),
                )
            except Exception as exc:
                problem = str(exc) or type(exc).__name__
            with self._stop_lock:
                self._receiving = False
                if self._stop_at is not None:
                    self.info.update(
                        请求停止时已收点数=self._stop_at, 停止后收齐点数=self.count - self._stop_at
                    )
            closed = self.trace.get("closed") is True
            sent = self.trace.get("exit_sequence") == "sent"
            state = self.trace.get("series", {}).get("state")
            if self.trace.get("exit_sequence") == "pending" or self.trace.get("closed") is False:
                advice = (
                    "退出未确认，请保持模拟电解池接线并现场核实工作站状态"
                    if self.external_load else "退出未确认，请保持断开并现场核实仪器状态"
                )
                problem = (problem.rstrip("。 ") + "。 " if problem else "") + advice
            timed_series = self.trace.get("series", {}) if self.timed_impedance else {}
            timed_done = (
                self.timed_impedance and timed_series.get("timed_end") == "native-stored-time"
                and timed_series.get("received") == self.count and self.count >= 2
                and bool(timed_series.get("timed_windows"))
                and timed_series["timed_windows"][-1].get("ending") is True
            )
            done = state == "complete" and (timed_done if self.timed_impedance else self.count == self.total) and closed and sent and not problem
            if self.timed_impedance:
                self.info["定时窗核查"] = deepcopy(timed_series.get("timed_windows", []))
                self.info["定时结束"] = timed_series.get("timed_end")
                if timed_series.get("timed_pending_pilot"):
                    self.info["定时未完成窗"] = timed_series["timed_pending_pilot"]
                if timed_series.get("timed_unaccepted"):
                    self.info["定时异常原码"] = timed_series["timed_unaccepted"]
            if not done and not problem and state != "cancelled":
                problem = "收数或退出未完成，请核对仪器状态"
            self.info.update(退出序列="已发送" if sent else "未确认", 端口关闭=closed)
            if self.external_program and (failure := self.trace.get("series", {}).get("failed_transaction")):
                self.info["外接通信中断"] = deepcopy(failure)
            if self.external_program and (turn := self.trace.get("series", {}).get("tafel_turn")):
                self.info["Tafel 段间切换"] = deepcopy(turn)
            if self.external_program and (rejected := self.trace.get("series", {}).get("rejected")):
                self.info["拒绝的外接原码"] = rejected
            if self.external_impedance:
                if rejected := self.trace.get("series", {}).get("rejected"):
                    self.info["拒绝的阻抗原码"] = rejected
                if failed := self.trace.get("series", {}).get("failed_transaction"):
                    self.info["阻抗通信中断"] = failed
            if self.trace.get("stop"):
                # Preserve bounded tail diagnostics separately from samples.
                self.info["停止通信"] = self.trace["stop"]
            if self.check and self.trace.get("wave"):
                self.info["零转速表回执" if self.method == "HMV" else "交流波形核对"] = self.trace["wave"]
            if self.method == "IMP":
                timing = self.trace.get("communication") or dummy.frequency.communication(
                    self.trace.get("steps", ())
                )
                if timing["echoes"]:
                    self.info["重新握手（步骤、指令、首发及两次回显耗时 ms）"] = timing["echoes"]
                if timing["phase"]:
                    self.info["积分通信（步骤、首字节 ms、分段数、全程 ms）"] = timing["phase"]
            if (self.noise or self.check) and self.trace.get("connection_check"):
                self.info["启动检查"] = self.trace["connection_check"]
            if self.external_load and done:
                if self.external_program:
                    from voltlab.workflow.passive_record import verify
                else:
                    from voltlab.workflow.external_impedance_record import verify
                try:
                    verify(self._items("已收齐"), json.loads(self.initial), "complete")
                except Exception as exc:
                    done = False
                    problem = self.method + " 完成前复算失败：" + str(exc)
            if problem:
                self.info["恢复提示"] = problem
                if not self.count:
                    self._failed_start()
            elif self.timed_impedance and not self.count and (timed_series.get("timed_windows") or timed_series.get("timed_pending_pilot")):
                self._failed_start()
            with self.lock:
                self.message = problem
                self.waiting = ""
            # Distinguish a failed acquisition from a deliberate early stop.
            # Keep all committed points available for recovery.
            failed_impedance = self.external_load and bool(problem)
            if self.recorder and self.count:
                self._save(
                    "已收齐" if done else "异常中断" if problem else "手动停止",
                    "complete" if done else None if failed_impedance else "stopped",
                )
                if self.external_load and done:
                    from voltlab.workflow.sessions import load
                    try:
                        if load(self.path)[2] != "complete":
                            raise IOError("回读状态不符")
                    except Exception as exc:
                        # Never leave a false complete VLT if independent
                        # reopening fails. Keep all already committed blocks.
                        problem = self.method + " 完成记录回读失败：" + str(exc)
                        failed_impedance = True
                        with self.recorder.db:
                            self.recorder.db.execute("update run set state='incomplete'")
                        self.info["恢复提示"] = problem
                        self._save("异常中断")
                    else:
                        with self.lock:
                            self.state = "complete"
                if failed_impedance:
                    with self.lock:
                        self.accepting = False
                        self.state, self.error = "error", problem
            else:
                with self.lock:
                    self.accepting = False
                    self.state = "error" if failed_impedance else "stopped"
                    if failed_impedance:
                        self.error = problem
        except Exception as exc:
            with self.lock:
                self.accepting = False
                self.state = "error"
                self.error = str(exc) or type(exc).__name__
        finally:
            if self.recorder:
                self.recorder.close()
                if not self.count:
                    # No sample or revision was committed. Only this run's fresh empty file.
                    self.path.unlink(missing_ok=True)
            self.recorder = None
