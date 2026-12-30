"""Recompute external impedance records before reopening their stored curves."""

import json
import re
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256

import numpy as np

from voltlab.acquisition import dummy, external_impedance
from voltlab.acquisition.checks import frequency as frequency_check
from voltlab.acquisition.checks import imp_range, impt_clock, spectral
from voltlab.experiments.bench_impedance import impedance
from voltlab.experiments.operating_plan import compile_operating_plan


def _pair(md, name):
    return dict(zero=md[name + "零点 / V"], gain=md[name + "增益"])


def _same(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def timed_audit(md, plan, spec, frames, state, prefix):
    """Rebuild every storage/termination decision from preserved raw-window timing.

    A marked prefix may lack later selected waveform blobs; never invent them.
    Discarded complete windows retain original bytes independently of plot rows.
    """
    events = md["定时窗核查"]
    if (
        md.get("定时策略") != "native-timed-window" or md.get("保护窗数") != plan.count
        or md.get("设定存点间隔 / s") != plan.spacing_ms / 1000
        or md.get("设定逻辑时长 / s") != plan.duration_ms / 1000
        or type(events) is not list or not 1 <= len(events) <= plan.count
    ):
        raise ValueError("IMPT 原厂定时计划或完整窗记录异常")
    clock = impt_clock.Clock(plan.spacing_ms, plan.duration_ms)
    previous, selected = -1, []
    for i, event in enumerate(events, 1):
        if type(event) is not dict:
            raise ValueError("IMPT 定时窗记录格式异常")
        arrival, decision = event["received_s"], event["decision_ms"]
        if not impt_clock.arrival_valid(arrival, decision, previous, limit=clock.elapsed_ms):
            raise ValueError("IMPT 窗口时间戳异常")
        previous = arrival
        outcome = clock.feed(decision)
        if not _same({k: event[k] for k in asdict(outcome)}, asdict(outcome)):
            raise ValueError("IMPT 原始逻辑时间或存点判定复算不符")
        keys = set(asdict(outcome)) | {"received_s", "decision_ms", "sha256"}
        if not outcome.stored:
            keys.add("raw_hex")
        if event.keys() != keys or not isinstance(event["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", event["sha256"]):
            raise ValueError("IMPT 完整窗原始证据列异常")
        if outcome.stored:
            raw = frames[len(selected)] if len(selected) < len(frames) else None
            if raw is None and not prefix:
                raise ValueError("IMPT 已存完整窗缺少原始字节")
            selected.append((arrival, outcome.native_seconds))
        else:
            if type(event["raw_hex"]) is not str or len(event["raw_hex"]) != 2 * spec.size:
                raise ValueError("IMPT 未存完整窗原码长度不符")
            raw = bytes.fromhex(event["raw_hex"])
        if raw is not None:
            if sha256(raw).hexdigest() != event["sha256"]:
                raise ValueError("IMPT 完整窗原码摘要不符")
            spec.sample(raw, i)
    if len(selected) < len(frames) or not prefix and len(selected) != len(frames):
        raise ValueError("IMPT 实收存点数与原始定时窗不符")
    if state == "complete" and not prefix:
        if (
            not clock.ended or md.get("定时结束") != "native-stored-time"
            or md.get("端口关闭") is not True or md.get("退出序列") != "已发送"
            or md.get("定时未完成窗") or md.get("定时异常原码") or md.get("恢复提示")
            or len(frames) < 2
        ):
            raise ValueError("IMPT 定时截止或安全退出未确认")
    return np.asarray(selected[:len(frames)], dtype=float).T


def verify(items, settings, state, *, prefix=False):
    """Validate the exact raw window sequence, then compare the plotted values.

    No USB calls; bookmarks may retain a prefix of the same approved plan.
    Exit confirmation is separate from numerical completeness.
    """
    md = items[0][0].metadata or {}
    saved = md.get("核对的实验方案")
    try:
        if (
            not isinstance(saved, dict)
            or saved != settings.get("plannedDeviceCheck")
            or saved.get("scope") != "external-we1-only"
        ):
            raise ValueError("外接阻抗计划记录与审核不符")
        plan = external_impedance.resolve(md["检查设置"])
        if (
            saved["program"]["externalImpedance"] != md["检查设置"]
            or md.get("外接切换证据") != {"slot": 2, "wait_ms": 17}
            or md.get("内置电阻") is not False
            or md.get("外接阻抗") is not True
        ):
            raise ValueError("外接阻抗切换记录或采集配置不符")
        amplitude = getattr(plan, "amplitude_mv", 5)
        if any(n.metadata.get("交流幅值 / mV") != amplitude for n, _ in items):
            raise ValueError("外接阻抗各通道的激励幅值与方案不符")
        try:
            requested = Decimal(str(saved["row"]["fields"]["amp"]))
        except InvalidOperation as exc:
            raise ValueError("外接阻抗审核幅值无效") from exc
        if not requested.is_finite() or requested != Decimal(str(amplitude)):
            raise ValueError("外接阻抗激励幅值与原始输入不符")
        # Older records did not retain the coordinate audit. A custom DC
        # program must always reconstruct its submitted and physical scales.
        if "coordinateAudit" in saved or {"dc_mv", "start_mv"} & md["检查设置"].keys():
            audit = compile_operating_plan(saved["row"])
            row = audit["operationalPlan"]
            if (not _same(saved["coordinateAudit"], audit) or saved["raw"] != row["fields"]
                    or not _same(impedance(row["tech"], row["fields"], external=True), md["检查设置"])):
                raise ValueError("外接阻抗原始参比电位与输入方案不符")
        words = plan.verification(md["设备参考系数"])
        for name, _ in items:
            channel = name.metadata
            if (not _same(channel["直流电位字"], words["dc"])
                    or channel["设备参考系数"] != words["ratio"]
                    or channel.get("起始直流电位 / mV", plan.mv) != plan.mv
                    or channel["检查设置"] != md["检查设置"]):
                raise ValueError("外接阻抗直流电位字或通道设置与标定复算不符")
        if plan.method == "IMP":
            if (not _same(md["合成器字与采样时钟"], words["clocks"])
                    or "synthesizedHz" in saved and saved["synthesizedHz"] != [t.synthesized for t in plan.tones]):
                raise ValueError("外接阻抗合成频率或时钟不符")
            spec = plan.channel(*[_pair(md, label + " 档") for label in
                                    ("第一通道 10 V", "第二通道 10 V", "第一通道 2.5 V", "第二通道 2.5 V")],
                                external=True)
            if saved.get("frequencyHz") != list(plan.positions()):
                raise ValueError("外接阻抗原厂频率格记录不符")
            if plan.low < 100:
                frequency_check.validate_wave(md.get("交流波形核对"))
        else:
            clock = spectral.fft_clock.details(plan.frequency)
            # Before fixed-frequency tuning, only 2 kHz was available on WE1.
            legacy = plan.frequency == 2000 and all(
                "合成频率 / Hz" not in n.metadata and "采样时钟周期数" not in n.metadata for n, _ in items
            )
            try:
                requested_hz = Decimal(str(saved["row"]["fields"]["freq"]))
            except InvalidOperation as exc:
                raise ValueError("外接阻抗审核频率无效") from exc
            if (not requested_hz.is_finite() or requested_hz != plan.frequency
                    or any(n.metadata.get("频率 / Hz") != plan.frequency for n, _ in items)
                    or not legacy and any(
                        n.metadata.get("合成频率 / Hz") != clock["synthesizedFrequencyHz"]
                        or n.metadata.get("采样时钟周期数") != clock["sampleClockTicks"] for n, _ in items
                    ) or any(k in saved and saved[k] != v for k, v in clock.items())):
                raise ValueError("外接定频阻抗设定频率、合成频率或采样时钟不符")
            if any(n.metadata.get("电压放大倍数") != plan.ac.gain for n, _ in items):
                raise ValueError("定频阻抗电压通道增益不符")
            mode = "逐窗自动试读" if plan.automatic else "固定"
            legacy_range = plan.range_code == 4 and not plan.automatic and all(
                "定频初始档" not in n.metadata and "定频量程" not in n.metadata for n, _ in items
            )
            if (not _same(impedance(saved["row"]["tech"], saved["raw"], external=True), md["检查设置"])
                    or any(n.metadata.get("灵敏度 / (A/V)") != plan.sensitivity for n, _ in items)
                    or not legacy_range and any(n.metadata.get("定频初始档") != plan.range_code
                        or n.metadata.get("定频量程") != mode for n, _ in items)):
                raise ValueError("定频阻抗量程或灵敏度不符")
            spec = plan.channel(_pair(md, "ADC "), _pair(md, "第二通道"), external=True)
        if state == "complete" and not prefix:
            startup = md["启动检查"]
            raw = startup["raw"]
            if type(raw) is not int or not 0 <= raw < 2**32:
                raise ValueError("外接阻抗启动检查原码无效")
            measured = dummy.preflight(
                raw.to_bytes(4, "little"),
                dict(channel=1, span=10.0, zero=spec.adc_zero, gain=spec.adc_gain),
                plan.mv,
            )
            if (
                not _same(measured, startup)
                or not measured["passed"]
                or abs(measured["potential_V"]) > 0.05
            ):
                raise ValueError("外接阻抗启动检查复算不符")
            for name, _ in items:
                channel = name.metadata
                if (
                    channel.get("端口关闭") is not True
                    or channel.get("退出序列") != "已发送"
                    or not _same(channel.get("启动检查"), startup)
                    or channel.get("恢复提示")
                    or "阻抗通信中断" in channel
                    or "拒绝的阻抗原码" in channel
                ):
                    raise ValueError("外接阻抗采集或退出未确认")
        frames = items[0][0].frames
        count = len(frames)
        timed = isinstance(plan, spectral.Timed)
        if not 1 <= count <= plan.count or (state == "complete" and not prefix and not timed and count != plan.count):
            raise ValueError("外接阻抗采样窗数量不符")
        for name, data in items:
            if (name.technique != plan.method or name.frames != frames or len(data[1]) != count
                    or name.metadata.get("核对的实验方案") != saved):
                raise ValueError("外接阻抗同步通道不符")
        if plan.method == "IMP" and plan.automatic:
            points = list(imp_range.restore(spec, md["自动量程预读"], frames, spectral.LIMIT))
            if not np.array_equal(items[0][0].source["电流灵敏度 / (A V⁻¹)"], [p.auxiliary[3] for p in points]):
                raise ValueError("自动档实收灵敏度和逐窗选档不符")
        else:
            points = [spec.sample(raw, i+1)[0] for i, raw in enumerate(frames)]
        if plan.method == "IMP":
            if len(items) != 1:
                raise ValueError("扫频应仅有一个复阻抗通道")
            kind, re, negim, frequency = items[0][1]
            expected = np.array([(p.values[0], -p.values[1], p.auxiliary[0]) for p in points]).T
            if kind != "Z" or not np.array_equal(np.asarray([re, negim, frequency]), expected):
                raise ValueError("外接阻抗曲线与原码复算不符")
        else:
            if tuple(x.metadata.get("通道") for x, _ in items) != spectral.LABELS:
                raise ValueError("外接定频阻抗同步通道标签不符")
            if timed:
                x, logical = timed_audit(md, plan, spec, frames, state, prefix)
                for n, _ in items:
                    if not _same(n.metadata.get("定时窗核查"), md["定时窗核查"]):
                        raise ValueError("IMPT 三通道的所有定时窗原始证据不一致")
                    if (not np.array_equal(n.source.get("主机收到时间 / s"), x)
                            or not np.array_equal(n.source.get("原厂逻辑时间 / s"), logical)):
                        raise ValueError("IMPT 原始与逻辑两种独立时间列不符")
            expected = np.array([(p.auxiliary[14], *p.values) for p in points]).T
            if not timed:
                x = np.asarray(list(plan.positions())[:count])
            for i, (_, (kind, xs, ys, _)) in enumerate(items):
                if kind != ("ZT" if timed else "ZE") or not np.array_equal(xs, x) or not np.array_equal(ys, expected[i]):
                    raise ValueError("外接定频阻抗曲线与原码复算不符")
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("外接阻抗审核和原码记录不完整") from exc
