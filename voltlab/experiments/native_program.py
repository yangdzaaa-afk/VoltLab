"""Dry CHI660E physical encoding. No fixture selection, serial access or run authority."""

from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import (
    current_ramp,
    dac,
    native_adc,
    quiet,
    spectral,
    step_levels,
)
from voltlab.acquisition.requests import SITES, WORDS
from voltlab.data.impedance_program import legacy_biases

from . import sample_be, sample_impedance, sample_linear, sample_pulse, sample_ssf, sample_steps
from .bench_impedance import impedance, integer, number
from .bench_program import configuration
from .methods import CODES, METHODS, acquisition_fields, sensitivity_code
from .operating_plan import compile_operating_plan
from .station import resolve_drive, resolve_modulation, resolve_phases


def _whole(fields, key, scale=1):
    return integer(number(fields[key]) * scale, key)


def _code(fields):
    return sensitivity_code(number(fields["sens"]))


def adc(row, *, ratio=1.0, centered=None):
    if centered is not None and (row["tech"] != "lsv" or row["fields"].get("openCircuit") != "on"):
        raise ValueError("仅开路居中的 LSV 使用实测扫描端点")
    # This option selects host display scales. It never changes the
    # physical relay, the ADC conversion or the instantaneous cutoff.
    if row["tech"] in ("it", "dpa", "ddpa", "tpa", "ipad") and str(
        row["fields"].get("scales", "1")
    ) not in (
        "1",
        "2",
        "3",
    ):
        raise ValueError("运行时电流标度数须为 1、2 或 3")
    base = (
        sample_ssf.compile_adc(row, _code(row["fields"]))
        if row["tech"] == "ssf"
        else sample_steps.compile_adc(row, _code(row["fields"]), ratio=ratio)
        if row["tech"] in sample_steps.METHODS
        else sample_pulse.compile_adc(row, _code(row["fields"]), ratio=ratio)
        if row["tech"] in sample_pulse.METHODS
        else sample_linear.compile_adc(row, _code(row["fields"]))
        if row["tech"] in sample_linear.METHODS
        else _primary_adc(row, ratio=ratio, centered=centered)
    )
    return quiet.prepare(base, float(number(row["fields"].get("qt", 0))))


def _primary_adc(row, *, ratio, centered=None):
    """Use raw setpoints after coordinate conversion. Never round a DAC input."""
    f = row["fields"]
    tech = row["tech"]
    if f.get("auto", "off") not in (("on", "off") if tech in ("cv", "lsv") else ("off",)) or f.get(
        "aux", "off"
    ) not in ("on", "off"):
        raise ValueError("auto / aux 需要独立的变档或辅助通道，不能套用单通道定量程")
    code = _code(f)
    if tech == "it":
        us = _whole(f, "dt", 1_000_000)
        return native_adc.timed_voltage_us(
            float(number(f["ei"])),
            us,
            integer(number(f["duration"]) * 1_000_000 / us, "duration / dt"),
            code,
            ratio=ratio,
            auxiliary=f.get("aux") == "on",
        )
    # RHE translation shifts every absolute level by the same fractional mV.
    # Check distances independently of that offset. Fractional CV/LSV
    # windows are integer groups of the underlying DAC increment.
    start = number(f["ei"])
    origin = float(start) if centered is None else centered[0]
    a = int(round(start * 1000 if centered is None else origin * 1000))
    fine = number(f["si"]) < 1

    def distance(mv, key):
        if not fine:
            return integer(mv, key)
        if mv * 10 != (mv * 10).to_integral_value():
            raise ValueError(f"{tech.upper()} 小步长和扫描跨度须匹配 0.1 mV 的电位增量，不自动取整")
        return Fraction(mv)

    def relative(key):
        return a + distance((number(f[key]) - start) * 1000, key)

    if tech == "cv":
        lo, hi, legs = relative("el"), relative("eh"), _whole(f, "cl")
        up = f["pn"] == "p"
    else:
        end = relative("ef")
        lo, hi, legs = min(a, end), max(a, end), 1
        up = a < end
    return native_adc.sweep(
        tech.upper(),
        a,
        lo,
        hi,
        legs,
        up,
        float(number(f["v"])),
        distance(number(f["si"]), "si"),
        code,
        automatic=f["auto"] == "on",
        auxiliary=f.get("aux") == "on",
        origin_v=origin,
        centered_end_v=None if centered is None else centered[1],
        ratio=ratio,
        end=relative("endE") if tech == "cv" and str(f["endE"]).strip() else None,
    )


