"""Reconstruct output and current sampling evidence before advancing the queue."""

from voltlab.acquisition.checks import quiet, sine
from voltlab.experiments import sample_route


def verify(trace, native, envelope, count, stopped):
    wave = sine.bound_wave(native, trace["calibration"], envelope)
    info = trace["wave"]
    series = trace["series"]
    ack = series.get("acknowledged")
    replies = info["replies"]
    previous = info.get("previous")
    if (
        type(previous) is not int
        or not 0 <= previous <= 65535
        or len(replies) != 2
        or any(type(x) is not int or not 0 <= x < 256 for x in replies)
        or info.get("band") != native.band
        or info.get("selected") != native.identifier
        or info.get("verified") != native.identifier
        or info.get("sha256") != wave.digest
        or info.get("factor") != wave.factor
        or info.get("peak_V") != wave.peak
        or type(ack) is not int
        or not count - int(stopped) <= ack <= count
        or stopped
        and count == native.timing.count
        and ack == count
        or series.get("partial_bytes")
        and ack != count
    ):
        raise ValueError("交流输出校准、波形表或采样应答不一致")
    steps = trace["steps"]
    packets = []
    setup = sample_route.external_setup(native, native.parameters.method)
    for i, (pkt, _) in enumerate(setup):
        packets.append((pkt, 1, None, None))
        if pkt == sine.QUERY:
            packets[-1] = (pkt, 1, previous.to_bytes(2, "little"), None)
            for (key, block), status in zip(wave.tables, replies, strict=True):
                packets.append((key, 1, bytes([status]), len(block)))
            packets.append((sine.QUERY, 1, native.identifier.to_bytes(2, "little"), None))
        if pkt == sine.PROFILE:
            packets[-1] = (pkt, 1, bytes(1), None)
        if i > 0 and setup[i - 1][0] == quiet.AUX_ZERO:
            packets.append((quiet.CURRENT, trace["quiet"]["count"], None, None))
    packets.append((native.request, 1, None, None))
    packets.extend((pkt, 1, None, None) for pkt, _ in native.finish)
    if (
        len(steps) != 10 + len(packets)
        or [s["slot"] for s in steps[:10]] != [112, 112, 112, 63, 1, 93, 94, 95, 92, 91]
        or not all(s.get("complete") is True for s in steps)
    ):
        raise ValueError("交流仪器设置步骤不完整")
    for step, (pkt, n, reply, length) in zip(steps[10:], packets, strict=True):
        if (
            step["request_hex"] != pkt.hex()
            or step.get("repeat", 1) != n
            or step["slot"] != int.from_bytes(pkt[:2], "little")
            or reply is not None
            and step.get("reply_hex") != reply.hex()
            or length is not None
            and step.get("table_bytes") != length
        ):
            raise ValueError("交流请求、波形长度或实际回读不一致")
