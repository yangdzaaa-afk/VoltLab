"""Direct open-circuit time series, limited to the isolated 660E 22.02 bench.

No user-defined frames. Only the fixed zero-bias, no-conditioning, no-hold
branch. Real samples are delivered separately from communication diagnostics.
"""

from dataclasses import asdict
from time import perf_counter, sleep

from .chi660 import isolated
from .decoders.adc import Channel, single
from .ocpt import timing
from .requests import packet as _packet
from .trailer import MARKER, MAX_BYTES

# Verified standard filter settings by sampling interval, high-speed link.
FILTER = {0.02: 5, 0.05: 5, 0.1: 6, 0.125: 6, 0.2: 6, 0.25: 6, 0.5: 6, 1.0: 7, 2.0: 7}


def plan(interval, points):
    if type(interval) not in (float, int) or interval not in FILTER:
        raise ValueError("未核对该开路采样间隔")
    if type(points) is not int or not 2 <= points <= 3000 or points * interval > 300:
        raise ValueError("台架测量需 2 至 3000 个点，时长不超过 300 秒")
    t = timing(interval, points * interval, single(0.00199999) / 6, 60000, 2e-6, 0.0001, 50)
    if t.count != points or t.mode not in (4, 5) or t.factor is None:
        raise ValueError("计时模式或计划点数不一致")
    return t


def setup(interval):
    return filter_setup(FILTER[interval], FILTER[interval])


def filter_setup(k, second, *, band=6):
    filters = _packet(6, 1, band, k)
    return (
        (filters, 100),
        (_packet(126, 0, second), 100),
        (_packet(0, 1), 18),
        (_packet(8, 0, 0, 0), 5),
        (_packet(9, 1, 1), 5),
        (_packet(43, 0), 0),
        (_packet(145, 1), 0),
        (_packet(39), 0),
        (_packet(74, 1), 5),
        (_packet(3, 32768), 2),
        (_packet(4, 32768), 2),
        (_packet(11, 32768), 2),
        (_packet(57, 0), 0),
        (_packet(46, 0), 0),
        (_packet(32), 100),
        (_packet(34, 0), 100),
        (filters, 100),
        (filters, 100),
        (_packet(48), 0),
        (_packet(93, 0), 3),
        (_packet(94, 0), 3),
        (_packet(95, 0), 3),
        (_packet(92, 1), 3),
        (_packet(91, 1), 3),
    )


def _series(t, *, dac=32768, range_code=1, direction=0, special_range=False):
    # Fields shared by several methods include constructor defaults and
    # DAC midscale. A zero-filled array is not a valid OCPT request.
    return _packet(
        26,
        dac,
        32768,
        0,
        0,
        0,
        0,
        0,
        range_code,
        int(special_range),
        t.reload,
        t.prescale,
        (t.factor or 0) & 65535,
        (t.factor or 0) >> 16,
        0,
        0,
        t.count & 65535,
        t.count >> 16,
        1,
        1,
        t.mode,
        0,
        t.low,
        t.high,
        0,
        2,
        direction,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    )


def finish():
    # Both the method and its outer runner perform shutdown.
    return (
        (_packet(1), 17),
        (_packet(47), 3),
        (_packet(1), 17),
        (_packet(0, 3), 18),
        (_packet(3, 32768), 2),
        (_packet(4, 32768), 2),
        (_packet(39), 0),
        (_packet(11, 32768), 2),
        (_packet(46, 0), 0),
        (_packet(8, 0, 0, 0), 5),
        (_packet(123, 0, 0, 0), 5),
        (_packet(47), 0),
        (_packet(9, 1, 1), 5),
        (_packet(145, 0), 0),
    )