def current(row):
    """Physical oxidation-positive input. Translate signs once at the encoder."""
    f = row["fields"]
    tech = row["tech"]
    if tech == "cp":
        if f["aux"] not in ("off", "on", "current"):
            raise ValueError("请核对 CP 同步辅助输入设置")
        if number(f["current"]) >= 0 or number(f["anodic"]) <= 0:
            raise ValueError("current 须为负的阴极电流，anodic 须为正的阳极电流")
        wire = dict(f, current=str(-number(f["current"])), anodic=str(-number(f["anodic"])))
        return resolve_phases(dict(row, fields=wire))[0]
    if tech == "psa":
        return resolve_phases(row)[0]
    p = resolve_drive(row)
    if tech == "cpcr":
        return current_ramp.ramp(
            p.start_ma, p.end_ma, p.rate, p.sample_us, low=p.low, high=p.high, anodic=False
        )
    return p


def primary(method, packets):
    """Summarize exact bodies, without exposing a raw-packet control surface."""
    slots = []
    digest = sha256()
    for pkt in packets:
        slot = int.from_bytes(pkt[:2], "little")
        if (
            slot not in SITES[method]
            or len(pkt) != 4 + 2 * WORDS[slot]
            or int.from_bytes(pkt[2:4], "little") != WORDS[slot]
        ):
            raise ValueError("主请求槽位或长度与方法不一致")
        slots.append(slot)
        digest.update(pkt)
    if not slots:
        raise ValueError("未生成主请求")
    return dict(
        encoding="primary",
        primarySlots=sorted(set(slots)),
        packetCount=len(slots),
        bodySha256=digest.hexdigest(),
    )


def buffered_summary(p, fields, *, calibrated=False):
    """Read-only text for both editor routes. No user-supplied packet is accepted."""
    t = p.timing
    summary = (
        f"模式 1 · {p.buffered_rate:.8g} V/s，每 {t.interval * 1e6:.7g} µs 采一点，"
        f"预计扫描 {t.count * t.interval:.7g} s（不含静置），结束后回读 {t.count:,} 点、"
        f"{2 * t.count:,} 字节。"
    )
    if t.count > 65536:
        summary += "超过原厂帮助所列高速 CV 的 64K 点容量，未截短计划。"
    if fields.get("openCircuit") == "on":
        return summary + "开路居中需实测开路电位后才能确定主请求。"
    if not calibrated and step_levels.sweep_levels(p, 1.0).get("scanBias"):
        summary += "以下按标称参考系数计算，实际偏置需本机标定。"
    # Group each pair in wire order. Spaces allow wrapping in the existing
    # design details panel. Include the slot and word count before the body.
    return summary + "主请求（含槽位和长度，十六进制） " + p.request.hex(" ", 2).upper()


def describe(row, *, coeff=None):
    return compile_requests(compile_operating_plan(row), coeff=coeff)


