"""Receive boundary evidence. Never classify ESC drain bytes as data points."""

from dataclasses import dataclass, replace

MAX_BYTES = 4096
MARKER = b"\x55" + b"\xe0" * 10
FT_MARKER = b"\x55" + b"\xe0" * 15 + b"\x55\x55"


@dataclass(frozen=True)
class Trailer:
    interrupted: bytes
    tail: bytes
    excess: int
    marker: int
    pause_verified: bool = False

    @property
    def missing(self):
        return self.excess + self.marker - len(self.tail)

    @property
    def summary(self):
        out = []
        if self.interrupted:
            out.append(f"未交付的采样片段 {len(self.interrupted)} 字节")
        if self.excess:
            out.append(f"收尾余量 {self.excess} 字节")
        if self.missing:
            out.append(f"旧记录仅保留收尾前 {len(self.tail)} 字节")
        return "，".join(out) + "。未计入曲线。" if out else ""


def _bytes(raw, count):
    if type(raw) is not str or len(raw) != 2 * count:
        raise ValueError("收尾记录原码长度异常")
    try:
        data = bytes.fromhex(raw)
    except ValueError:
        raise ValueError("收尾记录原码异常") from None
    if data.hex() != raw:
        raise ValueError("收尾记录原码异常")
    return data


def inspect(stop):
    """Check byte counts before reporting. Old records have a 64 byte prefix."""
    return _inspect(stop, 2)


def silent_pause(trace, receipt):
    """Silence permits a *probe*, never a successful stop by itself."""
    stop, series = trace["stop"], trace["series"]
    if "paused_after" not in stop or receipt.marker:
        return False
    return (
        stop.get("before_esc") == 0
        and stop.get("after_esc") == [0]
        and 400 <= stop.get("quiet_ms", 0) <= 3500
        and not (receipt.interrupted or receipt.tail or receipt.excess or receipt.missing)
        and "replies" not in stop
        and "failure" not in series
        and "rejected" not in series
        and not series.get("partial_bytes")
        and series["received"] < series["spec"]["length"]
        and _supported_firmware(trace.get("firmware", {}))
    )


def _supported_firmware(fw):
    return (
        fw.get("version") == "22.02"
        and fw.get("revision") == "2022-10-11"
        and fw.get("received") == 26
        and type(fw.get("ms")) in (int, float)
        and 0 <= fw["ms"] <= 110
    )


def _fresh_echo(step):
    echoes = step.get("echo")
    return (
        isinstance(echoes, list)
        and len(echoes) == 2
        and all(
            isinstance(f, dict)
            and f.get("tx") == f.get("rx") == token
            and type(f.get("ms")) in (int, float)
            and 0 <= f["ms"] <= 110
            for f, token in zip(echoes, ("55", "AA"), strict=True)
        )
    )


def _pause_exit(trace):
    # Match the exit bodies as well as each independent exchange when
    # reopening. A previously recorded firmware answer is not an exit.
    from .checks.common import _finish

    stop, steps = trace["stop"], trace["steps"]
    finish = _finish()
    for key in ("pause_probe", "pause_recheck"):
        probe = stop.get(key, {})
        if not _fresh_echo(probe) or not _supported_firmware(probe.get("firmware", {})):
            return False
    if len(steps) <= len(finish):
        return False
    launch = steps[-len(finish) - 1]
    return (
        launch.get("complete") is True
        and launch.get("request_hex") == trace["series"]["request_hex"]
        and all(
            step.get("complete") is True
            and step.get("body_started") is True
            and step.get("request_hex") == packet.hex()
            and step.get("slot") == int.from_bytes(packet[:2], "little")
            and "extra_bytes" not in step
            and _fresh_echo(step)
            for step, (packet, _) in zip(steps[-len(finish) :], finish, strict=True)
        )
    )