def _stop(link, *, abort=True, paused_after=None):
    port = link.port
    stop = link.trace["stop"] = {"sent": 0, "format": 1}
    series = link.trace.get("series", {})
    if series.get("partial_bytes"):
        stop.update(partial_bytes=series["partial_bytes"], partial_hex=series["partial_hex"])
        if series.get("spec", {}).get("method") == "SSF" and series.get("ssf_frame_bytes"):
            stop["ssf_frame_bytes"] = series["ssf_frame_bytes"]
            if series.get("load") == "sample":
                stop["ssf_word_bytes"] = series["ssf_word_bytes"]
                if series.get("ssf_inputs") == 2:
                    stop["ssf_inputs"] = 2
    method = series.get("spec", {}).get("method")
    observe_tail = (
        paused_after is not None
        or series.get("external") is True
        and (
            method in ("CV", "LSV")
            or method in ("TAFEL", "FTACV", "ACV", "SHACV")
            and series.get("load") == "sample"
        )
        or method in ("OCPT", "ECN")
        and series.get("input_only") is True
    )

    def pending():
        try:
            return port.in_waiting
        except (OSError, ValueError):
            # Missing diagnostics can never prevent sending ESC.
            return None

    if observe_tail and abort:
        stop_clock = perf_counter()
        stop["before_esc"] = pending()
    # The continuous pause loop at 0x70CD7A uses exactly one ESC. This
    # exception never applies after a resume, or to a normal running stop.
    if paused_after is not None:
        stop["paused_after"] = paused_after
    for _ in range(1 if paused_after is not None else 2 if abort else 0):
        if port.write(b"\x1b") != 1:
            raise IOError("中止字节未写入，请现场检查设备状态")
        stop["sent"] += 1
        if observe_tail and stop["sent"] == 1:
            stop["first_esc_write_ms"] = round((perf_counter() - stop_clock) * 1000, 3)
        sleep(0.1)
        if observe_tail:
            # Record Windows queue depth after each ESC, without consuming
            # or reclassifying any residual bytes.
            stop.setdefault("after_esc", []).append(pending())
    # Bytes already queued during the final acquisition cannot be accepted
    # as command echoes or silently spliced onto the measured series.
    capture = bytearray()
    stop["trailing_bytes"] = 0
    port.timeout = 0.05
    t0 = last = perf_counter()
    while True:
        now = perf_counter()
        if now - t0 > 3.5 or len(capture) > MAX_BYTES:
            raise IOError("中止后仍有数据，请现场检查")
        n = port.in_waiting
        if n > MAX_BYTES - len(capture):
            raise IOError("停止后收到过多数据，请现场检查")
        if not n:
            if now - last >= 0.4:
                break
            sleep(0.01)
            continue
        data = port.read(n)
        if not capture:
            stop["first_tail_ms"] = round((perf_counter() - t0) * 1000, 1)
        capture += data
        last = perf_counter()
        stop["trailing_bytes"] = len(capture)
        stop["tail_hex"] = capture.hex()
        if not data:
            raise IOError("读取停止后的尾部数据失败，请现场检查")
    stop["quiet_ms"] = round((now - t0) * 1000, 1)
    marker = MARKER
    if abort and capture.endswith(marker):
        link.stop_reply = marker
        del capture[-len(marker) :]
        stop["marker_bytes"] = len(marker)
    stop["excess_bytes"] = len(capture)


def validate_counts(raw, spec):
    """The payload may contain more than one independent accumulation."""
    widths = getattr(spec, "widths", (spec.size,))
    if len(raw) != spec.size or sum(widths) != len(raw):
        raise ValueError("每点接收的原码字节数异常")
    if spec.method in ("CV", "LSV", "TAFEL") and spec.mode == 14:
        # Each tuple starts with a range byte followed by either a uint16
        # (14) or a four-byte accumulation (54, both inputs).
        width = 5 if getattr(spec, "divided", False) else 3
        for i in range(0, len(raw), width):
            if raw[i] > 12:
                raise ValueError("扫描自动量程码无效")
            if width == 5 and int.from_bytes(raw[i + 1 : i + 5], "little") > 65535 * spec.divider:
                raise ValueError("扫描自动量程原码超出累加范围")
        return
    offset = 0
    divisors = getattr(spec, "divisors", ()) or (spec.divider,) * len(widths)
    if spec.method == "IPAD":
        divisors = (1, 1, spec.divider)
    if spec.method in ("ACV", "SHACV"):
        divisors = (spec.divider * (spec.cycles >> 2),) * 4 + (1, 1)
    for size, divider in zip(widths, divisors, strict=True):
        if int.from_bytes(raw[offset : offset + size], "little") > 65535 * divider:
            raise ValueError("采样原码超出累加范围")
        offset += size