def compile_requests(audit, *, coeff=None):
    """Return independent physical coordinates and request status, never a permit.

    Coefficients, if supplied by an in-process verifier, must be from the
    correct scale. No preview uses nominal calibration to fake exact bytes.
    """
    row = audit["inputPlan"]
    raw = audit["operationalPlan"]
    tech = raw["tech"]
    method = CODES.get(tech, tech.upper())
    f = raw["fields"]
    out = dict(
        method=method,
        editable=True,
        fieldCount=len(METHODS[tech][1]),
        encoding="unmapped",
        dispatchable=False,
        nominalPoints=audit["nominalPoints"],
        notes=[],
    )
    try:
        if (
            set(row)
            - {
                "version",
                "name",
                "tech",
                "basis",
                "ref",
                "area",
                "currentBasis",
                "fields",
                "waitBefore",
                "macro",
                "legacyFields",
            }
            or row.get("version", 2) != 2
        ):
            raise ValueError("方案包含未映射的附加设置或版本")
        required = acquisition_fields(tech, row["fields"])
        if tech == "be":
            required -= {"beGuard", "auto"} - row["fields"].keys()
        if set(row["fields"]) != required or set(f) != required:
            raise ValueError("参数不完整，不能推定缺失设置")
        if row.get("macro") is not None or row.get("legacyFields") is not None or row.get("waitBefore"):
            raise ValueError("宏、旧版附加字段或人工等待需要另行核对")
        if "qt" in f and number(f["qt"]) != 0:
            out["notes"].append("qt 静置另行计时，不包含在主请求中")
        if (
            tech in ("cv", "lsv", "it", "ssf")
            or tech in sample_steps.METHODS
            or tech in sample_pulse.METHODS - {"hmv"}
            or tech in sample_linear.METHODS
        ):
            p = adc(
                raw,
                ratio=coeff["ratio"]
                if (
                    tech in ("it", "cv", "lsv")
                    or tech in sample_steps.METHODS
                    or tech in sample_pulse.TIMED
                    or tech in sample_pulse.WAVES
                )
                and coeff
                and "ratio" in coeff
                else 1.0,
            )
            if tech == "swv" and p.timing.mode in (0, 1):
                out.update(readout="buffered")
                out["notes"].append("高速方波需要缓冲回读，不能实时执行两个半周期的电流保护")
            if tech == "it":
                out.update(native_adc.timed_storage(p.timing, f["duration"]))
                if p.timing.mode in (0, 1):
                    out.update(readout="buffered", bufferPoints=native_adc.IT_BUFFER_POINTS)
                    out["notes"].append("仪器缓冲后回读，不能用回读数据实时执行过流保护或电量截止")
            if (
                tech == "it"
                and p.request[6:10] != bytes.fromhex("00800000")
                and not (coeff and "ratio" in coeff)
            ):
                out.update(encoding="calibration-required", points=p.timing.count, mode=p.timing.mode)
                out["notes"].append("宽量程电位需开机读取参考系数后编码")
                return out
            if tech in ("cv", "lsv"):
                if p.timing.mode == 1:
                    out.update(
                        readout="buffered",
                        # The CV 6C help specifies 64K. LSV does not give a
                        # capacity. The editor adds the unit after this label.
                        bufferPoints=65536 if tech == "cv" else f"未核实，计划 {p.timing.count:,}",
                        payloadBytes=2 * p.timing.count,
                        endByCount=True,
                        scanRateVPerS=p.buffered_rate,
                        liveCurrentProtection=False,
                    )
                    out["notes"].append("扫描结束后按点数回读，无法在扫描中逐点核对电流。当前仅预览")
                    out["notes"].append(
                        buffered_summary(p, f, calibrated=bool(coeff and "ratio" in coeff))
                    )
                elif p.timing.mode == 3:
                    out.update(readout="stream")
                    out["notes"].append("仪器按电位间隔连续回传，每个间隔独立记录一条读数")
                if tech == "lsv" and f.get("openCircuit") == "on":
                    out.update(
                        encoding="calibration",
                        required="本次开路电位及实际标定",
                        points=p.timing.count,
                        mode=p.timing.mode,
                    )
                    out["notes"].append(
                        "起止电位只确定跨度和方向。测得开路电位并核对保护范围后生成扫描请求。"
                    )
                    return out
                out.update(step_levels.sweep_levels(p, coeff.get("ratio", 1.0) if coeff else 1.0))
                if out.get("legacyLengths"):
                    out["notes"].append("原厂单精度会缩短扫描距离。按输入的完整步长和采样窗生成请求")
                if out.get("scanBias") and not (coeff and "ratio" in coeff):
                    out.update(encoding="calibration-required", points=p.timing.count, mode=p.timing.mode)
                    out["notes"].append("扫描偏置将在读取实际设备的标定系数后编码")
                    return out
            if tech in sample_steps.METHODS:
                out.update(sample_steps.describe(p, raw, ratio=coeff.get("ratio", 1.0) if coeff else 1.0))
                if out.get("stepBias") and not (coeff and "ratio" in coeff):
                    out.update(encoding="calibration-required", points=p.timing.count, mode=p.timing.mode)
                    out["notes"].append("阶跃偏置将在读取实际设备的标定系数后编码")
                    return out
            if p.timing.count != audit["nominalPoints"]:
                raise ValueError("原厂时钟与计划点数不一致")
            packets = [p.request]
            if tech in sample_pulse.WAVES:
                if tech == "ftacv":
                    from voltlab.acquisition.checks.ft_scan import waveform
                else:
                    from voltlab.acquisition.checks.sine import waveform

                out.update(
                    sample_pulse.describe(p, raw), points=p.timing.count, intervalS=p.timing.interval
                )
                if tech in sample_pulse.SINE and p.parameters.automatic:
                    out.update(automatic=True, initialRangeCode=3, quietRangeCode=p.quiet_code)
                    out["notes"].append("交流自动档在同一电位重新采样，换档试读保留原码但不计入曲线")
                if not coeff or "ratio" not in coeff:
                    out.update(encoding="calibration", required="本机 DAC 参考系数及交流分档校准")
                    return out
                if "waveFactor" in coeff:
                    out["waveformSha256"] = waveform(p, coeff["waveFactor"]).digest
                else:
                    out["notes"].append("已计算直流主请求，正弦表需读取对应交流档校准")
            if tech == "ssf":
                out.update(sample_ssf.describe(p, raw))
                if p.deferred:
                    out["notes"].append("高速段需事后回读，无法逐点执行电流保护，仅供预览")
            if tech in sample_linear.METHODS:
                out.update(sample_linear.describe(p))
                if p.turnaround:
                    if p.parameters.automatic:
                        out["notes"].append("返程请求需要首段实际末档码，预览只列首段主请求")
                    else:
                        packets.append(p.turnaround[-1][0])
                    out["notes"].append("首段退出后重新设定转折电位，停留期间单独监测电流")
            out.update(
                primary(method, packets),
                points=p.timing.count,
                mode=p.timing.mode,
                intervalS=p.timing.interval,
                reads=None if tech == "ssf" else p.reads,
                setupSha256=sha256(b"".join(pkt for pkt, _ in p.setup)).hexdigest(),
            )
            if tech in sample_pulse.TIMED and number(f["ei"]) != 0 and not (coeff and "ratio" in coeff):
                out["notes"].append("启动检查使用实机参考系数，设置摘要为标称值")
            if tech in ("it", "cv", "lsv", "ca", "ssf") and f.get("aux") == "on":
                out.update(auxiliaryVoltage=True)
                out["notes"].append("同步记录外部电压 / V，不做参比换算。电量只累计主通道电流")
            if tech != "ssf" and p.timing.mode in (14, 54):
                out["notes"].append(
                    f"自动量程，启动档位码 {int.from_bytes(p.request[18:20], 'little')}，实收逐字读取量程码"
                )
            if tech == "it" and p.timing.mode >= 2 and str(f.get("charge") or "").strip():
                out["notes"].append("charge 由主机逐点积分判定，点数仅为上限")
        elif tech in ("cp", "istep", "cpcr", "psa"):
            p = current(raw)
            out.update(mode=p.timing.mode, intervalS=p.timing.interval)
            if tech != "psa":
                from .current_design import interval_factor, interval_label

                factor = interval_factor(f["dt"], p.timing.interval)
                if factor > 1:
                    policy = f.get("clockPolicy", "exact")
                    out.update(
                        requestedIntervalS=float(f["dt"]), intervalFactor=factor, clockPolicy=policy
                    )
                    effective = interval_label(round(float(f["dt"]) * factor * 1e6))
                    out["notes"].append(
                        f"按所选原厂策略，间隔倍增至 {effective}"
                        if policy == "native"
                        else f"当前选择保留输入间隔，样品采集不会启动。原厂计数需要 {effective}"
                    )
            if tech == "cp":
                out.update(holdSamples=p.current_count, segments=p.segments)
                if p.control_current:
                    out.update(controlCurrent=True)
                    out["notes"].append(
                        "控制电流与电极电位同步采样，按原厂标度 A 独立记录，与设定电流分开"
                    )
                elif p.auxiliary:
                    out.update(auxiliaryVoltage=True)
                    out["notes"].append("电极电位与辅助电压同步采样，辅助电压独立标定，不做参比换算")
                out["notes"].append("原厂段数字和 22.02 定时分段修正分开核对")
                if not p.timed:
                    out.update(switch="potential", nominalPoints=None)
                    out["notes"].append("电位优先，恒流段实收点数随到达限值的时刻变化。保持段单独计数")
            if tech == "psa":
                out.update(
                    depositionSeconds=float(f["deposit"]),
                    strippingIntervalSeconds=p.sample_us / 1e6,
                    hostGuardSeconds=float(f["psaGuard"]) if str(f.get("psaGuard", "")).strip() else None,
                    strippingCurrentMA=p.ma,
                    previewOnlySeconds=float(f["duration"]),
                    depositionV=float(f["ei"]),
                    endpointV=float(f["ef"]),
                    inputSpanV=p.span,
                    ending="device-tagged-end",
                    nominalPoints=None,
                )
                out["notes"].append("duration 仅预览，溶出以仪器结束包为准")
            if callable(p.request) and (
                coeff is None or tech == "psa" and not {"channel", "span", "zero", "gain"} <= coeff.keys()
            ):
                out.update(encoding="calibration", required="本机电位量程标定")
                if tech == "cp" and p.auxiliary:
                    out["required"] += "及第二通道标定" if p.control_current else "及辅助电压标定"
                if tech == "cp" and p.current_count:
                    out["required"] += "及保持电位标定"
            else:
                out.update(primary(method, [p.request(coeff) if callable(p.request) else p.request]))
        elif tech in ("eis", "impe", "impt"):
            if f["auto"] not in ("on", "off"):
                raise ValueError("请明确阻抗量程设置")
            from voltlab.acquisition.checks import impedance_bias

            cfg = impedance(tech, f, external=True, sample=True)
            if number(f["qt"]):
                out.update(
                    quietSeconds=float(number(f["qt"])),
                    quietSensitivityAV=0.001,
                    quietMonitor=quiet.CURRENT.hex(),
                )
            dc = [float(f["ei"])]
            if tech == "impe":
                dc = legacy_biases(dc[0], float(f["ef"]), cfg["step_mv"] / 1000).tolist()
                out.update(points=len(dc), finalPotentialV=dc[-1], stepMV=cfg["step_mv"])
            out.update(initialPotentialV=dc[0], amplitudeMV=float(f["amp"]), currentBias=False)
            if coeff is not None and "ratio" in coeff:
                out["dcWords"] = [dac.bias(x, coeff["ratio"])[0] for x in dc]
            if tech == "eis":
                sweep = sample_impedance.sweep(f, cfg)
                code, tones = sweep.range_code, sweep.tones
                out.update(impedance_bias.options(f, tones, sweep=True))
                out.update(
                    sample_impedance.synchronization(sweep),
                    **sample_impedance.averaging(sweep),
                    **sweep.drive_guard(),
                    excitationBands=sweep.excitation_bands(),
                )
                if not cfg.get("automatic"):
                    if sweep.banded:
                        out.update(fixedRangeCodes=list(code))
                    else:
                        out.update(fixedRangeCode=code, fixedSensitivityAV=float(f["sens"]))
                    out["rangeRequests"] = [
                        [packet.hex() for packet, _ in spectral.imp_range.manual(t, sweep.code_for(t))]
                        for t in tones
                    ]
                if 100 < cfg["low"] < 1000:
                    out["hostFrequencyCutoffHz"] = cfg["low"]
                    out["notes"].append(
                        "交织采样在合成器频率低于下限前收尾。原厂 21.02 会继续扫到该频段末端。"
                    )
                packets = [t.request() if t.integrated else t.request(sweep.amplitude_mv) for t in tones]
                if cfg.get("automatic"):
                    phase = tones[0].integrated
                    out.update(
                        automatic=True, pilotBytes=tones[0].size if phase else 8, scoutBytes=tones[0].size
                    )
                    out["notes"].append(
                        "相位试读的最后一窗用于选档，不再单独预读。"
                        if phase
                        else "主请求仅统计正式测量窗。先试读选档和预读一窗，随后按上一窗模值确定量程。"
                    )
                    if sweep.adaptive:
                        out.update(
                            synchronizedRequests=[
                                sweep.clock(i, 8).request().hex() if t.integrated else None
                                for i, t in enumerate(tones)
                            ]
                        )
                        out["notes"].append(
                            "列出未同步与工频同步候选。前一档决定实际积分时钟，点数为上限。"
                        )
                out.update(
                    primary(method, packets),
                    points=len(tones),
                    frequencyHz=[t.frequency for t in tones],
                    synthesizedHz=[t.synthesized for t in tones],
                    windowBytes=[t.size for t in tones],
                )
            elif phase := cfg.get("phase"):
                code = cfg.get("range_code", 4)
                rx = phase.clock(code)
                out.update(impedance_bias.options(f, (rx,), sweep=False))
                ac = spectral.lockin.excitation(cfg.get("amplitude_mv", 5))
                out.update(
                    primary(method, [rx.request()]),
                    **phase.options(code),
                    automatic=cfg.get("automatic", False),
                    initialRangeCode=code,
                    frequencyHz=[cfg["frequency"]],
                    synthesizedFrequencyHz=rx.synthesized,
                    voltageGain=ac.gain,
                    voltageRequest=ac.mux.hex(),
                    phaseBand=ac.band,
                    tableId=ac.identifier,
                    windowBytes=rx.size,
                )
                out["notes"].append("相位积分首窗，后续采样时钟取决于实收窗口的极值")
            else:
                rx = spectral.fixed_fft.receiver(method, cfg["frequency"])
                out.update(rx.details())
                out.update(impedance_bias.options(f, (rx,), sweep=False))
                ac = spectral.excitation(cfg.get("amplitude_mv", 5), timed=tech == "impt", fixed=rx)
                out.update(
                    excitationWord=ac.word,
                    excitationScale=ac.coarse,
                    voltageGain=ac.gain,
                    voltageRequest=ac.mux.hex(),
                )
                code = cfg.get("range_code", 4)
                out.update(
                    automatic=cfg.get("automatic", False),
                    initialRangeCode=code,
                    initialSensitivityAV=float(f["sens"]),
                    rangeRequests=[packet.hex() for packet, _ in rx.selector(code, setup=True)],
                    pilotFilters=[p.hex() for p, _ in rx.filters(code, record=False)],
                    recordingFilters=[p.hex() for p, _ in rx.filters(code, record=True)],
                    adcSpanV=rx.span,
                    samplesPerChannel=rx.n,
                    windowBytes=rx.size,
                    analysisHz=rx.frequency,
                )
                if out["pilotFilters"] == out["recordingFilters"]:
                    out["filterRequest"] = out["pilotFilters"][0]
                if out["automatic"]:
                    out["notes"].append("原厂自动档逐窗试读。弱信号不一定升档，先核对实际电流限值。")
                out["frequencyHz"] = [cfg["frequency"]]
                packets = [
                    spectral._window_command(
                        cfg["frequency"], rec, cfg.get("amplitude_mv", 5), timed=tech == "impt"
                    )
                    for rec in (False, True)
                ]
                out.update(primary(method, packets))
                out["notes"].append("列出单窗试读和完整读取，存点取决于窗口和时序")
            if "dcWords" not in out:
                out["notes"].append("直流电位字及收数换算仍需本次连接的标定")
        elif tech == "ocp":
            from .sample_ocp import compile_fields

            ocp, changes = compile_fields(f, audit["nominalPoints"])
            out.update(
                primary(method, [ocp.request]), points=ocp.timing.count, mode=ocp.timing.mode, **changes
            )
            if changes:
                out.update(intervalS=changes["requestedInterval"] * ocp.interval_factor)
            if ocp.wrapped_count is not None:
                out["notes"].append("原厂 32 位点数回绕，已按完整输入时长和选定的倍增策略计算")
            out["notes"].append("el / eh 仅为开路电位提醒")
        elif tech == "ecn":
            from .sample_ecn import compile_fields

            ec = compile_fields(f)
            out.update(
                primary(method, [ec.request]),
                points=ec.count,
                intervalS=ec.step,
                mode=5,
                rangeCode=ec.code,
                noiseSignal=ec.channel,
                quietSeconds=ec.quiet,
                divider=ec.divider,
            )
            out["notes"].append("ECN 需要零电阻电流计专用接线，电位噪声还需实测基线和参比")
        elif tech == "be":
            calibrated = coeff is not None and "ratio" in coeff
            stages = sample_be.compile_stages(f, coeff["ratio"] if calibrated else 1.0)
            main, pre = stages.main, stages.pre
            if pre:
                out.update(prePoints=pre.count, preIntervalS=0.1)
                out["notes"].append("预电解按 100 ms 采样，正式电解单独累计，背景校正仅另列")
            if main.automatic:
                out.update(automatic=True, initialRangeCode=3, rangePrefixBytes=1)
            elif "sens" in f:
                out.update(fixedRangeCode=main.range_code, fixedSensitivityAV=10.0**-main.range_code)
                if main.range_code > 9:
                    out["notes"].append(sample_be.HIGH_GAIN_NOTE)
            if str(f.get("beRunTime", "")).strip():
                out.update(timeLimitS=float(f["beRunTime"]))
                out["notes"].append("按正式段逐次累积的采样时间判断运行时间，由主机在完整记录窗后停止。")
            group = sample_be.requested_clock(f).group
            out.update(
                points=None,
                intervalS=group / 100 if main.timing.mode == 3 else float(f["dt"]),
                conversionsPerPoint=group,
            )
            if not calibrated:
                out.update(encoding="calibration", required="DAC 参考系数")
            else:
                out.update(primary(method, [pre.request, main.request] if pre else [main.request]))
            out["notes"].append(
                "电流比和目标电量在每个完整记录窗核对。预览时长不控制截止，保护点数用尽仍未达限时保留不完整记录"
            )
        elif tech == "hmv":
            wave = resolve_modulation(raw)
            if not wave or wave.count != audit["nominalPoints"]:
                raise ValueError("调制波形与请求时序不匹配")
            out.update(points=wave.count)
            out.update(
                rotationMinRPM=min(wave.speeds),
                rotationMaxRPM=max(wave.speeds),
                periodCount=wave.cycles,
                intervalS=wave.cycles / float(f["modfreq"]),
                rotationTableWords=len(wave.speeds),
            )
            out["notes"].append("涉及背面转速控制口，零转速也要确认 RDE 接线")
            if coeff is None or "ratio" not in coeff:
                out.update(encoding="calibration", required="HMV 转速表及电位请求需要本机 DAC 参考系数")
            else:
                # Rebuild both the 200-word table and the fine potential
                # increment. A slot-51 hash alone cannot identify an RPM edit.
                coded = adc(raw, ratio=coeff["ratio"]).wave
                if coded.count != wave.count or coded.speeds != wave.speeds:
                    raise ValueError("HMV 标定后转速或采样点数与设计不一致")
                out.update(
                    primary(method, [coded.request]), waveformSha256=sha256(coded.table).hexdigest()
                )
        else:
            if (
                "sens" in f
                and number(f["sens"]) != Decimal("1e-4")
                or any(f.get(k, "off") != "off" for k in ("auto", "aux"))
            ):
                raise ValueError("此路径仅核对 1e-4 A/V 定量程、无辅助通道")
            cfg = configuration(tech, f)
            plan = dummy.resolve(cfg, None, None)
            if plan.count != audit["nominalPoints"]:
                raise ValueError("主请求与计划点数不一致")
            out.update(points=plan.count, intervalS=plan.interval)
            out.update(primary(method, [plan.request]))
    except (ValueError, ArithmeticError) as exc:
        out["reason"] = str(exc)
    return out
