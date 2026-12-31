"""21.02 external route shared by the step, pulse and staircase families.

Only the passive WE1 adapter applies the load envelope. No caller-supplied
packets, mode switches, alternate transports, holds or implicit retries.
"""

from dataclasses import asdict, replace
from statistics import median
from time import perf_counter, sleep

from . import dummy, ocpt_run, trailer
from .chi660 import isolated
from .ocpt_run import _packet

SLOTS = dict(
    CA=16,
    CC=16,
    STEP=82,
    SCV=20,
    TAFEL=13,
    DPV=19,
    NPV=19,
    DNPV=72,
    SWV=22,
    DPA=69,
    DDPA=70,
    TPA=71,
    IPAD=85,
    SSF=81,
    ACV=24,
    SHACV=24,
    FTACV=21,
)
EXTRA_DAC = {"STEP", "DNPV", "DPA", "DDPA", "TPA", "IPAD", "SSF"}
WAVE = {"ACV", "SHACV", "FTACV"}
HOST_END = {*WAVE, "TAFEL", "DNPV", "DPA", "DDPA", "TPA", "IPAD"}
METHODS = frozenset(m.lower() for m in SLOTS)
BASELINE = (_packet(1), _packet(93, 0), _packet(94, 0), _packet(95, 0), _packet(92, 1), _packet(91, 1))


def external_setup(plan):
    slots = tuple(int.from_bytes(p[:2], "little") for p, _ in plan.setup)
    expected = (34, 3, 4, 6, 6) if plan.method in EXTRA_DAC else (34, 6, 6)
    if plan.method in WAVE:
        pair = (3, 4) if plan.method == "FTACV" else ()
        expected = (34, 74, 67, *pair, 6, 6, 63, 120, 117)
    if (
        plan.method not in SLOTS
        or slots[16:] != expected
        or slots.count(12) != 1
        or slots[12] != 12
        or plan.setup[12][0] != dummy.CHECK
        or 2 in slots
        or int.from_bytes(plan.request[:2], "little") != SLOTS[plan.method]
    ):
        raise ValueError("外接选择、启动检查或主请求不符合原厂时序")
    # Native 21.02 waits one extra ms on both sides of slot 2.
    at = -5 if plan.method in WAVE else -2
    p, ms = plan.setup[at - 1]
    return (*plan.setup[: at - 1], (p, ms + 1), (_packet(2), 18), *plan.setup[at:])


def resolve(config, interval=None, points=None):
    if type(config) is not dict or config.get("method") not in SLOTS:
        raise ValueError("未确认该方法的 WE1 外接流程")
    plan = dummy.resolve(config, interval, points, external_step=True)
    if isinstance(plan, dummy.pulse_scan.Scan):
        # Keep the existing trip threshold. Check even the largest unobserved
        # voltage transition against the 100 ohm fast path before switching.
        amp = abs(plan.amplitude_mv)
        jump = max(plan.width + amp, (2 if plan.method == "SWV" else 1) * amp + plan.step_mv)
        if plan.method in ("NPV", "DNPV"):
            jump = max(jump, abs(plan.end_mv - plan.mv) + amp)
        if jump > 2 * (max(plan.width, 10) + (0 if plan.method == "NPV" else 5)):
            raise ValueError("脉冲跳变超出 WE1 模拟池当前电流保护范围")
    external_setup(plan)
    if plan.range_code != 4 or plan.count < 2 or plan.width > 20 or abs(plan.mv) > 20:
        raise ValueError("WE1 量程或输出条件不符")
    return plan


def limit(plan):
    # Conservative reversal between opposite extrema through the 100 ohm
    # fast path. The ADC is fixed at 100 uA/V for this family. Pulses can
    # extend past the last staircase potential. Do not use averaged net Y.
    mv = (
        max(plan.width, 10)
        + (
            plan.amplitude_mv
            if isinstance(plan, dummy.alternating.Scan)
            else 5
            if plan.method == "FTACV"
            else 0
        )
        + {"DPV": 5, "SWV": 5, "DNPV": 5}.get(plan.method, 0)
    )
    return 1.25 * 2 * mv / 1000 / 100


