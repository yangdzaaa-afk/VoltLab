"""Dry CHI660E physical encoding. No fixture selection, serial access or run authority."""

from decimal import Decimal
from hashlib import sha256

from voltlab.acquisition import dummy, ocpt_run
from voltlab.acquisition.checks import (
    current_ramp,
    dac,
    electrolysis,
    frequency,
    hydrodynamic,
    native_adc,
    noise,
    quiet,
    spectral,
)
from voltlab.acquisition.requests import SITES, WORDS
from voltlab.data.impedance_program import legacy_biases

from .bench_impedance import impedance, integer, number
from .bench_program import configuration
from .methods import CODES, METHODS
from .operating_plan import compile_operating_plan
from .station import resolve_drive, resolve_modulation, resolve_phases


def _whole(fields, key, scale=1):
    return integer(number(fields[key]) * scale, key)


def _code(fields):
    sens = number(fields["sens"])
    for code in range(1, 13):
        if sens == Decimal(10) ** -code:
            return code
    raise ValueError("sens 尚无对应的固定十进制量程编码")


def adc(row, *, ratio=1.0):
    base = _primary_adc(row, ratio=ratio)
    return quiet.prepare(base, float(number(row["fields"].get("qt", 0))))


def _primary_adc(row, *, ratio):
    """Use raw setpoints after coordinate conversion. Never round a DAC input."""
    f = row["fields"]
    tech = row["tech"]
    if (
        f.get("auto", "off") not in (("on", "off") if tech in ("cv", "lsv") else ("off",))
        or f.get("aux", "off") != "off"
    ):
        raise ValueError("auto / aux 需要独立的变档或辅助通道，不能套用单通道定量程")
    code = _code(f)
    if tech == "it":
        if f["scales"] != "1":
            raise ValueError("scales 多标度尚未映射")
        ms = _whole(f, "dt", 1000)
        return native_adc.timed_voltage(
            float(number(f["ei"])),
            ms,
            integer(number(f["duration"]) * 1000 / ms, "duration / dt"),
            code,
            ratio=ratio,
        )
    # RHE translation shifts every absolute level by the same fractional mV.
    # Preserve it in the DAC and axis, and encode distances in whole mV.
    start = number(f["ei"])
    a = int(round(start * 1000))

    def relative(key):
        return a + integer((number(f[key]) - start) * 1000, key)

    if tech == "cv":
        if str(f["endE"]).strip():
            raise ValueError("endE 自定义终点尚未映射")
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
        _whole(f, "v"),
        _whole(f, "si"),
        code,
        automatic=f["auto"] == "on",
        origin_v=float(start),
    )


