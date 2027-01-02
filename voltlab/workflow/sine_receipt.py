"""Reconstruct output and current sampling evidence before advancing the queue."""

from voltlab.acquisition.checks import ft_scan, quiet, sine
from voltlab.acquisition.requests import RDE_ZERO_EXTERNAL_ACK
from voltlab.experiments import sample_route


def verify(trace, native, envelope, count, stopped, *, fourier=False):
    wave = (ft_scan if fourier else sine).bound_wave(native, trace["calibration"], envelope)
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
        or fourier
        and "acknowledged" in series
        or not fourier
        and (
            type(ack) is not int
            or not count - int(stopped) <= ack <= count
            or stopped
            and count == native.timing.count
            and ack == count
            or series.get("partial_bytes")
            and ack != count
        )
    ):
        raise ValueError("交流输出校准、波形表或采样应答不一致")
    verify_packets(trace, native, "FTACV" if fourier else native.parameters.method, wave=wave)


def verify_packets(trace, native, method, *, wave=None):
    """Verify actual setup and switching order, including the external selection."""
    steps = trace["steps"]
    if method == "LSV" and "lsv_center" in trace:
        first = sample_route.lsv_center.verify(trace)
    else:
        first = 4
        if [s["slot"] for s in steps[:first]] != [112, 112, 112, 63]:
            raise ValueError(f"{method} 标定步骤不完整")
    baseline = first + 6
    packets = []
    setup = sample_route.external_setup(native, method)
    for i, (pkt, _) in enumerate(setup):
        packets.append((pkt, 1, None, None))
        if method == "HMV" and pkt[0] == 50:
            packets[-1] = (pkt, 1, bytes([RDE_ZERO_EXTERNAL_ACK]), 400)
        if wave is not None and pkt == sine.QUERY:
            previous = trace["wave"]["previous"]
            replies = trace["wave"]["replies"]
            packets[-1] = (pkt, 1, previous.to_bytes(2, "little"), None)
            for (key, block), status in zip(wave.tables, replies, strict=True):
                packets.append((key, 1, bytes([status]), len(block)))
            packets.append((sine.QUERY, 1, native.identifier.to_bytes(2, "little"), None))
        if wave is not None and pkt == sine.PROFILE:
            packets[-1] = (pkt, 1, bytes(1), None)
        if i > 0 and setup[i - 1][0] == quiet.AUX_ZERO:
            packets.append((quiet.CURRENT, trace["quiet"]["count"], None, None))
    packets.append((native.request, 1, None, None))
    packets.extend((pkt, 1, None, None) for pkt, _ in native.finish)
    if (
        len(steps) != baseline + len(packets)
        or [s["slot"] for s in steps[first:baseline]] != [1, 93, 94, 95, 92, 91]
        or not all(s.get("complete") is True for s in steps)
    ):
        raise ValueError(f"{method} 仪器设置步骤不完整")
    for step, (pkt, n, reply, length) in zip(steps[baseline:], packets, strict=True):
        if (
            step.get("request_hex") != pkt.hex()
            or step.get("repeat", 1) != n
            or step["slot"] != int.from_bytes(pkt[:2], "little")
            or reply is not None
            and step.get("reply_hex") != reply.hex()
            or length is not None
            and step.get("table_bytes") != length
        ):
            raise ValueError(f"{method} 请求、波形长度或实际回读不一致")


def range_codes(native, spec, name, rows, arrivals, limit, stopped):
    """Replay interleaved trial and plotted frames with their wire range."""
    from math import isfinite

    from voltlab.experiments.sine_range import Ranger

    s = name.metadata["样品采集核查"]["series"]
    trials = s.get("range_trials")
    decisions, ack = s.get("decisions"), s["acknowledged"]
    count = len(rows)
    # At most six steps up from range 3 and nine steps down. A down
    # transition suppresses any subsequent upward transition in this sweep.
    # A compensation retry uses the current code and may precede each change.
    if (
        type(trials) is not list
        or len(trials) > 15 + (3 * (count + 1 + 15) if native.compensated else 0)
        or type(decisions) is not int
        or not ack <= decisions <= count
        or decisions > ack + 1
        or type(s.get("range_code")) is not int
    ):
        raise ValueError("交流量程的确认或试读次数不符")
    ranger = Ranger(native, spec, limit)
    codes = []
    replies = bytearray()
    at = 0
    last = 0.0
    for i in range(count + 1):
        while at < len(trials) and trials[at]["index"] == i + 1:
            if i >= spec.length or i > ack:
                raise ValueError("交流试读出现在结束之后")
            trial = trials[at]
            at += 1
            elapsed = trial["elapsed_s"]
            if (
                type(elapsed) not in (int, float)
                or not isfinite(elapsed)
                or elapsed < last
                or type(trial["index"]) is not int
                or type(trial["code"]) is not int
                or not isinstance(trial["raw_hex"], str)
                or len(trial["raw_hex"]) != 48
            ):
                raise ValueError("交流试读缺少原码、量程或时钟")
            raw = bytes.fromhex(trial["raw_hex"])
            feedback = ranger.decide(raw, i)
            expected = ranger.trial(raw, i, elapsed, feedback)
            if not feedback.repeat:
                raise ValueError("交流试读没有触发重测")
            if (
                stopped
                and i == count
                and at == len(trials)
                and not s.get("partial_hex")
                and trial["control_hex"] != expected["control_hex"]
            ):
                _check_prefix(feedback, bytes.fromhex(trial["control_hex"]))
                expected["control_hex"] = trial["control_hex"]
            if trial != expected:
                raise ValueError("交流试读的量程与应答不符")
            ranger.advance(feedback, trial)
            last = elapsed
        if i < count:
            feedback = ranger.decide(rows[i].tobytes(), i)
            if last > arrivals[i] or feedback.repeat:
                raise ValueError("交流量程或偏置尚需重测，或采样时钟异常")
            codes.append(ranger.code)
            if i < decisions:
                if native.compensated:
                    replies.extend(feedback.control)
                ranger.advance(feedback)
            elif native.compensated:
                tail = bytes.fromhex(s["bias_hex"])[len(replies) :]
                _check_prefix(feedback, tail)
                replies.extend(tail)
            last = arrivals[i]
    if native.compensated and s.get("bias_hex") != replies.hex():
        raise ValueError("交流偏置与逐点应答不一致")
    if (
        at != len(trials)
        or s["range_code"] != ranger.code
        or s.get("trial_sha256") != ranger.digest.hexdigest()
    ):
        raise ValueError("交流试读原码、次序或末档不一致")
    ranger.protect(bytes.fromhex(s.get("partial_hex", "")))
    return codes


def _check_prefix(feedback, raw):
    """A stop may interrupt a multi-part reply, never an individual write."""
    prefix = b""
    for block, _ in feedback.blocks:
        if raw == prefix:
            return
        prefix += block
    raise ValueError("交流中止时的未完成应答不一致")
