"""Rebuild each external step/pulse point from the recorded ADC sums."""

from hashlib import sha256

import numpy as np

from voltlab.acquisition import dummy, ocpt_run, passive_program
from voltlab.data.fourier import Sampling
from voltlab.workflow.components import Components, MixedComponents

ARRIVAL = "主机收到时间 / s"


def word(x, width):
    if not 0 <= x < 256**width or int(x) != x:
        raise ValueError("外接 ADC 原码超出字宽")
    return int(x).to_bytes(width, "little")


def verify(items, settings, state, *, prefix=False):
    audit = settings["plannedDeviceCheck"]
    cfg = audit["program"]
    p = passive_program.resolve(cfg["externalProgram"], cfg["interval"], cfg["points"])
    meta = items[0][0].metadata
    if isinstance(p, (dummy.pulse_scan.Scan, dummy.amperometric.Sequence)) and any(
        name.metadata.get(key) != value for name, _ in items for key, value in p.metadata().items()
    ):
        raise ValueError("脉冲参数与原始计划不符")
    if p.method in dummy.STEPS:
        per = p.count // p.segments
        levels = dummy.step_levels(p)
        if (
            meta.get("每段点数") != per
            or meta.get("脉宽 / ms") != p.hold_ms
            or meta.get("阶跃序列 / mV") != list(levels)
            or meta.get("起始电位 / mV") != p.mv
        ):
            raise ValueError("阶跃时序与原始计划不符")
    if (
        p.method == "SSF"
        and p.variable
        and (
            meta.get("起始电位 / mV") != p.mv
            or meta.get("扫描阶跃序列") != p.settings()["pairs"]
            or meta.get("扫描增量 / mV") != p.increment
            or meta.get("阶跃采样间隔 / ms") != p.sample_ms
        )
    ):
        raise ValueError("SSF 段参数与原始计划不符")
    if (
        p.method == "IPAD"
        and p.variable
        and (
            meta.get("电位序列 / mV") != list(p.levels)
            or meta.get("各段时长 / ms") != list(p.durations)
            or meta.get("积分计数") != list(p.windows)
            or meta.get("积分窗 / ms") != p.window_ms
        )
    ):
        raise ValueError("IPAD 积分参数与原始计划不符")
    if p.method == "STEP":
        schedule = p.schedule()
        if (
            meta.get("各段点数") != list(p.samples)
            or meta.get("各段时长 / ms") != p.settings()["durations_ms"]
            or meta.get("阶跃序列 / mV") != list(p.levels)
            or meta.get("起始电位 / mV") != p.mv
            or meta.get("循环次数") != p.cycles
        ):
            raise ValueError("STEP 分段或循环与原始计划不符")
    if isinstance(p, dummy.linear_steps.Scan) and any(meta.get(k) != v for k, v in p.metadata().items()):
        raise ValueError("外接阶梯或 Tafel 参数与实际请求不符")
    if p.method == "FTACV":
        p = dummy.ft_resistor.recheck(p, meta.get("外接交流设置"), meta.get("外接标定字"))
        dummy.ft_resistor.check_wave(p, meta.get("交流波形核对"))
        if p.segments == 2:
            grid = Sampling(p.native.points, p.frequency, p.count, p.segments)
            if (
                Sampling.from_metadata(meta) != grid
                or meta.get("终点电位 / mV") != (p.width if p.up else -p.width)
                or meta.get("正弦幅度 / mV") != dummy.ft_resistor.AMPLITUDE_MV
            ):
                raise ValueError("外接 FTACV 往返参数与实际请求不符")
    elif p.method in dummy.alternating.WAVE_COUNTS:
        ratio = meta["设备参考系数"]
        p = dummy.alternating.calibrated(p, ratio)
        wave = meta["交流波形核对"]
        if "start_mv" in cfg["externalProgram"] and any(
            name.metadata.get(k) != v for name, _ in items for k, v in p.metadata().items()
        ):
            raise ValueError("交流扫描的阶段参数与原始计划不符")
        key = dummy.alternating.identifier(p)
        if (
            meta.get("外接交流设置") != dummy.alternating.verification(p, ratio)
            or wave.get("selected") != key
            or wave.get("verified", wave.get("previous")) != key
            or len(wave["replies"]) != (0 if wave["previous"] == key else 2)
        ):
            raise ValueError("外接交流波形核对失败")
    n = len(items[0][1][1])
    coeff = dict(channel=1, span=10.0, zero=meta["ADC 零点 / V"], gain=meta["ADC 增益"])
    spec = p.channel(coeff)
    if (
        audit["scope"] != "external-we1-only"
        or cfg["currentTripA"] != passive_program.limit(p)
        or meta.get("外接主请求") != p.request.hex()
        or meta.get("检查设置") != cfg["externalProgram"]
        or meta.get("外接切换证据") != {"slot": 2, "wait_ms": 17}
        or meta.get("连接位置") != "本机 USB"
        or meta.get("内置电阻") is not False
        or not 0 < n <= p.count
        or meta.get("电流检查上限 / A") != passive_program.limit(p)
    ):
        raise ValueError("WE1 记录与外接程序不符")
    if not prefix and state in ("complete", "stopped"):
        stop = meta.get("停止通信", {})
        receipt = passive_program.trailer.inspect(stop)
        if getattr(p, "turnaround", ()):
            boundary = p.count // 2
            turn = meta.get("Tafel 段间切换")
            commands = [packet.hex() for packet, _ in p.turnaround]
            if n >= boundary and (
                not isinstance(turn, dict)
                or turn.get("at") != boundary
                or not passive_program.tafel_boundary(turn.get("stop"))
                or turn.get("commands") not in [commands[:i] for i in range(len(commands) + 1)]
                or len(turn["commands"]) < len(commands)
                and turn["stop"] != stop
                or n > boundary
                and turn["commands"] != commands
                or state == "complete"
                and not passive_program.tafel_boundary(stop)
            ):
                raise ValueError("Tafel 段间切换证据或退出标记不符")
            if n < boundary and turn is not None:
                raise ValueError("Tafel 尚未到达转折却有切换证据")
        if "ssf_frame_bytes" in stop and (
            p.method != "SSF"
            or n >= p.count
            or stop["ssf_frame_bytes"] != p.positions[n].reads * 4
            or state != "stopped"
            or not receipt.interrupted
        ):
            raise ValueError("SSF 停止片段与对应段的原码宽度不符")
        returning = state == "complete" and p.method == "FTACV" and p.segments == 2
        if returning and not passive_program.return_exit(p, meta["固件"], n, stop):
            if "we1_ft_turn" not in stop:
                raise ValueError("外接 FTACV 往返收尾未核实")
            raw = items[0][0].source["原码字节 1–2 / LE"]
            observed = passive_program.ft_return_report(
                p, spec, meta["固件"], stop, raw.astype(int).tolist()
            )
            if stop["we1_ft_turn"] != observed:
                raise ValueError("外接 FTACV 往返收尾复算不一致")
        elif "we1_ft_turn" in stop:
            raise ValueError("非外接 FTACV 往返记录含多余换向证据")
        if (
            receipt.excess
            and not returning
            and not (state == "complete" and passive_program.ft_exit(p, meta["固件"], n, stop))
        ):
            raise ValueError("WE1 收尾字节未核实")
        if (
            meta.get("端口关闭") is not True
            or meta.get("退出序列") != "已发送"
            or state == "complete"
            and n != p.count
            or stop.get("sent")
            != (2 if state == "stopped" or p.method in passive_program.HOST_END else 0)
        ):
            raise ValueError("WE1 退出、停止或完整点数未确认")
    startup = dummy.preflight(bytes.fromhex(meta["启动原码"]), coeff, p.mv)
    if not startup["passed"] or abs(startup["potential_V"]) > 0.05 or startup != meta["启动检查"]:
        raise ValueError("WE1 启动检查原码不符")
    decode = dummy.Decoder(spec)
    axis = dummy.coordinates(p, spec)
    compound = (
        MixedComponents(p, ARRIVAL)
        if p.method == "SSF"
        else Components(p, ARRIVAL)
        if p.pulse and p.method != "STEP"
        else None
    )
    src = items[0][0].source
    if np.any(np.diff(src[ARRIVAL]) < 0) or src[ARRIVAL][0] < 0:
        raise ValueError("WE1 收数时钟不符")
    digest = sha256()
    for i in range(n):
        frame = spec.at(i)[0] if p.method == "SSF" else spec
        if p.method == "SSF":
            raw = b"".join(
                word(src[f"原码 {j + 1} / uint32 LE"][i], 4) for j in range(p.positions[i].reads)
            )
        else:
            parts = compound.parts if compound else [(0, frame.size)]
            raw = b"".join(word(src[f"原码字节 {a + 1}–{b} / LE"][i], b - a) for a, b in parts)
        if p.method == "STEP":
            cycle, step, mv = next(schedule)
            if (
                src["循环号"][i] != cycle
                or src["阶跃号"][i] != step
                or src["名义阶跃电位 / V"][i] != mv / 1000
            ):
                raise ValueError("STEP 原码位置与阶跃序列不符")
        digest.update(raw)
        ocpt_run.validate_counts(raw, frame)
        pt = decode(raw, i)
        passive_program.accept(p, pt)
        x = next(axis)
        if compound:
            compound.append(i, x, pt, raw, src[ARRIVAL][i])
        elif (
            items[0][1][1][i] != x
            or items[0][1][2][i] != pt.value
            or src["ADC 校正电压 / V"][i] != pt.volts
            or src["溢出标志"][i] != 0
            or p.method in dummy.STEPS
            and src["名义阶跃电位 / V"][i] != levels[i // per] / 1000
            or p.method == "CC"
            and src["电流 / A"][i] != pt.current
            or p.method in ("CA", "STEP")
            and src["接收累积电量 / C"][i] != (pt.charge or 0)
        ):
            raise ValueError("WE1 阶跃原码与曲线不符")
    if not prefix and any(
        name.metadata.get("外接原码 SHA256") != digest.hexdigest() for name, _ in items
    ):
        raise ValueError("WE1 ADC 原码摘要不符")
    if compound:
        for (name, data), (ref, check) in zip(items, compound.items("", n, {}), strict=True):
            if (
                name.metadata.get("核对的实验方案") != audit
                or data[0] != check[0]
                or name.metadata.get("通道") != ref.metadata.get("通道")
                or not np.array_equal(data[1:3], check[1:3])
                or any(not np.array_equal(name.source[k], v) for k, v in ref.source.items())
            ):
                raise ValueError("WE1 原码与脉冲分量不符")
    elif len(items) != 1 or meta.get("核对的实验方案") != audit:
        raise ValueError("WE1 通道或计划不符")