# Observed independently after complete single-leg FTACV on firmware
# 22.02, for both sweep directions. Never trim a partial record or change
# the generic 11-byte ESC parser. The raw trailer stays in the VLT.
FT_EXIT = "55" + "e0" * 15 + "5555"


def ft_exit(plan, version, count, stop):
    return _ft_receipt(plan, version, count, stop, 1)


def _ft_receipt(plan, version, count, stop, segments):
    extra = 2 * (segments - 1)
    if (
        plan.method != "FTACV"
        or version != "22.02"
        or plan.segments != segments
        or count != plan.count
        or count != 8192
        or plan.native.points != 128
        or plan.width != 12
        or plan.frequency not in (5, 10)
        or stop.get("format") != 1
        or stop.get("sent") != 2
        or stop.get("excess_bytes") != 18 + extra
        or stop.get("tail_hex", "")[extra * 2 :] != FT_EXIT
        or not 400 <= stop.get("quiet_ms", 0) <= 3500
        or trailer.inspect(stop).interrupted
    ):
        return False
    echo = stop.get("ft_exit_echo")
    return (
        isinstance(echo, list)
        and len(echo) == 2
        and all(
            isinstance(x, dict) and x.get("tx") == x.get("rx") == token and 0 <= x.get("ms", -1) <= 110
            for x, token in zip(echo, ("55", "AA"), strict=True)
        )
    )


def ft_return_report(plan, spec, version, stop, words):
    """Recognise the external WE1 signature without changing any samples."""
    if (
        not _ft_receipt(plan, version, len(words), stop, 2)
        or (plan.up, plan.frequency) not in ((True, 5), (False, 10))
        or spec.method != "FTACV"
        or spec.size != 2
        or any(type(w) is not int or not 0 <= w <= 65535 for w in words)
    ):
        raise ValueError("外接 FTACV 往返收尾或方案不匹配")
    mid, n = dummy.ft_boundary.MID, plan.native.points
    tail = bytes.fromhex(stop["tail_hex"][:4])
    last = int.from_bytes(tail, "little")
    sample = spec.sample(tail, plan.count + 1, 0)
    if sample.overflow or abs(sample.values[0]) >= limit(plan) or words[mid - 1] != words[mid]:
        raise ValueError("FTACV 末字越限或缺少换向重复点")
    lag, amplitude = dummy.ft_boundary._offset(words, n)
    aligned = words[:mid] + words[mid + 1 :] + [last]
    residual, _ = dummy.ft_boundary._offset(aligned, n)
    peak = amplitude * spec.full_scale / 32768 / spec.adc_gain * spec.sensitivity * 1e6
    # 5 mV across the passive 100 Ω + (1 kΩ || C) path. Unlike the
    # internal resistor the AC amplitude depends on frequency.
    if not (4.5 <= peak <= 50 and 0.85 <= lag <= 1.15 and abs(residual) <= 0.15):
        raise ValueError("外接 FTACV 两段基波不符合单点错位")
    direction = 1 if plan.up else -1
    for leg in (aligned[:mid], aligned[mid:]):
        if direction * (sum(leg[-n:]) - sum(leg[:n])) <= 0:
            raise ValueError("FTACV 两段直流方向与计划不符")
        direction *= -1
    # Each slope belongs to one sweep direction. Mixing forward and
    # reverse cycles biases the central difference at the vertex.
    for start, end, edge in ((0, mid, mid), (mid, plan.count, mid + 1), (mid, plan.count, plan.count)):
        offset = int(edge == mid + 1)
        steps = [aligned[i + offset - 1] - aligned[i + offset - 2] for i in range(start + n, end, n)]
        step = median(steps)
        tolerance = max(2, 2 * median(abs(x - step) for x in steps))
        delta = aligned[edge - 1] - aligned[edge - 2]
        if step <= 0 or delta <= 0 or abs(delta - step) > tolerance:
            raise ValueError("FTACV 换向或末端读数与同段相邻周期不连续")
    return dict(
        rule="22.02/WE1-FTACV-turn-1",
        repeat_at=mid + 1,
        repeated=words[mid],
        tail=last,
        native_lag=round(lag, 6),
        aligned_lag=round(residual, 6),
        peak_uA=round(peak, 6),
    )