def _collect(
    link,
    spec,
    received,
    cancel,
    *,
    offset=0,
    origin=None,
    retain_rejected=False,
    inspect_partial=None,
    before_read=None,
):
    port = link.port
    port.timeout = 0.05
    series = link.trace["series"]
    start = perf_counter() if origin is None else origin
    ack_at = start + spec.interval
    timed_input = spec.method == "OCPT" and series.get("input_only") is True
    for index in range(spec.length):
        if before_read is not None and not cancel():
            before_read(port, index, start, cancel)
        frame = spec.at(index)[0] if spec.method == "SSF" else spec
        if spec.method == "SSF":
            series["ssf_frame_bytes"] = frame.size
            if series.get("load") == "sample":
                series["ssf_word_bytes"] = frame.widths[0]
                if frame.dual:
                    series["ssf_inputs"] = 2
        observe_final = timed_input and index == spec.length - 1
        if observe_final:
            last_start = perf_counter()
        partial = bytearray()
        # One bounded waiting period per point, including short reads.
        # The first word includes a startup conversion. Real arrival was
        # 188 ms at 100 ms/point and 989 ms at 500 ms/point.
        limit = perf_counter() + (2 if not index else 1) * frame.interval + 0.55
        if timed_input and not index and spec.mode in (0, 1):
            # The controller can hold every conversion until the last tick.
            # Keep checking for cancellation on each bounded serial read.
            limit += spec.length * spec.interval
        while len(partial) < frame.size:
            if cancel():
                series.update(partial_bytes=len(partial), partial_hex=partial.hex())
                return False
            try:
                chunk = port.read(frame.size - len(partial))
            except Exception:
                # A prior short read belongs to this window, not the later ESC tail.
                if partial:
                    series.update(partial_bytes=len(partial), partial_hex=partial.hex())
                raise
            partial.extend(chunk)
            if inspect_partial is not None and chunk and len(partial) < frame.size:
                # Do not defer multi-phase current protection until the final
                # measured phase. Only complete cycles are delivered to plots.
                inspect_partial(partial, len(partial) - len(chunk), perf_counter() - start)
            if perf_counter() > limit:
                series.update(partial_bytes=len(partial), partial_hex=partial.hex())
                raise TimeoutError(
                    f"第 {offset + index + 1} 点超时，已收到 {len(partial)}/{frame.size} 字节"
                )
        raw = bytes(partial)
        read_at = perf_counter()
        elapsed = read_at - start
        if observe_final:
            series["final_input_hex"] = raw.hex()
            series["final_read_ms"] = round(1000 * (read_at - last_start), 3)
        try:
            validate_counts(raw, frame)
        except ValueError as exc:
            if retain_rejected:
                series["rejected"] = dict(raw_hex=raw.hex(), elapsed_s=elapsed, index=offset + index + 1)
            raise ValueError(f"第 {index + 1} 点{exc}") from exc
        received(raw, elapsed)
        series["received"] = offset + index + 1
        if observe_final:
            series["final_delivery_ms"] = round(1000 * (perf_counter() - read_at), 3)
        if spec.method in ("ACV", "SHACV"):
            # Fixed range. The next point waits for a single host byte,
            # sent no earlier than one period after the previous byte.
            while (left := ack_at - perf_counter()) > 0:
                if cancel():
                    return False
                sleep(min(left, 0.01))
            if cancel():
                return False
            if port.write(b"\x00") != 1:
                raise IOError("交流采样确认字节未完整写入")
            series["acknowledged"] = index + 1
            ack_at = perf_counter() + spec.interval
    return True


def execute(link, interval, t, coeff, ready, received, cancel):
    spec = Channel(
        "OCPT",
        t.mode,
        t.count,
        10.0,
        coeff["zero"],
        coeff["gain"],
        single(10 * single(0.98)),
        t.interval,
        divider=t.low + 65536 * t.high,
    )
    link.trace["series"] = {
        "spec": asdict(spec),
        "received": 0,
        "state": "initializing",
        "isolated": True,
    }
    receive(link, spec, setup(interval), _series(t), ready, received, cancel)