def inspect_sample(trace, *, before_finish=False):
    """Only a successful, unreleased 0x13 can select the one-ESC sample path."""
    stop, series = trace["stop"], trace["series"]
    events = series.get("pauses", [])
    latest = events[-1] if events else {}
    if "paused_after" not in stop and "stop" not in latest:
        return inspect(stop)
    spec = series.get("spec", {})
    n = stop.get("paused_after")
    if (
        spec.get("method") not in ("CV", "LSV", "i-t")
        or series.get("load") != "sample"
        or series.get("external") is not True
        or type(n) is not int
        or not 1 <= n <= series["received"]
        or latest.get("command") != "13"
        or latest.get("after") != n
        or "resume" in latest
        or "stop" not in latest
        or latest["stop"].get("afterConversions") != series["conversions"]
        or stop.get("format") != 1
        or stop.get("sent") != 1
    ):
        raise ValueError("暂停中止缺少本次已发且未恢复的暂停指令")
    receipt = _inspect(stop, 1)
    if not before_finish and ("pause_probe" in stop or "pause_recheck" in stop):
        if not silent_pause(trace, receipt) or not _pause_exit(trace):
            raise ValueError("暂停中止缺少两次独立固件核对或逐条退出回显")
        return replace(receipt, pause_verified=True)
    if not before_finish and (
        receipt.marker != len(MARKER)
        or receipt.excess
        or receipt.missing
        or not known_stop_echo(stop)
        or not 400 <= stop.get("quiet_ms", 0) <= 3500
    ):
        raise ValueError("暂停中止标记、静默或退出回显不完整")
    return receipt


def _inspect(stop, escs):
    if not isinstance(stop, dict):
        raise ValueError("缺少串口收尾记录")
    n = stop.get("trailing_bytes")
    excess = stop.get("excess_bytes")
    marker = stop.get("marker_bytes", 0)
    partial = stop.get("partial_bytes", 0)
    version = stop.get("format", 0)
    limit = 24
    if "ssf_frame_bytes" in stop:
        size = stop["ssf_frame_bytes"]
        word_size = stop.get("ssf_word_bytes", 4)
        inputs = stop.get("ssf_inputs", 1)
        if (
            type(size) is not int
            or type(word_size) is not int
            or word_size not in (2, 3, 4)
            or type(inputs) is not int
            or inputs not in (1, 2)
            or inputs == 2
            and word_size != 4
            or not word_size * inputs <= size <= word_size * inputs * 50
            or size % (word_size * inputs)
            or word_size == 3
            and size != 3
        ):
            raise ValueError("SSF 原码帧长度无效")
        limit = size - 1
    if (
        any(type(v) is not int for v in (n, excess, marker, partial, version))
        or not 0 <= n <= MAX_BYTES
        or version not in (0, 1)
        or not 0 <= partial <= limit
        or marker not in (0, len(MARKER))
        or excess < 0
        or excess + marker != n
    ):
        raise ValueError("收尾记录字节数与结束标记不符")
    data = _bytes(stop.get("tail_hex", ""), n if version else min(n, 64))
    fragment = _bytes(stop.get("partial_hex", ""), partial)
    if marker and (stop.get("sent") != escs or data[excess:] != MARKER[: max(0, len(data) - excess)]):
        raise ValueError("收尾记录的结束标记不符")
    if version and stop.get("sent") == escs and not marker and data.endswith(MARKER):
        raise ValueError("收尾记录未区分结束标记")
    return Trailer(fragment, data, excess, marker)


def remaining(meta):
    """Only show a receipt for an actual stop, never for a turn or preview prefix."""
    if meta.get("格式") != "VoltLab USB" or type(meta.get("请求停止时已收点数")) is not int:
        return ""
    stop = meta.get("停止通信")
    if not stop:
        return ""
    try:
        return inspect(stop).summary
    except ValueError:
        return "收尾原码不完整，请查看停止通信记录。"


def known_stop_echo(stop):
    """A new 55 and AA, optionally preceded by five post-ESC fill bytes.

    21.02 431D90 waits for the fresh tokens. Only the two observed shapes
    are accepted here. Never strip bytes from a measurement or the marker.
    """
    return stop.get("replies") in (["55", "aa"], ["e0" * 5 + "55", "aa"])


def tafel_boundary(stop, *, check_echo=True):
    if not isinstance(stop, dict) or type(stop.get("quiet_ms")) not in (float, int):
        return False
    receipt = inspect(stop)
    return (
        stop.get("format") == 1
        and stop.get("sent") == 2
        and receipt.marker == len(MARKER)
        and not receipt.interrupted
        and not receipt.excess
        and 400 <= stop.get("quiet_ms", 0) <= 3500
        and (not check_echo or known_stop_echo(stop))
    )


