"""Validate the lab computer's bench events before publishing them to the recorder."""

import json
import re
import subprocess
from queue import Empty, Queue
from threading import Thread
from time import monotonic

from voltlab import __version__

from . import dummy, noise_input, trailer
from .decoders.adc import Channel, single
from .decoders.charge_adc import Charge
from .decoders.pulse_adc import Pulse
from .ocpt_run import plan, validate_counts


def _spec(message, timing):
    fw = message.get("firmware")
    if not isinstance(fw, dict) or (fw.get("version"), fw.get("revision")) != ("22.02", "2022-10-11"):
        raise ValueError("实验电脑返回的工作站固件不符")
    try:
        codec = Charge if isinstance(timing, dummy.Internal) and timing.method == "CC" else Channel
        if isinstance(timing, dummy.Internal) and timing.pulse:
            codec = Pulse
        if isinstance(timing, dummy.sweep_step.Program):
            codec = dummy.sweep_step.Input
        elif isinstance(timing, dummy.frequency.Sweep):
            codec = dummy.frequency.Input
        elif isinstance(timing, dummy.spectral.Check):
            codec = dummy.spectral.Input
        if isinstance(timing, noise_input.CurrentInput):
            payload = message["spec"]
            if not isinstance(payload, dict) or payload.get("codes") not in ([], ()):
                raise ValueError("ECN 固定量程与计划不符")
            c = noise_input.Potential(**dict(payload, codes=()))
        else:
            c = codec(**message["spec"])
    except (KeyError, TypeError):
        raise ValueError("未收到完整的通道设置") from None
    if not abs(c.adc_zero) < single(0.12) or not single(0.95) < c.adc_gain < single(1.05):
        raise ValueError("实验电脑的 ADC 标定异常")
    if isinstance(timing, noise_input.CurrentInput):
        timing.verify(c)
        return c
    if isinstance(timing, dummy.IMPEDANCE_CHECKS):
        if c != timing.channel(*c.coefficients()):
            raise ValueError("实验电脑的双路采样窗与本机计划不符")
        return c
    if isinstance(timing, dummy.Internal):
        if c != timing.channel(dict(zero=c.adc_zero, gain=c.adc_gain)):
            raise ValueError("实验电脑测试方法、灵敏度或采样计划与本机不符")
        return c
    expected = Channel(
        "OCPT",
        timing.mode,
        timing.count,
        10.0,
        c.adc_zero,
        c.adc_gain,
        single(10 * single(0.98)),
        timing.interval,
        divider=timing.low + 65536 * timing.high,
    )
    if c != expected:
        raise ValueError("实验电脑采样设置与本机不符")
    return c


def _pump(reader, inbox, limit, line_limit=8192, *, strict=False):
    try:
        for _ in range(limit + 4):
            row = reader.readline(line_limit + 1)
            if not row:
                break
            if len(row) > line_limit or not row.endswith(b"\n"):
                if strict:
                    inbox.put(b"")
                break
            inbox.put(row)
        else:
            if strict:
                inbox.put(b"")
    except OSError:
        if strict:
            inbox.put(b"")
    finally:
        inbox.put(None)


def _event(row):
    if not row:
        raise IOError("与实验电脑的连接中断，未收到退出结果")
    try:
        message = json.loads(row)
    except (ValueError, RecursionError):
        raise ValueError("实验电脑返回的记录格式异常") from None
    if type(message) is not dict or type(message.get("event")) is not str:
        raise ValueError("无法辨认实验电脑发来的数据")
    return message


def _startup(message, spec, timing):
    check = message.get("connection_check")
    if isinstance(timing, noise_input.CurrentInput):
        return noise_input.recheck(check, spec)
    if dummy.resistor.supported(timing):
        return dummy.resistor.recheck(check, spec)
    code = check.get("raw") if isinstance(check, dict) else None
    if type(code) is not int or not 0 <= code <= 0xFFFFFFFF:
        raise ValueError("实验电脑未提供完整的启动检查原码")
    local = dummy.preflight(
        code.to_bytes(4, "little"),
        dict(channel=1, span=10.0, zero=spec.adc_zero, gain=spec.adc_gain),
        timing.mv,
    )
    if local != check or type(check.get("passed")) is not bool:
        raise ValueError("实验电脑启动检查结果不一致")
    return local


def _finish(message, trace, count, points, stopped):
    state = message.get("state")
    exited = message.get("exit_sequence")
    trace.update(
        closed=message.get("closed") is True,
        exit_sequence=exited,
        stop=message.get("stop"),
        wave=message.get("wave"),
        series=dict(state=state, received=count),
        remote_stop=message.get("reason"),
    )
    if message.get("error"):
        raise IOError(str(message["error"])[:300])
    if type(message.get("count")) is not int or message["count"] != count or not trace["closed"]:
        raise IOError("实验电脑收点计数或关闭状态不符")
    stop = trace.get("stop")
    if isinstance(stop, dict) and "format" in stop:
        if stop["format"] != 1:
            raise ValueError("实验电脑停止通信格式不符")
        trailer.inspect(stop)
    if state == "cancelled" and stopped and message.get("reason") == "operator":
        if exited == "sent" or (count == 0 and exited is None):
            return
    if state != "complete" or count != points or exited != "sent":
        raise IOError("实验电脑未完成采集或退出")