def repeated_ocp_word(trace, spec, last):
    """22.02 OCPT only. No inference about when the device generated a word.

    A complete two-byte read first visible after ESC1 may match the last
    sample. Verify it separately from the accepted stream. A clean marker
    alone or a matching ADC value alone is insufficient.
    """
    from .trailer import inspect

    series, stop = trace["series"], trace["stop"]
    receipt = inspect(stop)
    depth = stop.get("after_esc")
    elapsed = [series.get("final_delivery_ms"), stop.get("first_esc_write_ms")]
    exit_packets = finish()
    ending = trace["steps"][-len(exit_packets) :]
    return (
        (trace["firmware"].get("version"), trace["firmware"].get("revision")) == ("22.02", "2022-10-11")
        and series.get("input_only") is True
        and series.get("load") == "sample"
        and spec.method == "OCPT"
        and spec.mode == spec.size == 2
        and series.get("received") == spec.length
        and "rejected" not in series
        and not series.get("partial_hex")
        and not series.get("partial_bytes")
        and type(last) is bytes
        and len(last) == spec.size
        and stop.get("format") == 1
        and stop.get("sent") == 2
        and receipt.excess == spec.size
        and receipt.marker == len(MARKER)
        and not receipt.interrupted
        and not receipt.missing
        and receipt.tail == last + MARKER
        and type(stop.get("before_esc")) is int
        and stop["before_esc"] == 0
        and depth == [spec.size, spec.size + len(MARKER)]
        and all(type(v) is int for v in depth)
        and all(type(v) in (int, float) and v >= 0 for v in elapsed)
        and sum(elapsed) < 1000 * spec.interval
        and type(stop.get("quiet_ms")) in (int, float)
        and 400 <= stop["quiet_ms"] <= 3500
        and stop.get("replies") == ["e0e0e0e0e055", "aa"]
        and trace.get("exit_sequence") == "sent"
        and len(ending) == len(exit_packets)
        and all(
            x.get("complete") is True and x.get("request_hex") == packet.hex()
            for x, (packet, _) in zip(ending, exit_packets, strict=True)
        )
    )


def verify_count_end(trace):
    """No ESC marker exists at the buffered count boundary. Require all fresh echoes."""
    stop = trace["stop"]
    packets = finish()
    steps = trace["steps"][-len(packets) :]
    if (
        stop.get("sent") != 0
        or stop.get("trailing_bytes") != 0
        or stop.get("excess_bytes") != 0
        or stop.get("partial_bytes", 0)
        or stop.get("marker_bytes", 0)
        or not 400 <= stop.get("quiet_ms", 0) <= 3500
        or len(steps) != len(packets)
        or any(
            step.get("complete") is not True
            or step.get("body_started") is not True
            or step.get("request_hex") != packet.hex()
            or [(pair.get("tx"), pair.get("rx")) for pair in step.get("echo", ())]
            != [("55", "55"), ("AA", "AA")]
            for step, (packet, _) in zip(steps, packets, strict=True)
        )
    ):
        raise ValueError("缓冲开路采集收齐后仍有尾码或退出回显不符")


def receive(link, spec, settings, request, ready, received, cancel, *, sample=False, count_end=False):
    """Shared OCPT protocol. The settings do not include a cell-on command."""
    series = link.trace["series"]
    if count_end and not (sample and spec.method == "OCPT" and spec.mode in (0, 1)):
        raise ValueError("只有开路缓冲采集可以按点数自然结束")
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return
    launched = False
    completed = False
    link.trace["exit_sequence"] = "pending"
    try:
        for packet, delay in settings:
            if cancel():
                break
            link.request(packet, wait_ms=delay)
        else:
            if not cancel():
                link.request(request, stream=True)
                launched = True
                series["state"] = "receiving"
                completed = _collect(link, spec, received, cancel, retain_rejected=sample)
    except BaseException:
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                if launched:
                    _stop(link, abort=not (count_end and completed))
                for packet, delay in finish():
                    link.request(packet, wait_ms=delay)
                if completed and count_end:
                    verify_count_end(link.trace)
                link.trace["exit_sequence"] = "sent"
            except BaseException:
                series["state"] = "interrupted"
                raise
    if (
        sample
        and launched
        and not (count_end and completed)
        and link.trace["stop"].get("marker_bytes") != len(MARKER)
    ):
        series["state"] = "review"
        raise IOError("开路采集终止标记不完整")
    if completed and link.trace["stop"]["excess_bytes"]:
        if (
            sample
            and not count_end
            and repeated_ocp_word(link.trace, spec, bytes.fromhex(series.get("final_input_hex", "")))
        ):
            series["post_stop_input_hex"] = series["final_input_hex"]
        else:
            series["state"] = "review"
            raise IOError("已分离尾部字节，需复核其含义和数量")
    series["state"] = "complete" if completed else "cancelled"


def acquire(port, *, confirmed, interval, points, trace, ready, received, cancel):
    t = plan(interval, points)
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("设备配置与已核对的开路连续读取不符")
        execute(link, interval, t, rows[0], ready, received, cancel)
