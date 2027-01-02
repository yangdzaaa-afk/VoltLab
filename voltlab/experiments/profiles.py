"""Bounded previews of ideal setpoints. Never synthesize electrode responses."""

import math
from decimal import Decimal

import numpy as np

from voltlab.acquisition.checks.fourier import ftacv
from voltlab.acquisition.checks.hydrodynamic import hmv
from voltlab.acquisition.checks.linear_adc import MAX_STAIR_WINDOW, staircase_clock
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.pulse_clock import third_count
from voltlab.acquisition.decoders.scan_axis import intervals as step_count
from voltlab.data import impedance_bands as bands
from voltlab.data import impedance_program as impedance
from voltlab.data.fourier import orders
from voltlab.data.potential_program import intervals
from voltlab.experiments.current_design import assessed_clock
from voltlab.experiments.current_units import current_rebase
from voltlab.experiments.methods import FIELDS, LABELS, METHODS, PAGES, VOLTAGES, option_choices
from voltlab.experiments.step_values import steps


class Profile:
    # Segments after the displayed preview are counted analytically.
    def __init__(self, row, shift, summary):
        self.tech = k = row["tech"]
        self.reference_shift = shift
        # Use 0 only internally as an arithmetic identity when drawing a
        # known raw setpoint. The externally reported unknown stays null.
        self.shift = 0.0 if shift is None else shift
        self.potential_unit = "V vs. Ref" if shift is None else "V vs. RHE"
        self.raw = row["basis"] == "raw"
        self.summary = summary
        self.detail = row.get("detail", "full")
        self.x = []
        self.y = []
        self.unit = "Time (s)"
        self.axis = f"Potential ({self.potential_unit})"
        self.potentials = {}
        self.stage_rows = []
        self.warnings = []
        self.notes = ["参比换算条件未填写完整：只预览原始参比电位，不换算 RHE。"] if shift is None else []
        self.windows = []
        self.phases = []
        self.gaps = []
        self.samples = None
        self.duration = None
        self.note = ""
        self.recording = []
        self.current_density = row.get("currentBasis", "absolute") == "density"
        self.d = current_rebase(row, "absolute")
        if k == "lsv" and "openCircuit" not in self.d:
            self.d = dict(self.d, openCircuit="off")
        self.area = float(row["area"]) if self.current_density else None
        if self.area is not None:
            self.notes.append(
                f"电流密度输入；实际电流及变流速率按 {self.area:g} cm² 换算为 mA 与 mA/s。"
                "面积变化会重新计算实际电流，条件摘要列出实际值。"
            )
        if k in ("cp", "istep"):
            self.d.setdefault("controlRange", FIELDS["controlRange"][1])
        if k in ("ca", "cc", "step"):
            self.d = {"durationPolicy": "exact", **self.d}
        if k in ("cp", "cpcr", "istep", "ocp"):
            self.legacy_clock = "clockPolicy" not in self.d
            self.d.setdefault("clockPolicy", FIELDS["clockPolicy"][1])
        # Pre-existing plans keep the exact legacy relay and monitor count.
        if k == "be":
            self.d = {"auto": "off", "sens": "1e-4", **self.d}
        if k == "ipad":
            self.d = {"scales": "1", **self.d}
        if k == "ssf":
            self.d = {"aux": "off", **self.d}
        if k in ("eis", "impe", "impt") and "lineHz" not in self.d:
            self.d = dict(self.d, lineHz="50")
        self.opts = METHODS[k][1]
        for key in self.opts:
            field = self.d.get(key)
            if field is None or not str(field).strip():
                if key in ("charge", "endE", "beGuard", "beRunTime", "psaGuard"):
                    continue
                raise ValueError("请填写" + self.label(key))
            if key in VOLTAGES:
                self.volts(key)
            elif (k, key, field) == ("eis", "impedance", "ft"):
                # Older plans used ft for the single-frequency receiver.
                self.notes.append("旧方案的傅里叶设置沿用逐频测量，高频逐点做 FFT，不切换为多频激励。")
            elif (choices := option_choices(k, key)) and field not in dict(choices):
                raise ValueError("请核对" + self.label(key))
        self.quiet = self.num("qt", 0, 100000) if "qt" in self.opts else 0
        if k == "eis" and ("," in str(self.d["sens"]) or "，" in str(self.d["sens"])):
            self.impedance_sensitivities = bands.sensitivity_values(self.d["sens"])
            if self.is_on("auto"):
                raise ValueError("自动量程与分段灵敏度不能同时指定")
        elif "sens" in self.opts:
            self.num("sens", 1e-9 if k == "ecn" else 1e-12, 0.1)
        if "el" in self.opts and self.volts("el") >= self.volts("eh"):
            raise ValueError("低电位必须小于高电位")
        self.charge_limit = None
        if "charge" in self.opts and str(self.d.get("charge", "")).strip():
            # The vendored macro comparator contract admits up to 100,000 C.
            # A user-facing zero is ambiguous and must not silently disable
            # an enabled comparison; blank is the explicitly disabled form.
            if isinstance(self.d["charge"], bool):
                raise ValueError("累计电量截止需要有效数字，留空不设限")
            self.charge_limit = self.num("charge", 1e-12, 100000)
            self.notes.append(
                f"累计电量截止 |Q| ≥ {self.charge_limit:g} C（含等于，留空则不设限）。"
                "仅核对记录中首次达限位置，未验证真实仪器停止/回执。"
            )
        if self.is_on("auto"):
            self.notes.append("自动量程，手动灵敏度仅作记录")
        if self.is_on("aux"):
            self.notes.append("同步记录辅助信号，需核对外接输入")

    def label(self, key):
        return LABELS.get(self.tech, {}).get(key, FIELDS[key][0])

    def is_on(self, key):
        return key in self.opts and self.d.get(key) == "on"

    def num(self, key, lo=1e-12, hi=1e10, integer=False):
        try:
            n = float(self.d.get(key))
        except (ValueError, TypeError, OverflowError):
            n = math.nan
        if not math.isfinite(n) or not lo <= n <= hi or (integer and not n.is_integer()):
            kind = "整数" if integer else "数值"
            raise ValueError(f"{self.label(key)} 需要 {lo:g} 到 {hi:g} 之间的{kind}")
        return int(n) if integer else n

    def voltage(self, n):
        ref = n if self.raw else n - self.shift
        limit = 3.276 if self.tech == "ipad" else 10.0
        if not math.isfinite(ref) or abs(ref) > limit + 1e-9:
            raise ValueError(f"参比标度下的电位超出 ±{limit:g} V")
        return ref + self.shift

    def volts(self, key):
        if key not in self.potentials:
            v = self.voltage(self.num(key, -100, 100))
            self.potentials[key] = [v, v - self.shift]
        return self.potentials[key][0]

    def current(self, key):
        return self.num(key, -400, 400)

    def count(self, n, points=2, detail=3):
        # The queue validator doesn't allocate entire million-step previews.
        limit = detail if self.detail == "zoom" else max(1, 12000 // points)
        show = min(n, 1 if self.summary else limit)
        if show < n and not self.summary:
            self.notes.append(f"图中显示前 {show} / {n} 个单元，点数与时长按全部计算")
        return show

    def add(self, t, u):
        self.x.append(t)
        self.y.append(u)

    def phase(self, name, duration, condition="", repeat=1):
        self.phases.append([name, duration, condition, repeat])

    def level(self, t, dt, u, sample=0, opened=False):
        if dt <= 0:
            return t
        if opened:
            self.gaps.append([t, t + dt])
        else:
            self.add(t, u)
            self.add(t + dt, u)
        if sample and len(self.windows) < 100:
            self.windows.append([t + dt - sample, t + dt])
        return t + dt

    def init(self, u):
        if self.quiet:
            self.phase("静置", self.quiet, f"{u:.6g} V")
            self.level(0, self.quiet, u)
        else:
            self.add(0, u)
        return self.quiet

    def sweep(self, key1="ei", key2="ef"):
        a, b = self.volts(key1), self.volts(key2)
        if not 0.01 - 1e-10 <= abs(a - b) <= 13.1 + 1e-10:
            raise ValueError("电位扫描跨度需在 0.01 至 13.1 V 之间")
        return a, b

    def grid(self, a, b, step):
        count = math.ceil(round(abs(a - b) / step, 9))
        if count < 1 or step > abs(a - b) + 1e-10:
            raise ValueError("电位间隔不能大于扫描跨度")
        if abs(count * step - abs(b - a)) > 1e-8:
            self.warnings.append("步长无法整除电位跨度，理想波形最后一步缩短至终点。实际步进需核对")
        return count

    def linear(self):
        k = self.tech
        a = self.volts("ei")
        if k == "cv":
            lo, hi = self.sweep("el", "eh")
            if not lo <= a <= hi:
                raise ValueError("起点需要位于低、高电位之间")
            n = self.num("cl", 1, 1000000, True)
            targets = (hi, lo) if self.d["pn"] == "p" else (lo, hi)
            if a == targets[0]:
                raise ValueError("起始电位已在该方向的边界，请切换起始方向")
            last = self.volts("endE") if "endE" in self.potentials else targets[(n - 1) % 2]
            prev = targets[(n - 2) % 2] if n > 1 else a
            if (
                not min(prev, targets[(n - 1) % 2]) <= last <= max(prev, targets[(n - 1) % 2])
                or last == prev
            ):
                raise ValueError("指定末段终点需要位于最后一段的扫描方向内")
            full = hi - lo
            length = abs(last - prev) + (abs(a - targets[0]) + (n - 2) * full if n >= 2 else 0)
        else:
            a, b = self.sweep()
            if k == "lsv" and self.is_on("openCircuit"):
                self.notes.append(
                    "开路电位居中。预览起止电位只确定跨度和方向，启动时实测开路电位并平移两端，越界不扫描。"
                )
            n = self.num("segments", 1, 2, True) if k == "tafel" else 1
            targets = (b, a)
            last = targets[(n - 1) % 2]
            full = abs(b - a)
            length = n * full
        hold = self.num("hold", 0, 100000) if k == "tafel" and n > 1 else 0.0
        rate = (
            self.num("slow", 0.001, 10)
            if k == "tafel"
            else self.num("v", 0.001, 1e7 if k == "cv" else 2e7)
        ) / 1000
        step = self.num("si", {"cv": 0.1, "lsv": 0.001, "tafel": 1}[k], 50 if k == "tafel" else 64) / 1000
        if (
            step
            > min(full, abs(last - (targets[(n - 2) % 2] if n > 1 else a)), abs(a - targets[0])) + 1e-10
        ):
            raise ValueError("采样间隔超过某一段的电位跨度")
        t = self.init(a)
        for i in range(self.count(n, 1, 4)):
            u = last if i == n - 1 else targets[i % 2]
            t += abs(u - a) / rate
            self.add(t, u)
            if not i and hold:
                t += hold
                self.add(t, u)
            a = u
        if k == "tafel":
            self.samples = intervals(full, step) * n
            self.notes.append("各段从起点记录，停留不计点。试读按设定步长限于本段，不延伸到扫描范围外")
        else:
            self.samples = intervals(length, step)
        self.duration = self.quiet + length / rate + hold
        self.phase("线性扫描", length / rate, f"{rate * 1000:g} mV/s，{n} 段")
        if hold:
            self.phase("折返停留", hold)
        self.note = f"{rate * 1000:g} mV/s · {n} 段"
        self.notes.append(f"名义点间隔 {step / rate:.6g} s")
        if self.is_on("auto") and k in ("cv", "lsv") and rate > 0.01:
            self.warnings.append(f"{k.upper()} 自动量程仅核对至 10 mV/s。更快扫描请明确选择固定灵敏度")
        if k == "cv" and self.is_on("aux"):
            from voltlab.acquisition.checks.native_adc import MAX_SCAN_POINTS

            if self.samples > MAX_SCAN_POINTS // 2:
                self.warnings.append("双路扫描超过原厂显示容量，原厂可能放大采样间隔。此处保留输入的步长")
        if self.is_on("aux") and rate >= 0.25:
            self.warnings.append("高速扫描下需核对辅助输入及延迟传输")

    def ladder(self):
        k = self.tech
        a, b = self.sweep()
        step = self.num("si", 1, 50) / 1000
        # The host counts raw reference potentials. Changes of display scale
        # must use the same rounded setpoints as the editor's scale switch.
        x, y = (
            self.potentials[key][1] if self.raw else round(self.potentials[key][1], 9)
            for key in ("ei", "ef")
        )
        n = step_count(k.upper(), x, y, step)
        if not n:
            raise ValueError("当前步长与电位精度不足以得到一个完整台阶")
        segments = self.num("segments", 1, 1000, True) if k == "scv" else 1
        sign = 1 if b > a else -1
        turn = a + sign * n * step
        if abs(turn - b) > 1e-8:
            self.warnings.append(
                f"每段按 {n} 步计，步进边界为 {turn:.7g} {self.potential_unit}。没有额外补点"
            )
        amp = self.num("amp", -500 if k == "dpv" else 1, 500) / 1000 if "amp" in self.opts else 0
        if k == "dpv" and abs(amp) < 0.001:
            raise ValueError("DPV 脉冲振幅绝对值应为 1 至 500 mV")
        sine = k in ("acv", "shacv")
        if k == "swv":
            freq = self.num("freq", 1, 1e5)
            period = 1 / freq
        else:
            period = self.num(
                "period",
                {"scv": 0.001, "dnpv": 0.05, "acv": 0.1, "shacv": 0.1}.get(k, 0.01),
                2500 if k == "scv" else 50,
            )
        if sine:
            freq = self.num("freq", 0.1, 5000 if k == "shacv" else 10000)
            if period * freq < 1:
                raise ValueError("单个采样周期无法容纳一次完整交流振荡")
            if k == "shacv" and period < 1:
                self.notes.append("周期短于原厂参数窗的 1 s 下限，采集时按可容纳的整周期数核对")
        sw = (
            self.num("sample", 0.001 if k == "dnpv" else 0.0001, 50 if k == "scv" else 10)
            if "sample" in self.opts
            else 0
        )
        if k in ("dpv", "npv", "dnpv"):
            if k == "dnpv":
                w1 = self.num("width1", 0.001, 10)
                w2 = self.num("width2", 0.001, 10)
                if max(w1, w2) > 0.02:
                    self.warnings.append(
                        "脉宽超过默认的 20 ms，请核对周期与采样窗。原厂参数窗允许每段 10 ms 至 10 s"
                    )
                if min(w1, w2) < 0.01:
                    self.notes.append("脉宽短于原厂参数窗的 10 ms 下限，采集前按实际采样窗核对")
                if sw > 0.5:
                    self.warnings.append("DNPV 采样窗超过原厂参数窗的 0.5 s，仅可预览")
            else:
                w1 = self.num("width", 0.001, 10)
                w2 = 0.0
            if max(w1, w2) > period / 2 or w1 + w2 >= period:
                raise ValueError("脉宽不可超过周期的一半，且需保留基底时间")
            if sw > min(w1, w2 or w1) / 2:
                raise ValueError("采样窗不能超过最短脉宽的一半")
            if k in ("dpv", "npv"):
                ticks = int(single(single(sw) / single(2e-6)))
                self.recording.append(("实际积分窗", f"{ticks * 2} µs · {ticks} 次转换"))
                if sw == 0.00051:
                    self.notes.append(
                        "原厂在 510 µs 边界会漏写计数。将使用四字节模式积分 255 次，保留 510 µs。"
                    )
                elif abs(sw * 1e6 - ticks * 2) > 1e-6:
                    self.warnings.append(
                        f"按原厂 2 µs 采样时钟，输入窗 {sw * 1e6:g} µs 实际积分 {ticks * 2} µs"
                    )
        if k == "scv" and sw > period / 2:
            raise ValueError("采样窗不能超过阶梯周期的一半")
        if k == "scv" and period > 50:
            try:
                tick = staircase_clock(period)
            except ValueError as exc:
                self.warnings.append(str(exc))
            else:
                self.notes.append(f"按计时器字段换算，每步约 {tick:.9g} s")
            if sw > MAX_STAIR_WINDOW:
                self.warnings.append(
                    f"采样窗设置 {sw:g} s。原厂 ADC 累积上限为 {MAX_STAIR_WINDOW} s，按此上限采样"
                )
                sw = MAX_STAIR_WINDOW
        if amp:
            first = a + sign * min(abs(b - a), step)
            for base in (first, min(turn, b) if sign > 0 else max(turn, b)):
                for delta in (amp, -amp) if k == "swv" or sine else (amp * sign,):
                    if abs(base + delta - self.shift) > 10 + 1e-9:
                        raise ValueError("叠加激励后超出 ±10 V 参比电位范围")
        t = self.init(a)
        resolution = min(2500, max(20, int(math.ceil(period * freq * 24)))) if sine else 6
        nsteps = segments * n
        for i in range(self.count(nsteps, resolution)):
            seg, j = divmod(i, n)
            if k == "scv":
                u = a + sign * (n - j if seg % 2 else j) * step
            else:
                u = a + sign * min((j + 1) * step, abs(b - a))
            if k == "scv":
                t = self.level(t, period, u, sw)
            elif k == "swv":
                t = self.level(t, period / 2, u + sign * amp)
                t = self.level(t, period / 2, u - sign * amp)
            elif sine:
                # Avoid aliasing a high-frequency excitation into a spurious slow one.
                duration = min(period, 100 / freq)
                if duration < period:
                    self.notes.append("仅画首个电位的前 100 个正弦周期")
                z = np.linspace(0, duration, resolution + 1)
                self.x.extend(t + z)
                self.y.extend(u + amp * np.sin(2 * math.pi * freq * z))
                t += period
                if duration < period:
                    break
            else:
                t = self.level(
                    t,
                    period - w1 - w2,
                    u if k == "dpv" else a,
                    sw if k == "dpv" else 0,
                    k == "dnpv" and self.is_on("open1"),
                )
                t = self.level(t, w1, u + sign * amp if k == "dpv" else u, sw)
                if w2:
                    t = self.level(t, w2, u + sign * amp, sw)
        self.samples = nsteps
        self.duration = self.quiet + nsteps * period
        self.note = f"{nsteps} 步 · 周期 {period:.6g} s"
        self.phase("阶梯扫描", period, f"每步 {step * 1000:g} mV", nsteps)
        self.notes.append(
            {
                "dpv": "脉冲前、脉冲末各采一次，记录差值。负振幅使脉冲反向",
                "npv": "每次回到初始基底，在脉冲末采样",
                "dnpv": "每对脉冲末端各采一次，以第一脉冲电位为横轴",
                "swv": "每个半周期末采样，保存正向、反向及差值",
                "scv": "首个平台为初始电位，每步末端采样。折返点计入下一段首点",
                "acv": "交流叠加在阶梯电位上，分析基频响应",
                "shacv": "施加基频交流激励，分析二次谐波响应",
            }[k]
        )

    def signal_decade(self):
        value = self.num("sens", 1e-12, 0.1)
        decade = round(-math.log10(value))
        if not math.isclose(value, 10.0**-decade, rel_tol=1e-7):
            raise ValueError("本方法请选择 1e-1 至 1e-12 A/V 的十进制灵敏度档位")
        return decade

    def fourier(self):
        a, b = self.sweep()
        f = self.num("freq", 0.1, 50)
        amp = self.num("amp", 1, 500) / 1000
        n = self.num("total", 8192, 65536, True)
        pts = self.num("points", 4, 256, True)
        count = self.num("segments", 1, 2, True)
        signal = self.signal_plan = ftacv(
            self.potentials["ei"][1],
            self.potentials["ef"][1],
            amp,
            f,
            pts,
            n,
            count,
            decade=self.signal_decade(),
        )
        dt = 1 / (pts * f)
        duration = n * dt
        last = signal.potential(n - 1) + self.shift
        bands = len(orders(pts))
        self.recording = [
            ("采样", f"{pts * f:g} Hz · {dt * 1000:.5g} ms / 点"),
            ("交流周期", f"{n // pts:,} 个 · 每段 {n // pts // count:,} 个"),
            (
                "可分辨谐波",
                f"基频至第 {bands} 次 · {bands * f:g} Hz" if bands > 1 else f"仅基频 · {f:g} Hz",
            ),
            ("末点直流电位", f"{last:.6f} {self.potential_unit}"),
        ]
        if bands < 6:
            self.notes.append("需要第 6 次谐波时，请选择每周期至少 16 点")
        self.init(a)
        limit = min(n, 3 * pts if self.detail == "zoom" else 65536)
        idx = np.arange(min(limit, 2) + 1 if self.summary else limit + 1)
        if limit < n:
            self.notes.append("局部显示前三个交流周期")
        dc = np.interp(idx, [0, n], [a, b]) if count == 1 else np.interp(idx, [0, n / 2, n], [a, b, a])
        self.x.extend(self.quiet + idx * dt)
        self.y.extend(dc + amp * np.sin(2 * math.pi * idx / pts))
        self.duration = self.quiet + duration
        self.samples = n
        self.note = f"{n} 点 · {f * pts:g} Hz 采样"
        self.phase(
            "连续交流叠加",
            duration,
            f"{count} 段，名义扫速 {1000 * abs(b - a) * count / duration:.5g} mV/s",
        )
        if f * pts > 3000:
            self.warnings.append("按手册说明，超过 3 kHz 时可能在实验结束后才传输数据")

    def step_duration(self, duration, dt, label):
        points = intervals(duration, dt)
        actual = round(points * dt, 12)
        if math.isclose(actual, duration, rel_tol=1e-12, abs_tol=1e-12):
            return duration
        if self.d["durationPolicy"] != "native":
            self.warnings.append(f"{label}时长不能整除采样间隔。可选择按原厂取完整采样窗。")
            return duration
        self.recording.append((label + "时长", f"{duration:.12g} s → {actual:.12g} s · {points} 点"))
        return actual

    def chrono(self):
        k = self.tech
        a = self.volts("ei")
        if k == "ca":
            lo, hi = self.sweep("el", "eh")
            if not lo <= a <= hi:
                raise ValueError("请让初始电位处于高低限之间")
            pair = (hi, lo) if self.d["pn"] == "p" else (lo, hi)
        else:
            pair = (self.volts("ef"), a)
        if a == pair[0]:
            raise ValueError("第一步电位与初始值相同，请核对起始方向或电位")
        duration = self.num("pulse", 0.0001, 1000)
        dt = self.num("fast", 1e-6, 10)
        n = self.num("count", 1, 320, True)
        points = intervals(duration, dt)
        if not points:
            raise ValueError("采样间隔不能长于阶跃")
        duration = self.step_duration(duration, dt, "每步")
        minimum = 100 if n <= 2 else 5
        if points < minimum:
            self.warnings.append(f"当前 {n} 段方案每步不足 {minimum} 点，原机可能调整采样间隔")
        self.stage_rows = [[i + 1, duration, dt, pair[i % 2] - self.shift, None] for i in range(n)]
        t = self.init(a)
        for i in range(self.count(n)):
            t = self.level(t, duration, pair[i % 2])
        self.samples = points * n
        self.duration = self.quiet + duration * n
        self.phase("交替阶跃", duration, f"每步 {points} 点", n)
        self.note = f"{n} 步 · 每步 {duration:g} s"
        if self.is_on("aux") and dt < 0.005:
            self.warnings.append("CA 同步辅助输入要求采样周期至少 0.005 s")

    def amperometry(self):
        k = self.tech
        a = self.volts("ei")
        t = self.init(a)
        n = self.num("repeat", 10, 100000, True)
        phases = []
        if k == "tpa":
            for i in (1, 2, 3):
                dt = self.num("t" + str(i), 0.01 if i == 3 else 0, 32)
                if dt:
                    phases.append(
                        (
                            f"脉冲 {i}",
                            self.volts("e" + str(i)),
                            dt,
                            i == 3,
                            i == 1 and self.is_on("open1"),
                        )
                    )
            inc = self.num("incr", 0, 20) / 1000
            if inc:
                start, end = self.sweep("e3", "ef")
                n = third_count(start - self.shift, end - self.shift, inc)
                self.notes.append("第三脉冲以步进后电位作横轴，从第一步开始记点，重复次数由电位跨度决定")
                if abs(n * inc - abs(end - start)) > 1e-9:
                    self.warnings.append(
                        f"止于 {start + math.copysign(n * inc, end - start):.7g} {self.potential_unit}，不补越过终点的脉冲"
                    )
            self.notes.append("只在第三脉冲采样")
        else:
            for group in range(1 + (k == "ddpa")):
                suffix = "2" if group else ""
                dt = self.num("cleanT" + suffix, 0, 32)
                if dt:
                    phases.append(
                        (
                            "清洗 " + str(group + 1),
                            self.volts("clean" + suffix),
                            dt,
                            False,
                            self.is_on("open" + str(group + 1)),
                        )
                    )
                for i in (2 * group + 1, 2 * group + 2):
                    level = self.volts("e" + str(i))
                    phases.append((f"脉冲 {i}", level, self.num("t" + str(i), 0.01, 32), True, False))
            self.notes.append("清洗期间不采样。每对脉冲分别保留分量和差值")
        self.notes.append(
            "按 21.02 的 50 Hz 配置，累积计数相当于脉宽的三分之一。图示与试读取末三分之一，实际采样位置未测"
        )
        if any(single(dt) < single(0.001) for _, _, dt, _, _ in phases):
            self.notes.append(
                "短于 1 ms 的清洗或调理段在原厂请求中循环计数为零。预览和时间轴保留设定时长，接通电位仍须核对"
            )
        period = sum(dt for _, _, dt, _, _ in phases)
        for name, u, dt, sample, opened in phases:
            self.phase(name, dt, "开路" if opened else f"{u:g} V" + (" · 末段采样" if sample else ""), n)
        for j in range(self.count(n, 2 * len(phases))):
            for name, u, dt, sample, opened in phases:
                if k == "tpa" and inc and sample:
                    u = start + math.copysign(min((j + 1) * inc, abs(end - start)), end - start)
                t = self.level(t, dt, u, dt / 3 if sample else 0, opened)
        self.duration = self.quiet + n * period
        self.samples = n
        self.note = f"{n} 周期 · 每周期 {period:.5g} s"

    def ipad(self):
        n = self.num("repeat", 5, 65535, True)
        phases = [
            ("起始保持", "ei", "t1"),
            ("正向扫描", "peak", "forward"),
            ("反向扫描", "ret", "backward"),
            ("保持", "stay", "stayT"),
            ("氧化", "ox", "oxT"),
            ("还原", "red", "redT"),
        ]
        seq = []
        for i, (name, u, key) in enumerate(phases):
            dt = self.num(key, 0.15 if i in (1, 2) else 0.05, 1)
            v = self.volts(u)
            self.phase(name, dt, f"{v:g} V", n)
            seq.append((v, dt))
        period = sum(dt for _, dt in seq)
        t = self.init(self.volts("ei"))
        for j in range(self.count(n, 10)):
            start = t
            for i, (voltage, dt) in enumerate(seq):
                if i in (1, 2):
                    t += dt
                    self.add(t, voltage)
                else:
                    t = self.level(t, dt, voltage)
            if j < 100:
                self.windows.append([start + seq[0][1] - 0.01, start + sum(u[1] for u in seq[:3]) + 0.01])
        self.samples = n
        self.duration = self.quiet + n * period
        self.note = f"六步积分 · {n} 周期"
        self.notes.append("由起始保持末 10 ms 开始，经过正反扫描，到第四步前 10 ms 结束积分")

    def step_table(self):
        current = self.tech == "istep"
        n = self.num("cycles", 1, 10000, True)
        dt = self.num("dt", 1e-5 if current else 1e-4, 1)
        rows = steps(self.d["currents" if current else "steps"], 2, 12)
        t = 0.0
        plan = None
        if current:
            self.axis = "Current (mA)"
            for i, (ma, duration) in enumerate(rows, 1):
                if abs(ma) > 400:
                    raise ValueError(f"第 {i} 步超过设定的 ±400 mA 范围")
                if not 0 <= duration <= 100000:
                    raise ValueError(f"第 {i} 步时长应在 0 到 100000 s 之间")
            plan, dt = assessed_clock(self, dt, rows)
            self.current_plan = plan
            if plan:
                rows = [(s.ma, s.count * dt) for s in plan.steps]
        else:
            t = self.init(self.volts("ei"))
            if not self.is_on("electrode"):
                self.warnings.append("工作电极 1 设为断开，图示仅表示设定序列")
        seq = []
        for i, (u, duration) in enumerate(rows, 1):
            if not current and not 0 <= duration <= 10000:
                raise ValueError(f"第 {i} 步时长应在 0 到 10000 s 之间")
            if not duration:
                continue
            if duration < dt or (current and not plan and duration < 0.0009999):
                if current:
                    self.warnings.append(f"第 {i} 步短于 1 ms 或一个采样周期，已跳过")
                    continue
                raise ValueError(f"第 {i} 步短于采样间隔")
            if not current:
                duration = self.step_duration(duration, dt, f"第 {i} 步")
            v = u if current else self.voltage(u)
            seq.append((v, duration))
            if not current:
                self.stage_rows.append([i, duration, dt, v - self.shift, None])
            self.phase(f"阶跃 {i}", duration, f"{v:.5g} " + ("mA" if current else "V"), n)
        if not seq:
            raise ValueError("至少需要一个有效阶跃")
        for _ in range(self.count(n, len(seq) * 2)):
            for v, duration in seq:
                t = self.level(t, duration, v)
        self.duration = self.quiet + n * sum(dur for _, dur in seq)
        self.samples = plan.count if plan else n * sum(intervals(dur, dt) for _, dur in seq)
        self.note = f"{len(seq)} 步 × {n} 次"
        if current:
            self.notes.append("到达任一电位限值可能提前终止")

    def ssf(self):
        dt = self.num("dt", 0.0001, 1)
        de = self.num("si", 1, 50) / 1000
        t = self.init(self.volts("ei"))
        points = 0
        phases = 0
        pairs = steps(self.d["sequence"], 5, 6)
        if self.is_on("aux"):
            from voltlab.acquisition.checks.ssf_scan import validate_auxiliary

            validate_auxiliary(pairs, dt)
            self.recording.append(("辅助电压", "与扫描及阶跃电流同步 · 不做参比换算"))
        for i, (s, e, rate, v, duration) in enumerate(pairs, 1):
            a, b, u = map(self.voltage, (s, e, v))
            if max(a, b, u) - min(a, b, u) > 13.1 + 1e-10 or not 0 <= duration <= 10000:
                raise ValueError(f"第 {i} 组电位跨度或时长超出范围")
            if abs(a - b) >= 0.01 - 1e-10:
                if not 0.1 <= rate <= 50000 or de > abs(a - b) + 1e-10:
                    raise ValueError(f"第 {i} 组请核对扫速和采样间隔")
                seconds = abs(a - b) * 1000 / rate
                self.phase(f"扫描 {2 * i - 1}", seconds, f"{a:g} → {b:g} V · {rate:g} mV/s")
                self.add(t, a)
                t += seconds
                self.add(t, b)
                points += intervals(abs(a - b), de)
                self.stage_rows.append(
                    [2 * i - 1, seconds, de * 1000 / rate, a - self.shift, b - self.shift]
                )
                phases += 1
            elif a != b:
                self.warnings.append(f"第 {i} 组扫描不足 10 mV，按手册跳过")
            if duration >= 0.001 and intervals(duration, dt) >= 3:
                self.phase(f"阶跃 {2 * i}", duration, f"{u:g} V")
                t = self.level(t, duration, u)
                points += intervals(duration, dt)
                self.stage_rows.append([2 * i, duration, dt, u - self.shift, None])
                phases += 1
            elif duration:
                self.warnings.append(f"第 {i} 组阶跃不足 1 ms 或少于 3 点，按手册跳过")
        if not phases:
            raise ValueError("至少需要一个有效的扫描或阶跃")
        self.duration = t
        self.samples = points
        self.note = f"扫描与阶跃 · {phases} 段"

    def hold(self):
        k = self.tech
        duration = self.num(
            "duration",
            {"ecn": 10, "impt": 1}.get(k, 0.001),
            {"it": 10_000_000, "be": 100_000_000, "ecn": 100_000}.get(k, 500_000),
        )
        dt = (
            self.num("zdt", 1, 20000)
            if k == "impt"
            else self.num(
                "dt", *{"it": (1e-6, 50), "ocp": (1e-6, 50), "ecn": (0.01, 10), "be": (0.01, 100)}[k]
            )
        )
        if dt > duration and k != "be":
            raise ValueError("采样周期超过时长")
        if k == "ocp" and dt < 0.00035:
            from voltlab.acquisition.checks.native_adc import open_clock

            from .current_design import interval_label
            from .sample_ocp import count_mismatch

            try:
                selection = open_clock(dt, duration)
            except ValueError as exc:
                self.warnings.append(str(exc))
            else:
                effective = dt * selection.multiplier
                expected = intervals(duration, effective)
                if selection.timer.count != expected:
                    self.warnings.append(
                        count_mismatch(effective, duration, selection.timer.count, expected)
                    )
                if selection.multiplier > 1:
                    original = intervals(duration, dt)
                    label = interval_label(round(effective * 1e6))
                    if selection.wrapped_count is not None:
                        self.warnings.append(
                            f"原厂 32 位计数回绕会误发 {selection.wrapped_count} 点。倍增按完整时长重算，不采用截断值"
                        )
                    if self.d["clockPolicy"] == "native":
                        self.recording.extend([("输入点数", f"{original:,} 点"), ("实际采样间隔", label)])
                        self.notes.append(
                            f"原厂缓存超限，采样间隔按输入的 {selection.multiplier} 倍执行，初始滤波设置不变"
                        )
                        dt = effective
                    else:
                        self.warnings.append(
                            f"开路仪器缓存超过 262120 点，原设置未改变。选择按原厂倍增后使用 {label}，预计 {selection.timer.count:,} 点"
                        )
        # Avoid losing a whole cycle on long exact periods. Buffered OCPT uses
        # the effective interval after applying the selected clock policy.
        self.samples = (
            int(Decimal(str(self.d["duration"])) // Decimal(str(self.d["dt"])))
            if k == "it" or (k == "ocp" and float(self.d["dt"]) >= 0.00035)
            else intervals(duration, dt)
        )
        if k == "ocp":
            self.ocp_interval = dt
        if k == "ocp" and self.d["clockPolicy"] == "native":
            self.recording.append(("预计末点", f"{self.samples * dt:.12g} s · {self.samples:,} 点"))
        if k == "ecn":
            from voltlab.acquisition.checks.noise import point_count

            self.samples = point_count(duration, dt)
            if abs(self.samples * dt - duration) > 1e-9:
                self.notes.append(f"ECN 按最接近的完整采样周期停止，预计末点 {self.samples * dt:g} s")
        self.note = f"每 {dt:g} s 记录一次"
        self.duration = self.quiet + duration
        if k in ("ocp", "ecn"):
            if k == "ocp" and dt < 0.00199999 / 6:
                self.notes.append("高速开路电位先在仪器缓存，再回传读数。电位提醒依据收到的数据更新")
            self.add(self.quiet, 0)
            self.add(
                self.samples * dt if k == "ocp" and self.d["clockPolicy"] == "native" else self.duration,
                self.samples,
            )
            self.axis = "Sampling intervals"
            if self.quiet:
                self.phase("静置", self.quiet)
            self.phase("自由记录", duration, "不施加激励")
            self.notes.append("纵轴为已安排的采样间隔数，不预测电位或噪声")
            return
        u = self.volts("ei")
        if k == "be":
            from voltlab.acquisition.checks.be_history import MAX_WORDS, clock, run_windows

            timing = clock(dt)
            spacing = timing.group / 100 if timing.width == 3 else dt
            pre = self.num("preTime", 0, 100_000 if "beRunTime" in self.d else 1e6)
            if pre:
                self.level(0, pre, self.volts("pre"))
                self.phase("预电解", pre, f"{self.volts('pre'):g} V")
            if str(self.d.get("beRunTime", "")).strip():
                seconds = self.num("beRunTime", 10, 100_000_000)
                self.note += f" · 正式电解 {seconds:g} s 截止"
                windows = run_windows(timing, seconds)
                if windows is None:
                    self.warnings.append(
                        "正式段原厂单精度时钟在目标时间前停止递增，继续转换也无法到时。未更改记录间隔。"
                    )
                else:
                    self.notes.append(
                        f"正式段逐次累加采样时间，不计预电解。按原厂时钟，预计第 {windows:,} 个完整记录窗到时，"
                        f"按记录间隔折算 {windows * spacing:.9g} s。"
                    )
                    if windows < 2:
                        self.warnings.append("首个记录窗即达运行时间，只能保留原始读数，无法形成曲线。")
            if duration < 2 * spacing:
                self.notes.append("预览时段不足两个完整记录窗，离线试读需延长预览。")
            if str(self.d.get("beGuard", "")).strip():
                guard = self.num("beGuard", 2 * spacing, spacing * (MAX_WORDS // timing.group))
                if abs(round(guard / spacing) * spacing - guard) > 1e-8:
                    raise ValueError(f"保护时长须为实际记录间隔 {spacing:g} s 的整数倍")
                self.notes.append(f"实测截止优先。{guard:g} s 的计划点数用尽仍未达限时，保留不完整记录。")
            ratio = self.num("ratio", 0, 100)
            self.level(pre, duration, u)
            self.phase("电解", None, f"终止电流比 {ratio:g}%")
            if abs(timing.spacing - dt) > dt * 1e-7:
                self.notes.append(
                    f"记录间隔设置为 {dt:g} s。按 21.02 的合并规则，试读每 {timing.spacing:.7g} s 存一次，共 {timing.group} 个读数。"
                )
            if 0 < pre <= 0.0001:
                self.notes.append("原厂 21.02 及试读在此时长跳过预电解。")
            self.notes.append(f"图中预览 {duration:g} s 电解，正式段按所设截止条件中先满足的条件结束")
            self.duration = None
            self.samples = None
            return
        t = self.init(u)
        if k == "impt":
            f = self.num("freq", 1e-4, 1e6)
            amp = self.num("amp", 0.1, 1500) / 1000
            nc = self.num("zcycles", 1, 100, True)
            if abs(u - self.shift) + amp > 10 + 1e-9:
                raise ValueError("叠加交流激励后超出 ±10 V 参比电位范围")
            period = impedance.spacing(dt, f, nc)
            if period > dt:
                self.warnings.append(
                    f"设置间隔 {dt:g} s，完成测量周期至少需 {period:.7g} s。按此下限试读，实际记录还可能更慢。"
                )
                dt = period
                self.samples = intervals(duration, dt)
                self.note = f"每点至少 {dt:.7g} s"
                if not self.samples:
                    self.warnings.append("设定时长内没有完整采样窗，请延长实验时间或提高频率")
            self.notes.append(f"偏置上叠加 {amp * 1000:g} mV、{f:g} Hz 交流，图示为理想激励")
            z = np.linspace(0, min(duration, (3 if self.detail == "zoom" else 100) / f), 2401)
            self.x.extend(t + z)
            self.y.extend(u + amp * np.sin(2 * math.pi * f * z))
            if z[-1] < duration:
                self.notes.append(f"仅画激励的前 {z[-1]:.5g} s")
        else:
            self.level(t, duration, u)
        self.phase("定时记录", duration, f"{dt:g} s 间隔")

    def impedance(self):
        u = self.volts("ei")
        amp = (
            self.num("amp", 0.01 if self.tech == "eis" else 1, 700 if self.tech == "eis" else 1500) / 1000
        )
        if self.quiet:
            self.phase("静置", self.quiet, f"{u:g} V")
        if self.tech == "impe":
            a, b = self.sweep()
            f = self.num("freq", 0.0001, 1e5)
            self.num("zcycles", 1, 100, True)
            step = self.num("si", 1, 250) / 1000
            raw = (float(a - self.shift), float(b - self.shift), step)
            self.y = impedance.biases(*raw) + self.shift
            n = len(self.y) - 1
            self.unit = "Point"
            self.x = np.arange(1, n + 2)
            if abs(b - self.y[-1]) > 1.1e-9:
                self.warnings.append(
                    f"距终点还差 {abs(b - self.y[-1]) * 1000:.5g} mV，不足一个步长。最后一个偏置为 {self.y[-1]:.7g} {self.potential_unit}，未补点。"
                )
            if not self.summary and len(legacy := impedance.legacy_biases(*raw)) != n + 1:
                self.notes.append(
                    f"原厂 21.02 累加单精度步长并允许越过终点 0.1 mV，预计 {len(legacy)} 点。这里按完整步长取 {n + 1} 点。"
                )
            self.note = f"{n + 1} 个偏置点 · {f:g} Hz"
            self.samples = n + 1
            self.phase("逐点测量", None, f"{f:g} Hz，{amp * 1000:g} mV", n + 1)
            self.notes.append("横轴为点号，图示直流偏置。实际耗时取决于逐点测量和稳定时间")
            peak = max(abs(a - self.shift), abs(b - self.shift))
        else:
            high, low = self.num("high", 1e-4, 2e6), self.num("low", 1e-5, 1e5)
            grid = {k: bands.parse(k, self.d[k]) for k in bands.WIDTHS}
            if hasattr(self, "impedance_sensitivities"):
                grid["sens"] = self.impedance_sensitivities
            ppd = grid["ppd"]
            if low >= high:
                raise ValueError("起始高频应大于低频")
            if any(isinstance(v, tuple) for v in grid.values()):
                from voltlab.acquisition.checks.frequency import band_preview

                self.y = np.asarray([t.frequency for t in band_preview(dict(self.d, **grid))])
                self.notes.append("按频段设置，0 点频段跳过。图示采样频率，自动选档时可随工频同步变化。")
            else:
                self.y = impedance.frequencies(high, low, ppd)
            n = len(self.y)
            self.unit, self.axis = "Point", "Frequency (Hz)"
            self.x = np.arange(1, n + 1)
            self.samples = n
            self.note = f"{n} 个频点 · {amp * 1000:g} mV"
            cycles = [
                self.num(f"n{j}", 1, maximum, True) for j, maximum in enumerate((25, 25, 25, 25, 4), 1)
            ]
            seconds = 0.0
            for freq in self.y:
                if freq < 1.0:
                    index = impedance.band(freq) - 1
                    seconds += cycles[index] / freq
            self.phase("变频扫描", None, f"{high:g} → {low:g} Hz")
            self.notes.append("图示频率计划，不预测阻抗或实际耗时")
            if seconds:
                self.notes.append(f"低于 1 Hz 的指定周期合计约 {seconds:.6g} s，不含高频、稳定与切换")
            peak = abs(u - self.shift)
        if peak + amp > 10 + 1e-9:
            raise ValueError("叠加交流激励后超出 ±10 V 参比电位范围")

    def modulation(self):
        a, b = self.sweep()
        step = self.num("si", 1, 20) / 1000
        f = self.num("modfreq", 1, 5)
        if f != int(f):
            self.notes.append("原厂参数窗只接收整数 Hz，调制时钟支持小数频率。转速输出需另行核验")
        rpm = self.num("rpm", 0, 10000)
        amp = self.num("modulation", 0, 3600)
        periods = self.num("cycles", 1, 10, True)
        signal = self.signal_plan = hmv(
            self.potentials["ei"][1],
            self.potentials["ef"][1],
            step,
            rpm,
            amp,
            f,
            periods,
            decade=self.signal_decade(),
        )
        n = signal.count
        last = signal.coordinate(n) + self.shift
        self.recording = [
            ("目标转速", f"{min(signal.speeds):.5g} – {max(signal.speeds):.5g} rpm"),
            ("每步时长", f"{periods / f:.5g} s · {periods} 个周期"),
            ("首个记录点", f"{signal.coordinate(1) + self.shift:.5f} {self.potential_unit}"),
            ("末个记录点", f"{last:.5f} {self.potential_unit}"),
        ]
        if abs(last - b) > 2e-6:
            self.warnings.append(f"距终点还差 {abs(last - b) * 1000:.4g} mV，不足一个完整步长，未补点")
        if self.detail == "zoom":
            self.axis = "Rotation rate (rpm)"
            self.x = np.arange(200 * periods + 1) / (200 * f)
            self.y = np.r_[rpm, np.tile(signal.speeds, periods)]
            self.notes.append("每周期显示转速表中的 200 个设定值，实际转速需由旋转电极确认")
        else:
            self.unit = "Step"
            self.x = np.arange((min(n, 1) if self.summary else n) + 1)
            self.y = [a] + [signal.coordinate(j) + self.shift for j in range(1, len(self.x))]
        self.samples = n
        self.note = f"{n} 步 · 转速调制 {f:g} Hz"
        self.duration = self.quiet + n * periods / f
        self.phase(
            "转速调制", periods / f, f"中心 {rpm:g} rpm · 调制参数 {amp:g} rpm · 每步 {periods} 周期", n
        )
        self.notes.append("调制施加在转速平方根上。时长不计外设响应延迟")

    def controlled_current(self):
        self.axis = "Current (mA)"
        a = self.current("current")
        k = self.tech
        if k == "psa":
            if a < 0:
                raise ValueError("溶出电流用非负幅值填写")
            dt = self.num("dt", 0.0001, 50)
            if str(self.d.get("psaGuard", "")).strip():
                self.num("psaGuard", dt, 5_000_000 * dt)
            deposit = self.num("deposit", 0, 1e6)
            duration = self.num("duration", dt, 1e8)
            u = self.volts("ei")
            if u == self.volts("ef"):
                raise ValueError("沉积与终止电位应不同")
            self.current_plan, _ = assessed_clock(self, dt)
            self.phase("沉积", deposit, f"{u:g} V")
            if self.quiet:
                self.phase("静置", self.quiet)
            self.phase("溶出", None, f"{a:g} mA，终止电位 {self.volts('ef'):g} V")
            self.add(deposit + self.quiet, a)
            self.add(deposit + self.quiet + duration, a)
            self.axis = "Current magnitude (mA)"
            self.note = f"沉积 {deposit:g} s · 溶出 {a:g} mA"
            self.notes.append("仅画溶出电流幅值，达到终止电位时结束，预览时段不是限时")
            return
        dt = self.num("dt", 1e-5, 32 if k == "cpcr" else 500)
        if k == "cpcr":
            b = self.current("final")
            if abs(a - b) < 1e-6:
                raise ValueError("起止电流至少相差 1 nA")
            rate = self.num("rate", 1e-9, 100)
            self.duration = abs(b - a) / rate
            if self.duration < dt:
                raise ValueError("采样周期超过扫描时长")
            plan, dt = assessed_clock(self, dt)
            self.current_plan = plan
            self.samples = plan.count if plan else intervals(self.duration, dt)
            if plan:
                elapsed = self.samples * dt
                if abs(self.duration - elapsed) > dt * 0.001:
                    self.warnings.append(f"扫描时长按采样周期取整，预计 {elapsed:.8g} s")
                self.duration = elapsed
            self.add(0, a)
            self.add(self.duration, b)
            self.note = f"{rate:g} mA/s · 电流斜坡"
            self.phase("恒速变流", self.duration, f"{a:g} → {b:g} mA")
            self.notes.append("到达任一电位限值可能提前终止")
            return
        b = self.current("anodic")
        n = self.num("segments", 1, 1000000, True)
        first = int(self.d["initial"] == "a")
        values = (a, b)
        times = (self.num("cathTime", 0.005, 100000), self.num("anTime", 0.005, 100000))
        holds = (self.num("lowT", 0, 100000), self.num("highT", 0, 100000))
        if dt > min(times) and (n > 1 or times[first] < dt):
            raise ValueError("记录间隔超过恒流段时长")
        if n > 1 and a * b >= 0:
            self.warnings.append("两段设定没有换向，请核对电流极性")
        plan, dt = assessed_clock(self, dt)
        self.current_plan = plan
        if plan:
            times = tuple(num * dt for num in plan.counts[:2])
            holds = tuple(num * dt for num in plan.counts[2:])
        counts = [n // 2, n // 2]
        counts[first] += n % 2
        t = 0.0
        for j in range(self.count(n, 4, 4)):
            i = (first + j) % 2
            t = self.level(t, times[i], values[i])
            if holds[i]:
                self.gaps.append([t, t + holds[i]])
                t += holds[i]
        for i in (first, 1 - first):
            if counts[i]:
                self.phase(
                    ("阴极", "阳极")[i],
                    times[i],
                    f"{values[i]:g} mA · 限位保持 {holds[i]:g} s",
                    counts[i],
                )
        self.note = f"{n} 段 · " + ("电位优先" if self.d["switch"] == "potential" else "时间优先")
        if self.d["switch"] == "time" and not any(holds):
            self.duration = sum(c * t for c, t in zip(counts, times))
            self.samples = (
                plan.voltage_count if plan else sum(c * intervals(t, dt) for c, t in zip(counts, times))
            )
            self.notes.append("提前触及电位限值时可提前换向，时长和点数按完整恒流段估算")
        else:
            self.notes.append(
                "按设定时长示意，实际切换取决于电位。"
                + ("空白处表示限位保持，电流由测量决定" if any(holds) else "")
            )

    def render(self):
        k = self.tech
        if k in ("cv", "lsv", "tafel"):
            self.linear()
        elif k in ("scv", "dpv", "npv", "dnpv", "swv", "acv", "shacv"):
            self.ladder()
        elif k in ("ca", "cc"):
            self.chrono()
        elif k == "ftacv":
            self.fourier()
        elif k in ("dpa", "ddpa", "tpa"):
            self.amperometry()
        elif k == "ipad":
            self.ipad()
        elif k == "ssf":
            self.ssf()
        elif k in ("step", "istep"):
            self.step_table()
        elif k in ("ocp", "it", "ecn", "be", "impt"):
            self.hold()
        elif k in ("eis", "impe"):
            self.impedance()
        elif k == "hmv":
            self.modulation()
        elif k in ("cp", "cpcr", "psa"):
            self.controlled_current()
        else:
            raise ValueError("方法标识无效")
        if self.detail == "zoom" and self.quiet and self.unit == "Time (s)" and k != "hmv":
            # Keep quiet time in totals, exclude it from the detailed time axis.
            visible = np.asarray(self.x) >= self.quiet
            self.x = np.asarray(self.x)[visible] - self.quiet
            self.y = np.asarray(self.y)[visible]
            self.gaps = [[a - self.quiet, b - self.quiet] for a, b in self.gaps]
            self.windows = [[a - self.quiet, b - self.quiet] for a, b in self.windows]
            self.notes.insert(0, f"局部图从静置结束时刻计时，略去前 {self.quiet:g} s")
        if self.windows and len(self.windows) <= 32:
            self.notes.append("浅绿色阴影表示采样或积分时间窗")
        if self.gaps and k != "cp":
            self.notes.append("开路时段不施加指定电位，图中留空")
        if self.current_density and self.axis in ("Current (mA)", "Current magnitude (mA)"):
            self.y = np.asarray(self.y) / self.area
            self.axis = self.axis.replace("(mA)", "(mA cm⁻²)").replace("Current", "Current density")
        stop_condition = None
        run_time = (
            self.num("beRunTime") if k == "be" and str(self.d.get("beRunTime", "")).strip() else None
        )
        if self.charge_limit is not None or run_time is not None:
            stop_condition = dict(
                chargeC=self.charge_limit,
                timeLimitS=self.num("duration") if self.tech == "it" else run_time,
                previewMaxDurationS=self.duration,
                previewMaxSamples=self.samples,
                verifiedHardwareStop=False,
            )
            if self.tech == "it":
                self.note += f" · |Q| ≥ {self.charge_limit:g} C"
                self.notes.append(
                    f"计划：累计电量达限或采集时长 {self.num('duration'):g} s 到达，以先出现为目标；"
                    "图为未提前截止的全时长预览，点数和时长是上限。离线回放不删除后续记录。"
                )
        return dict(
            **({"stopCondition": stop_condition} if stop_condition else {}),
            shift=self.reference_shift,
            values=(
                self.potentials
                if self.reference_shift is not None
                else {k: [None, v[1]] for k, v in self.potentials.items()}
            ),
            note=self.note,
            duration=self.duration,
            x=np.asarray(self.x),
            y=np.asarray(self.y),
            unit=self.unit,
            axis=self.axis,
            samples=self.samples,
            phases=self.phases,
            windows=self.windows,
            gaps=self.gaps,
            page=PAGES[k],
            notes=self.notes,
            warnings=self.warnings,
            recording=self.recording,
        )