def repeated_scan_range(stop, last_conversion, *, check_echo=True):
    """22.02 mode 14. One repeated terminal range byte between ESCs, never a value."""
    r = inspect(stop)
    depth = stop.get("after_esc")
    return (
        type(last_conversion) is bytes
        and len(last_conversion) == 3
        and 0 <= last_conversion[0] <= 12
        and stop.get("format") == 1
        and stop.get("sent") == 2
        and not r.interrupted
        and not r.missing
        and r.excess == 1
        and r.marker == len(MARKER)
        and r.tail == last_conversion[:1] + MARKER
        and type(stop.get("before_esc")) is int
        and stop["before_esc"] == 0
        and depth == [1, len(MARKER) + 1]
        and all(type(n) is int for n in depth)
        and type(stop.get("quiet_ms")) in (int, float)
        and 400 <= stop["quiet_ms"] <= 3500
        and (not check_echo or known_stop_echo(stop))
    )


def check_phase_stop(stop, *, check_echo=True):
    """Only a complete, isolated ESC boundary can end a waiting phase reply."""
    tail = inspect(stop)
    quiet = stop.get("quiet_ms")
    if (
        tail.tail != MARKER
        or tail.excess
        or tail.interrupted
        or tail.marker != len(MARKER)
        or stop.get("format") != 1
        or stop.get("sent") != 2
        or type(quiet) not in (int, float)
        or not 400 <= quiet <= 3500
        or (check_echo and not known_stop_echo(stop))
    ):
        raise ValueError("阻抗积分中止后未确认独立停止标记或退出回显")


def check_be_handoff(stop, *, cancelled_fragment=b""):
    """Require an intact pre-stage exit, clean drain and independent echo."""
    tail = inspect(stop)
    replies = stop.get("replies", [])
    if (
        tail.tail != MARKER
        or tail.excess
        or tail.interrupted != cancelled_fragment
        or tail.marker != len(MARKER)
        or stop.get("format") != 1
        or not 400 <= stop.get("quiet_ms", 0) <= 3500
        or len(replies) != 2
        or replies[1] != "aa"
        or replies[0] not in ("e0" * n + "55" for n in range(33))
    ):
        raise ValueError("BE 预电解停止标记、排空或握手未确认，禁止进入正式电解")


def tafel_segment(trace, plan, *, live=False, check_echo=True):
    """Validate the first completed slot-13 scan before re-biasing and on reload.

    Treat a lone range byte as a candidate only between the two ESCs. It
    cannot authorize another command until the new handshake also succeeds.
    """
    series = trace["series"]
    turn = series["tafel_turn"]
    stop = turn["stop"]
    if live and stop != trace["stop"]:
        return False
    if tafel_boundary(stop, check_echo=check_echo):
        return True
    spec = series["spec"]
    per = plan.timing.count // 2
    if not turn.get("last_conversion_hex"):
        return False
    raw = _bytes(turn["last_conversion_hex"], 3)
    return (
        trace.get("firmware", {}).get("version") == "22.02"
        and trace["firmware"].get("revision") == "2022-10-11"
        and series.get("load") == "sample"
        and series.get("external") is True
        and spec["method"] == "TAFEL"
        and plan.parameters.automatic
        and plan.turnaround
        and plan.request[:2] == bytes((13, 0))
        and series.get("request_hex") == plan.request.hex()
        and spec["mode"] == plan.timing.mode == 14
        and spec["reads"] == plan.reads == 1
        and spec["length"] == plan.timing.count == per * 2
        and turn["at"] == per
        and type(turn["first_range"]) is int
        and turn["first_range"] == raw[0]
        and (
            not live
            or (
                series["received"] == series["conversions"] == per
                and not series.get("window_prefix_hex")
                and not series.get("partial_hex")
                and not series.get("partial_bytes")
                and "rejected" not in series
                and series.get("last_conversion_hex") == raw.hex()
                and not turn["commands"]
            )
        )
        and repeated_scan_range(stop, raw, check_echo=check_echo)
    )