def return_exit(plan, version, count, stop):
    """Clean two-leg receipt with no extra word or inferred alignment."""
    receipt = trailer.inspect(stop)
    return (
        plan.method == "FTACV"
        and plan.segments == 2
        and version == "22.02"
        and count == plan.count == 8192
        and stop.get("format") == 1
        and stop.get("sent") == 2
        and not receipt.interrupted
        and not receipt.excess
        and receipt.marker == len(trailer.MARKER)
        and stop.get("replies") == ["55", "aa"]
        and 400 <= stop.get("quiet_ms", 0) <= 3500
    )


def tafel_boundary(stop, *, check_echo=True):
    if not isinstance(stop, dict) or type(stop.get("quiet_ms")) not in (float, int):
        return False
    receipt = trailer.inspect(stop)
    return (
        stop.get("format") == 1
        and stop.get("sent") == 2
        and receipt.marker == len(trailer.MARKER)
        and not receipt.interrupted
        and not receipt.excess
        and 400 <= stop.get("quiet_ms", 0) <= 3500
        and (not check_echo or stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"]))
    )


def accept(plan, point):
    if point.overflow or not abs(point.current) < limit(plan):
        raise IOError(f"WE1 电流达到 ±{limit(plan) * 1e6:g} µA 或 ADC 溢出，已中止")


def acquire(port, *, confirmed, interval, points, internal, trace, ready, received, cancel):
    plan = resolve(internal, interval, points)
    if confirmed is not True:
        raise ValueError("需明确确认原 WE1 无源模拟电解池接线")
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled"))
        return
    with isolated(port, confirmed=True, trace=trace) as link:
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("硬件配置与外接 WE1 采集条件不符")
        if plan.method == "FTACV":
            trace["dac_words"] = link.calibration["words"]
            plan = dummy.ft_resistor.calibrated(plan, ratio, trace["dac_words"])
            trace["dac"] = dummy.ft_resistor.verification(plan)
        elif plan.method in dummy.alternating.WAVE_COUNTS:
            plan = dummy.alternating.calibrated(plan, ratio)
            trace["dac"] = dummy.alternating.verification(plan, ratio)
        _execute(link, plan, rows[0], ready, received, cancel)


def _execute(link, plan, coeff, ready, received, cancel):
    setup = external_setup(plan)
    turn = getattr(plan, "turnaround", ())
    if turn and link.trace.get("firmware", {}).get("version") != "22.02":
        raise ValueError("Tafel 往返未核对当前固件")
    spec = plan.channel(coeff)
    trace = link.trace
    series = trace["series"] = dict(
        spec=asdict(spec),
        received=0,
        state="initializing",
        internal=False,
        request_hex=plan.request.hex(),
        limit_A=limit(plan),
    )
    ready(spec)
    decode = dummy.Decoder(spec)
    ft_words = [] if plan.method == "FTACV" and plan.segments == 2 else None

    def sample(raw, elapsed):
        i = series["received"]
        try:
            accept(plan, decode(raw, i))
        except Exception:
            series["rejected"] = dict(index=i, raw_hex=raw.hex(), received_s=elapsed)
            raise
        if ft_words is not None:
            ft_words.append(int.from_bytes(raw, "little"))
        received(raw, elapsed)

    launched = done = False
    started = perf_counter()
    trace["exit_sequence"] = "pending"
    series["state"] = "interrupted"
    try:
        baseline = tuple((p, 17 if i == 0 else 3) for i, p in enumerate(BASELINE))
        for pkt, ms in (*baseline, *setup):
            if cancel():
                series["state"] = "cancelled"
                return
            if perf_counter() - started > 8:
                raise TimeoutError("外接 WE1 初始化超时")
            if pkt == dummy.alternating.WAVE_QUERY:
                if plan.method == "FTACV":
                    dummy.ft_resistor.prepare(link, plan)
                else:
                    dummy.alternating.prepare(link, plan)
                if ms:
                    sleep(ms / 1000)
            elif pkt == dummy.alternating.PROFILE:
                if link.profile() != 0:
                    raise IOError("外接交流波形预检时硬件配置发生变化")
            elif pkt == dummy.CHECK:
                raw = link.request(pkt, size=4, timeout=0.55)
                series["startup_raw_hex"] = raw.hex()
                check = trace["connection_check"] = dummy.preflight(raw, coeff, plan.mv)
                if not check["passed"] or not abs(check["potential_V"]) <= 0.05:
                    raise IOError("外接 WE1 启动电位核对未通过")
            else:
                link.request(pkt, wait_ms=ms)
                if pkt == _packet(2):
                    series["external_route"] = dict(slot=2, wait_ms=17)
        if cancel():
            series["state"] = "cancelled"
            return
        link.request(plan.request, stream=True)
        launched = True
        series["state"] = "receiving"
        if turn:
            leg = replace(spec, length=spec.length // 2)
            origin = ocpt_run.perf_counter()
            if ocpt_run._collect(link, leg, sample, cancel, origin=origin):
                series["state"] = "turning"
                launched = False
                ocpt_run._stop(link)
                transition = series["tafel_turn"] = dict(
                    at=series["received"], stop=trace["stop"], commands=[]
                )
                if not tafel_boundary(trace["stop"], check_echo=False):
                    raise IOError("Tafel 首段结束标记异常，未启动返程")
                for j, (pkt, ms) in enumerate(turn):
                    if cancel():
                        break
                    launch = j == len(turn) - 1
                    link.request(pkt, wait_ms=ms, stream=launch, tafel_turn=plan if j == 0 else None)
                    launched = launch
                    transition["commands"].append(pkt.hex())
                if launched:
                    series["state"] = "receiving"
                    done = ocpt_run._collect(link, leg, sample, cancel, offset=leg.length, origin=origin)
        else:
            done = ocpt_run._collect(link, spec, sample, cancel)
        if (
            done
            and plan.method in dummy.alternating.WAVE_COUNTS
            and series.get("acknowledged") != plan.count
        ):
            raise IOError("交流确认字节不完整")
    except BaseException:
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            if launched:
                ocpt_run._stop(link, abort=not done or plan.method in HOST_END)
            for i, (pkt, ms) in enumerate(plan.finish):
                link.request(pkt, wait_ms=ms)
                if launched and i == 0 and plan.method == "FTACV" and pkt == _packet(1):
                    if echo := trace["steps"][-1].get("echo"):
                        trace["stop"]["ft_exit_echo"] = echo
            trace["exit_sequence"] = "sent"
    if turn and "tafel_turn" in series and not tafel_boundary(series["tafel_turn"]["stop"]):
        series["state"] = "review"
        raise IOError("Tafel 首段退出回显未核实")
    if turn and done and not tafel_boundary(trace["stop"]):
        series["state"] = "review"
        raise IOError("Tafel 返程退出回显未核实")
    if done and ft_words is not None:
        version, stop = trace["firmware"]["version"], trace["stop"]
        if not return_exit(plan, version, series["received"], stop):
            try:
                stop["we1_ft_turn"] = ft_return_report(plan, spec, version, stop, ft_words)
            except ValueError as exc:
                series["state"] = "review"
                raise IOError("外接 FTACV 往返收尾未核实，已保留转折与尾部原码") from exc
    elif trace["stop"]["excess_bytes"] and not (
        done and ft_exit(plan, trace["firmware"]["version"], series["received"], trace["stop"])
    ):
        series["state"] = "review"
        raise IOError("WE1 停止后有未解释的原码，已保留尾部")
    series["state"] = "complete" if done else "cancelled"