def current(row):
    """Physical oxidation-positive input. Translate signs once at the encoder."""
    f = row["fields"]
    tech = row["tech"]
    if tech == "cp":
        if f["aux"] != "off":
            raise ValueError("aux 电位保持辅助通道尚未核对")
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
        required = set(METHODS[tech][1])
        if tech == "be":
            required -= {"beGuard", "auto"} - row["fields"].keys()
        if set(row["fields"]) != required or set(f) != required:
            raise ValueError("参数不完整，不能推定缺失设置")
        if row.get("macro") is not None or row.get("legacyFields") is not None or row.get("waitBefore"):
            raise ValueError("宏、旧版附加字段或人工等待需要另行核对")
        if "qt" in f and number(f["qt"]) != 0:
            out["notes"].append("qt 静置另行计时，不包含在主请求中")
        if tech in ("cv", "lsv", "it"):
            p = adc(raw, ratio=coeff["ratio"] if tech == "it" and coeff and "ratio" in coeff else 1.0)
            if (
                tech == "it"
                and p.request[6:10] != bytes.fromhex("00800000")
                and not (coeff and "ratio" in coeff)
            ):
                out.update(encoding="calibration-required", points=p.timing.count, mode=p.timing.mode)
                out["notes"].append("宽量程电位需开机读取参考系数后编码")
                return out
            if p.timing.count != audit["nominalPoints"]:
                raise ValueError("原厂时钟与计划点数不一致")
            out.update(
                primary(method, [p.request]),
                points=p.timing.count,
                mode=p.timing.mode,
                intervalS=p.timing.interval,
                reads=p.reads,
                setupSha256=sha256(b"".join(pkt for pkt, _ in p.setup)).hexdigest(),
            )
            if p.timing.mode == 14:
                out["notes"].append(
                    f"自动量程，启动档位码 {int.from_bytes(p.request[18:20], 'little')}，实收逐字读取量程码"
                )
            if tech == "it" and str(f.get("charge") or "").strip():
                out["notes"].append("charge 由主机逐点积分判定，点数仅为上限")
        elif tech in ("cp", "istep", "cpcr", "psa"):
            p = current(raw)
            out.update(mode=p.timing.mode, intervalS=p.timing.interval)
            if tech == "cp":
                out.update(holdSamples=p.current_count, segments=p.segments)
                out["notes"].append("原厂段数字和 22.02 定时分段修正分开核对")
                if not p.timed:
                    out.update(switch="potential", nominalPoints=None)
                    out["notes"].append("电位优先，恒流段实收点数随到达限值的时刻变化。保持段单独计数")
            if tech == "psa":
                out.update(
                    depositionSeconds=float(f["deposit"]),
                    strippingIntervalSeconds=p.sample_us / 1e6,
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
                if tech == "cp" and p.current_count:
                    out["required"] += "及保持电位标定"
            else:
                out.update(primary(method, [p.request(coeff) if callable(p.request) else p.request]))
        elif tech in ("eis", "impe", "impt"):
            if f["auto"] not in ("on", "off") or tech == "eis" and number(f["sens"]) != Decimal(".0001"):
                raise ValueError("阻抗量程设置未核对，当前固定灵敏度字段须为 1e-4 A/V")
            cfg = impedance(tech, f, external=True)
            dc = [float(f["ei"])]
            if tech == "impe":
                dc = legacy_biases(dc[0], float(f["ef"]), cfg["step_mv"] / 1000).tolist()
                out.update(points=len(dc), finalPotentialV=dc[-1], stepMV=cfg["step_mv"])
            out.update(initialPotentialV=dc[0], amplitudeMV=float(f["amp"]), currentBias=False)
            if coeff is not None and "ratio" in coeff:
                out["dcWords"] = [dac.bias(x, coeff["ratio"])[0] for x in dc]
            if tech == "eis":
                tones = frequency.tones(cfg["low"], cfg["high"], cfg["density"])
                if 100 < cfg["low"] < cfg["high"] <= 1000:
                    out["hostFrequencyCutoffHz"] = cfg["low"]
                    out["notes"].append(
                        "交织采样在合成器频率低于下限前收尾。原厂 21.02 会继续扫到该频段末端。"
                    )
                packets = [t.request(2) if cfg.get("amplitude_mv") == 2 else t.request() for t in tones]
                if cfg.get("automatic"):
                    out.update(automatic=True, pilotBytes=8, scoutBytes=tones[0].size)
                    out["notes"].append(
                        "主请求仅统计正式测量窗。先试读选档和预读一窗，随后按上一窗模值确定量程。"
                    )
                out.update(
                    primary(method, packets),
                    points=len(tones),
                    frequencyHz=[t.frequency for t in tones],
                    synthesizedHz=[t.synthesized for t in tones],
                    windowBytes=[t.size for t in tones],
                )
            else:
                out.update(spectral.fft_clock.details(cfg["frequency"]))
                ac = spectral.excitation(cfg.get("amplitude_mv", 5))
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
                    rangeRequests=[packet.hex() for packet, _ in spectral.imp_range.upper_band(code)],
                    filterRequest=spectral.range_filter(code).hex(),
                )
                if out["automatic"]:
                    out["notes"].append("原厂自动档逐窗试读。弱信号不一定升档，模拟池越限保护优先。")
                out["frequencyHz"] = [cfg["frequency"]]
                packets = [
                    spectral._window_command(cfg["frequency"], rec, cfg.get("amplitude_mv", 5))
                    for rec in (False, True)
                ]
                out.update(primary(method, packets))
                out["notes"].append("列出单窗试读和完整读取，存点取决于窗口和时序")
            if "dcWords" not in out:
                out["notes"].append("直流电位字及收数换算仍需本次连接的标定")
        elif tech == "ocp":
            ms = _whole(f, "dt", 1000)
            if ms / 1000 not in ocpt_run.FILTER:
                raise ValueError("尚未核对该开路采样间隔")
            t = native_adc.timed(
                0, ms, integer(number(f["duration"]) * 1000 / ms, "duration / dt"), 1
            ).timing
            out.update(primary(method, [ocpt_run._series(t)]), points=t.count, mode=t.mode)
            out["notes"].append("el / eh 仅为开路电位提醒")
        elif tech == "ecn":
            if number(f["sens"]) != Decimal("1e-4"):
                raise ValueError("ECN 定量程尚限 1e-4 A/V")
            channel = {"i": "I", "e": "U", "both": "IU"}[f["signal"]]
            dt = number(f["dt"])
            n = integer(number(f["duration"]) / dt, "duration / dt")
            request, interval, _ = noise.primary(channel, float(dt), n, _whole(f, "gain"))
            out.update(primary(method, [request]), points=n, intervalS=interval)
            out["notes"].append("采集仍需通道标定，电位通道另需基线读数")
        elif tech == "be":
            pre_ms = _whole(f, "preTime", 1000)
            if pre_ms:
                from voltlab.acquisition.checks.be_history import pre_count

                pre_mv = _whole(f, "pre", 1000)
                electrolysis.validate_clock(pre_mv, 100)
                out.update(prePoints=pre_count(pre_ms / 1000), preIntervalS=0.1)
                out["notes"].append("预电解按 100 ms 采样，正式电解单独累计，背景校正仅另列")
            ms, mv = _whole(f, "dt", 1000), _whole(f, "ei", 1000)
            electrolysis.validate_clock(mv, ms)
            automatic = f.get("auto", "off") == "on"
            if automatic:
                out.update(automatic=True, initialRangeCode=3, rangePrefixBytes=1)
            out.update(points=None, intervalS=ms / 1000)
            if coeff is None or "ratio" not in coeff:
                out.update(encoding="calibration", required="DAC 参考系数")
            else:
                packet = electrolysis.stream_request(mv, ms, ratio=coeff["ratio"], automatic=automatic)
                packets = [packet]
                if pre_ms:
                    main = electrolysis.continuous(mv, ms, 2, ratio=coeff["ratio"], automatic=automatic)
                    packets.insert(
                        0, electrolysis.preparation(main, pre_mv, pre_ms, coeff["ratio"]).request
                    )
                out.update(primary(method, packets))
            out["notes"].append(
                "电流比、目标电量由主机逐点核对。预览时长不控制截止，保护点数用尽仍未达限时保留不完整记录"
            )
        elif tech in ("hmv", "ftacv"):
            wave = resolve_modulation(raw)
            if not wave or wave.count != audit["nominalPoints"]:
                raise ValueError("调制波形与请求时序不匹配")
            out.update(points=wave.count)
            if tech == "hmv":
                out.update(
                    rotationMinRPM=min(wave.speeds),
                    rotationMaxRPM=max(wave.speeds),
                    periodCount=wave.cycles,
                    intervalS=wave.cycles / float(f["modfreq"]),
                    rotationTableWords=len(wave.speeds),
                )
                out["notes"].append("涉及背面转速控制口，零转速也要确认 RDE 接线")
                if coeff is None or "ratio" not in coeff:
                    out.update(
                        encoding="calibration", required="HMV 转速表及电位请求需要本机 DAC 参考系数"
                    )
                else:
                    # Rebuild both the 200-word table and the fine potential
                    # increment. A slot-51 hash alone cannot identify an RPM edit.
                    coded = hydrodynamic.hmv(
                        float(f["ei"]),
                        float(f["ef"]),
                        float(f["si"]) / 1000,
                        wave.rpm,
                        wave.modulation,
                        float(f["modfreq"]),
                        wave.cycles,
                        decade=wave.decade,
                        positive=wave.positive,
                        ratio=coeff["ratio"],
                    )
                    if coded.count != wave.count or coded.speeds != wave.speeds:
                        raise ValueError("HMV 标定后转速或采样点数与设计不一致")
                    out.update(
                        primary(method, [coded.request]), waveformSha256=sha256(coded.table).hexdigest()
                    )
            else:
                out.update(encoding="calibration", required="DAC 参考系数及波形表")
        else:
            if (
                "sens" in f
                and number(f["sens"]) != Decimal("1e-4")
                or any(f.get(k, "off") != "off" for k in ("auto", "aux"))
            ):
                raise ValueError("此路径仅核对 1e-4 A/V 定量程、无辅助通道")
            cfg = configuration(tech, f)
            if tech in ("dpv", "npv", "swv", "dnpv") and "start_mv" in cfg:
                plan = dummy.pulse_scan.resolve(cfg)
            elif tech in ("acv", "shacv") and "start_mv" in cfg:
                plan = dummy.alternating.compile_plan(cfg)
            elif tech in ("scv", "tafel") and "start_mv" in cfg:
                plan = dummy.linear_steps.compile_plan(cfg)
            elif tech == "ssf" and "start_mv" in cfg:
                plan = dummy.sweep_step.compile_plan(cfg)
            elif tech == "ipad" and "phase_mv" in cfg:
                plan = dummy.integrated.compile_plan(cfg)
            elif tech == "step" and "start_mv" in cfg:
                plan = dummy.multistep.compile_plan(cfg)
            elif tech in ("ca", "cc") and "start_mv" in cfg:
                plan = dummy.chrono.compile_plan(cfg)
            elif tech in ("dpa", "ddpa", "tpa") and "times_ms" in cfg:
                plan = dummy.amperometric.sequence(cfg)
            else:
                plan = dummy.resolve(cfg, None, None)
            if plan.count != audit["nominalPoints"]:
                raise ValueError("主请求与计划点数不一致")
            out.update(points=plan.count, intervalS=plan.interval)
            if tech in ("acv", "shacv"):
                ac = dummy.alternating
                out.update(
                    waveformId=ac.identifier(plan),
                    averagedCycles=plan.timing.low,
                    waveformSha256=sha256(
                        b"".join(pkt + table for pkt, table in ac.tables(plan))
                    ).hexdigest(),
                )
                if coeff is None or "ratio" not in coeff:
                    out.update(encoding="calibration", required="交流 DAC 参考系数")
                else:
                    out.update(primary(method, [ac.calibrated(plan, coeff["ratio"]).request]))
            elif isinstance(plan, dummy.linear_steps.Scan) and plan.turnaround:
                out.update(primary(method, [plan.request, plan.turnaround[-1][0]]))
                out["notes"].append("往返两次主请求，首段退出后重新设定转折电位，切换回显待实机核对")
            else:
                out.update(primary(method, [plan.request]))
    except (ValueError, ArithmeticError) as exc:
        out["reason"] = str(exc)
    return out