def _block(m, index, last, points):
    """Validate the whole batch before publishing even its first reading."""
    raw, times = m.get("raw"), m.get("elapsed")
    size = dummy.ft_resistor.BATCH
    if (
        type(m.get("index")) is not int
        or m["index"] != index
        or index % size
        or type(times) is not list
        or not 1 <= len(times) <= size
        or index + len(times) > points
        or type(raw) is not str
        or not re.fullmatch("[0-9a-f]{%d}" % (4 * len(times)), raw)
    ):
        raise ValueError("FTACV 原码块起始点、点数或长度异常")
    for t in times:
        if type(t) not in (int, float) or not last <= t < 3600:
            raise ValueError("FTACV 收到时间异常")
        last = t
    return bytes.fromhex(raw), times


def receive(
    process, port, *, interval, points, trace, ready, received, cancel, internal=None, noise_current=False
):
    noise = noise_input.resolve(noise_current, internal, interval, points)
    timing = noise or (
        plan(interval, points) if internal is None else dummy.resolve(internal, interval, points)
    )
    load_check = bool(noise) or dummy.resistor.supported(timing)
    ft = isinstance(timing, dummy.ft_resistor.Program)
    hmv = isinstance(timing, dummy.hmv_resistor.Program)
    ft_codes = [] if ft else None
    packets = points // dummy.ft_resistor.BATCH if ft else points
    inbox = Queue(maxsize=packets + 6)
    # The last event can include the entire 4096-byte serial drain in hex,
    # along with launch checks, error detail and the two exit echoes.
    line_limit = 2 * trailer.MAX_BYTES + 8192
    if isinstance(timing, dummy.IMPEDANCE_CHECKS):
        line_limit = max(line_limit, 2 * dummy.spectral.SAMPLE_SIZE + 1024)
    reader = Thread(
        target=_pump, args=(process.stdout, inbox, packets + int(load_check), line_limit), daemon=True
    )
    reader.start()
    index, last, heartbeat = 0, 0, 0
    stage, spec, stopped, done = "hello", None, False, False
    deadline = monotonic() + 20
    # The long sine table needs 10.67 s on the wire, and a single 0.1 Hz
    # cycle needs another 10 s. Keep the live heartbeat active throughout.
    gap = 34 if isinstance(timing, dummy.frequency.Sweep) and timing.low < 100 else 12

    def send(key):
        try:
            if process.stdin.write(key) != 1:
                raise BrokenPipeError
            process.stdin.flush()
        except OSError:
            raise IOError("无法向实验电脑发送控制信号") from None

    try:
        while True:
            now = monotonic()
            if now > deadline:
                raise TimeoutError("实验电脑回复超时，已停止等待")
            if not stopped:
                if cancel():
                    send(b"S")
                    deadline = now + gap
                    stopped = True
                elif stage != "hello" and now >= heartbeat:
                    send(b"H")
                    heartbeat = now + 0.4
            try:
                row = inbox.get(timeout=0.05)
            except Empty:
                continue
            m = _event(row)
            kind = m["event"]
            deadline = monotonic() + gap
            if kind == "hello" and stage == "hello":
                if (m.get("version"), m.get("port"), m.get("interval"), m.get("points")) != (
                    __version__,
                    port,
                    interval,
                    points,
                ):
                    raise ValueError("实验电脑采集程序、端口或计划不一致")
                if m.get("internal") != internal or m.get("noise_current", False) is not noise_current:
                    raise ValueError("实验电脑测试条件与本机不符")
                stage = "opening"
                if not stopped:
                    send(b"B")
                    heartbeat = monotonic() + 0.4
            elif kind == "ready" and stage == "opening":
                spec = _spec(m, timing)
                if ft or hmv:
                    # The load event supplies raw words for independent reconstruction
                    # before acknowledging any waveform or receiving its samples.
                    reported_dac = m.get("dac")
                if isinstance(timing, dummy.Internal) and timing.method in dummy.alternating.WAVE_COUNTS:
                    observed = m.get("dac")
                    ratio = observed.get("ratio") if isinstance(observed, dict) else None
                    physical = dummy.alternating.calibrated(timing, ratio)
                    if observed != dummy.alternating.verification(physical, ratio):
                        raise ValueError("实验电脑的直流电位字与实读参考系数不一致")
                    trace["dac"] = observed
                if isinstance(timing, dummy.IMPEDANCE_CHECKS):
                    observed = m.get("dac")
                    ratio = observed.get("ratio") if isinstance(observed, dict) else None
                    if observed != timing.verification(ratio):
                        raise ValueError("阻抗电位或时钟设置与实读系数、采集计划不一致")
                    trace["dac"] = observed
                trace["firmware"] = m["firmware"]
                stage = "load" if load_check else "recording"
                if not stopped:
                    ready(spec)
                    if not cancel():
                        trace["exit_sequence"] = "pending"
                        send(b"A")
            elif kind == "load" and stage == "load" and spec and load_check:
                check = _startup(m, spec, timing)
                if not check["passed"]:
                    raise ValueError("实验电脑 ECN 零偏超限" if noise else "实验电脑内阻响应未通过")
                if ft:
                    physical = dummy.ft_resistor.recheck(timing, reported_dac, check["words"])
                    trace["dac"] = dummy.ft_resistor.verification(physical)
                if hmv:
                    physical = dummy.hmv_resistor.recheck(timing, reported_dac)
                    trace["dac"] = dummy.hmv_resistor.verification(physical)
                trace["connection_check"] = check
                if not stopped and not cancel():
                    send(b"L")
                    stage = "recording"
            elif kind == "block" and ft and stage == "recording" and spec:
                data, times = _block(m, index, last, points)
                for j, t in enumerate(times):
                    raw = data[2 * j : 2 * j + 2]
                    ft_codes.append(int.from_bytes(raw, "little"))
                    received(raw, t)
                    index, last = index + 1, t
            elif kind == "point" and not ft and stage == "recording" and spec:
                raw, t = m.get("raw"), m.get("elapsed")
                frame = (
                    spec.at(index)[0]
                    if index < points and isinstance(spec, dummy.sweep_step.Input)
                    else spec
                )
                size = frame.size
                if index < points and isinstance(spec, dummy.spectral.WindowInput):
                    size = spec.frame_size(index + 1)
                if (
                    type(m.get("index")) is not int
                    or m["index"] != index
                    or index >= points
                    or type(t) not in (float, int)
                    or not last <= t < 3600
                    or type(raw) is not str
                    or not re.fullmatch(r"[a-f0-9]{%d}" % (2 * size), raw)
                ):
                    raise ValueError("实验电脑采样点的点号、时间或原码长度异常")
                data = bytes.fromhex(raw)
                if isinstance(spec, dummy.spectral.WindowInput):
                    spec.validate(data, index + 1)
                else:
                    validate_counts(data, frame)
                if noise:
                    noise_input.decode(spec, data, index + 1, 0.0)
                received(data, t)
                index, last = index + 1, t
            elif kind == "done" and stage != "hello":
                done = True
                try:
                    _finish(m, trace, index, points, stopped)
                except IOError:
                    # A failed preflight can be the only reading. Check the
                    # raw value locally without losing the termination error.
                    if (noise or internal is not None) and spec is not None and m.get("connection_check"):
                        try:
                            trace["connection_check"] = _startup(m, spec, timing)
                        except ValueError:
                            pass
                    raise
                if (noise or internal is not None) and index:
                    checked = _startup(m, spec, timing)
                    if not checked["passed"] or (load_check and trace.get("connection_check") != checked):
                        raise ValueError("实验电脑启动检查结果不一致")
                    trace["connection_check"] = checked
                    if isinstance(timing, dummy.frequency.Sweep):
                        if timing.low < 100:
                            dummy.frequency.validate_wave(trace["wave"])
                        if m.get("communication") is not None:
                            trace["communication"] = dummy.frequency.validate_communication(
                                m["communication"], index, timing
                            )
                    if hmv:
                        dummy.hmv_resistor.check_wave(trace.get("wave"))
                    if ft:
                        dummy.ft_resistor.check_wave(timing, trace.get("wave"))
                        if trace["series"]["state"] == "complete":
                            dummy.ft_boundary.recheck(
                                timing, spec, trace["firmware"]["version"], trace.get("stop"), ft_codes
                            )
                    if timing.method in dummy.alternating.WAVE_COUNTS:
                        wave = trace["wave"]
                        key = dummy.alternating.identifier(timing)
                        if (
                            not isinstance(wave, dict)
                            or wave.get("selected") != key
                            or (wave.get("previous") != key and wave.get("verified") != key)
                        ):
                            raise ValueError("实验电脑的交流波形编号不匹配")
                try:
                    if inbox.get(timeout=8) is not None or process.wait(timeout=3) != 0:
                        raise IOError("采集程序退出异常或有多余的采样数据")
                except (Empty, subprocess.TimeoutExpired):
                    raise TimeoutError("实验电脑的采集程序未正常结束") from None
                return
            else:
                raise ValueError("实验电脑采集事件顺序异常")
    finally:
        if not done and not stopped:
            try:
                send(b"S")
            except OSError:
                pass
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        reader.join(1)
