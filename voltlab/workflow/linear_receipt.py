"""Audit sample staircase and Tafel records before another measurement."""

from voltlab.acquisition import trailer
from voltlab.acquisition.checks import linear_adc, quiet
from voltlab.acquisition.decoders.adc import range_value
from voltlab.experiments import sample_route


def _turn(trace, native, spec, source, limit, stopped):
    series = trace["series"]
    turn = series.get("tafel_turn")
    n = series["received"]
    per = spec.length // 2
    if turn is None:
        if native.turnaround and (not stopped or n > per) or "vertex" in trace:
            raise ValueError("缺少首段结束或返程证据")
        return []
    if not native.turnaround or turn["at"] != per or n < per or not trailer.tafel_segment(trace, native):
        raise ValueError("Tafel 首段退出证据与转折点不符")
    code = int(source["量程码"][per - 1]) if spec.mode == 14 else None
    if "last_conversion_hex" in turn:
        if spec.mode != 14:
            raise ValueError("定档转折不应含有自动范围证据")
        raw = source["原码字节 1–3 / LE"][per - 1]
        if (
            not 0 <= raw < 1 << 24
            or raw != int(raw)
            or turn["last_conversion_hex"] != int(raw).to_bytes(3, "little").hex()
        ):
            raise ValueError("Tafel 首段末次转换与原码不符")
    requests = linear_adc.at_vertex(native, code)
    commands = turn["commands"]
    if (
        turn["first_range"] != code
        or commands != [pkt.hex() for pkt, _ in requests[: len(commands)]]
        or (len(commands) < 3 and (n != per or not stopped or trace["stop"] != turn["stop"]))
    ):
        raise ValueError("Tafel 返程电位、档位或命令顺序与首段不符")
    packets = [(pkt, 1) for pkt, _ in requests[: min(2, len(commands))]]
    phase = trace.get("vertex")
    seconds = native.parameters.hold if len(commands) >= 2 else 0
    sense = range_value(code) if code is not None else spec.sensitivity
    cancelled = stopped and len(commands) == 2 and phase is not None and phase["state"] == "cancelled"
    quiet.verify(phase, seconds, spec, limit, vertex_sensitivity=sense, cancelled=cancelled)
    if phase and phase["count"]:
        packets.append((quiet.VERTEX, phase["count"]))
    if len(commands) == 3:
        if trace["stop"].get("replies") not in (["55", "aa"], ["e0e0e0e0e055", "aa"]):
            raise ValueError("返程停止回显异常")
        packets.append((requests[-1][0], 1))
    return packets


def verify(trace, native, spec, source, limit, stopped):
    setup = sample_route.external_setup(native, spec.method)
    packets = []
    for packet, _ in setup:
        packets.append((packet, 1))
        # The current monitor follows the filter after the auxiliary reset.
        if len(packets) > 1 and packets[-2][0] == quiet.AUX_ZERO:
            packets.append((quiet.CURRENT, trace["quiet"]["count"]))
    packets.append((native.request, 1))
    packets.extend(_turn(trace, native, spec, source, limit, stopped))
    packets.extend((p, 1) for p, _ in native.finish)
    steps = trace["steps"]
    if (
        len(steps) != 10 + len(packets)
        or [s["slot"] for s in steps[:10]] != [112, 112, 112, 63, 1, 93, 94, 95, 92, 91]
        or not all(step.get("complete") is True for step in steps)
        or any(
            s["request_hex"] != p.hex() or s.get("repeat", 1) != n
            for s, (p, n) in zip(steps[10:], packets, strict=True)
        )
        or trace["digital_setpoint_V"] != sample_route.setpoint(native, spec.method, trace["ratio"])
    ):
        raise ValueError("阶梯或 Tafel 实收的设置、切换或退出命令不完整")
