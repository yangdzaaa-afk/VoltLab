"""Offline signal arrival, incomplete input, validation and durable partial histories."""

import io
import time

import numpy as np
import pytest

from voltlab.acquisition.framing import HEADER, MAGIC, pack
from voltlab.acquisition.rx_capture import demo, impedance_demo, pulse_demo, read
from voltlab.acquisition.source import Source
from voltlab.data import TraceName
from voltlab.workflow import sessions
from voltlab.workflow.streaming import Stream


def head_size(data):
    return len(MAGIC) + HEADER.size + HEADER.unpack_from(data, len(MAGIC))[0]


def wait(run, condition):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        _, state = run.snapshot()
        assert not state["error"], state
        if condition(state):
            return state
        time.sleep(0.015)
    raise AssertionError(state)


def append(path, b):
    with path.open("ab") as fp:
        fp.write(b)


@pytest.mark.parametrize(
    "kind,expected,channels,final",
    [
        ("current", 1000, 1, "complete"),
        ("split", 750, 1, "stopped"),
        ("swv", 240, 3, "complete"),
        ("impedance", 51, 1, "complete"),
    ],
)
def test_archive_all_channels_and_keep_display_selection(tmp_path, kind, expected, channels, final):
    raw = {"current": demo, "split": lambda: demo(True), "swv": pulse_demo, "impedance": impedance_demo}[
        kind
    ]()
    source = Source(data=raw)
    channel = channels - 1
    stream = Stream(source, dict(mode="raw"), channel=channel, folder=tmp_path)
    assert not stream.path.exists()
    assert not stream.snapshot()[0]
    stream.start()
    try:
        state = wait(stream, lambda d: d["state"] != "running")
    finally:
        stream.close()
    assert state["points"] == expected and state["state"] == final
    assert state["capture"]["channels"] == channels
    assert state["total"] == source.planned
    selected, _, _, _ = stream.view()
    assert len(selected) == 1
    arrays, options, actual = sessions.load(stream.path)
    assert actual == final and len(arrays) == channels and options["capture"]["channel"] == channel
    assert sessions.describe(stream.path)["source"] == "capture"
    reference = read(io.BytesIO(raw), source.title, TraceName)
    for (name, d), (n, values) in zip(arrays, reference, strict=True):
        assert n == name
        assert name.metadata["接收状态"] == n.metadata["接收状态"]
        assert name.metadata["设备结束"] == "没有设备确认"
        assert name.source.keys() == n.source.keys()
        for a, b in zip(d, values, strict=True):
            np.testing.assert_array_equal(a, b)
        for key in n.source:
            np.testing.assert_array_equal(name.source[key], n.source[key])
    np.testing.assert_array_equal(selected[0][1][2], arrays[channel][1][2])


def test_follow_commits_a_prefix_before_the_remainder_exists(tmp_path):
    raw = demo()
    path = tmp_path / "外部测试.vlrx"
    n = head_size(raw)
    path.write_bytes(raw[:n])
    stream = Stream(Source(path), dict(mode="raw"), follow=True, folder=tmp_path)
    stream.start()
    try:
        wait(stream, lambda d: d["capture"]["waiting"])
        assert not stream.path.exists()
        append(path, raw[n : n + 18])
        wait(stream, lambda d: "截断" in d["capture"]["waiting"])
        assert not stream.path.exists()
        append(path, raw[n + 18 : n + 65])
        wait(stream, lambda d: d["points"] == 28)
        saved, _, state = sessions.load(stream.path)
        assert len(saved[0][1][1]) == 28 and state == "incomplete"
        original = stream.view()[0][0][1][2].copy()
        seq = stream.change({"mode": "autopeak"}, "到达第一块")
        wait(stream, lambda d: d["saved"] == seq)
        stream.paused.set()
        wait(stream, lambda d: d["paused"])
        append(path, raw[n + 65 :])
        time.sleep(0.12)
        assert stream.snapshot()[1]["points"] == 28
        stream.paused.clear()
        wait(stream, lambda d: d["state"] == "complete")
    finally:
        stream.close()
    prefix, config, state = sessions.load(stream.path, seq, True)
    assert state == "bookmark" and config["mode"] == "autopeak"
    np.testing.assert_array_equal(prefix[0][1][2], original)
    meta = prefix[0][0].metadata
    assert meta["溢出点数"] == 0 and meta["有效点数"] == 28
    assert "完整输入块 SHA-256" not in meta and "恢复提示" not in meta
    assert sessions.timeline(stream.path)[0]["points"] == 28
    full, _, _ = sessions.load(stream.path)
    assert full[0][0].metadata["溢出点数"] == 1
    assert len(full[0][1][1]) == 1000 and path.read_bytes() == raw


@pytest.mark.parametrize("interruption", ["stop", "shrink", "crc"])
def test_early_end_keeps_only_verified_measurements(tmp_path, interruption):
    raw = demo()
    path = tmp_path / "follow.vlrx"
    head = raw[: head_size(raw) + 65]
    path.write_bytes(head)
    stream = Stream(Source(path), dict(mode="raw"), follow=True, folder=tmp_path)
    stream.start()
    try:
        wait(stream, lambda d: d["points"] == 28)
        if interruption == "crc":
            damaged = bytearray(pack(bytes(10)))
            damaged[-1] ^= 1
            append(path, damaged)
        elif interruption == "shrink":
            path.write_bytes(head[:-3])
        else:
            stream.stop.set()
        state = wait(stream, lambda d: d["state"] != "running")
    finally:
        stream.close()
    msg = {"stop": "手动结束", "shrink": "回退", "crc": "校验失败"}[interruption]
    assert msg in state["capture"]["issue"]
    saved, _, status = sessions.load(stream.path)
    assert status == "stopped" and state["points"] == len(saved[0][1][1]) == 28
    assert msg in saved[0][0].metadata["恢复提示"]


def test_empty_capture_stops_without_fabricating_points_or_files(tmp_path):
    raw = demo()
    path = tmp_path / "empty.vlrx"
    path.write_bytes(raw[: head_size(raw)] + pack(bytes(3)))
    source = Source(path)
    stream = Stream(source, dict(mode="raw"), folder=tmp_path)
    stream.start()
    try:
        state = wait(stream, lambda d: d["state"] != "running")
    finally:
        stream.close()
    assert state["state"] == "stopped" and not stream.path.exists()
    assert "不足两个完整点" in state["capture"]["issue"]
    assert not stream.snapshot()[0]
    with pytest.raises(ValueError, match="显示通道"):
        Stream(source, {}, channel=1, folder=tmp_path)
    with pytest.raises(ValueError, match="跟随"):
        Stream(Source(data=demo()), {}, follow=True, folder=tmp_path)


@pytest.mark.parametrize("idle", [True, -1, 0.001, 86401, "1", float("nan"), float("inf")])
def test_follow_timeout_validation(tmp_path, idle):
    path = tmp_path / "follow.vlrx"
    path.write_bytes(demo())
    with pytest.raises(ValueError, match="超时"):
        Stream(Source(path), {}, follow=True, idle=idle, folder=tmp_path)
    with pytest.raises(ValueError, match="超时"):
        Stream(Source(path), {}, follow=False, idle=3, folder=tmp_path)


@pytest.mark.parametrize("incomplete_block", [False, True])
def test_stalled_point_timeout_is_durable(tmp_path, incomplete_block):
    raw = demo()
    path = tmp_path / "idle.vlrx"
    first = raw[: head_size(raw) + 65]
    data = first + (pack(b"abcd")[:-1] if incomplete_block else b"")
    path.write_bytes(data)
    stream = Stream(Source(path), {}, follow=True, idle=0.25, folder=tmp_path)
    stream.start()
    try:
        waiting = wait(stream, lambda d: d["points"] == 28 and d["capture"]["waiting"])
        assert waiting["capture"]["remaining"] == 1
        assert waiting["capture"]["pendingBytes"] == 1
        assert waiting["capture"]["sampleBytes"] == 2
        state = wait(stream, lambda d: d["state"] != "running")
    finally:
        stream.close()
    saved, settings, status = sessions.load(stream.path)
    assert status == state["state"] == "stopped"
    assert settings["capture"]["idle"] == 0.25
    assert state["points"] == len(saved[0][1][1]) == 28
    assert state["capture"]["remaining"] is None
    info = saved[0][0].metadata
    assert "1/2 字节" in info["恢复提示"] and "没有完整新点" in info["恢复提示"]
    assert ("中途截断" in info["恢复提示"]) == incomplete_block
    assert info["设备结束"] == "没有设备确认"
    expected = read(io.BytesIO(raw), "reference", TraceName)
    np.testing.assert_array_equal(saved[0][1][2], expected[0][1][2][:28])
    assert path.read_bytes() == data


def test_pause_excludes_idle_time_and_new_complete_point_resumes(tmp_path):
    raw = demo()
    path = tmp_path / "pause.vlrx"
    n = head_size(raw)
    path.write_bytes(raw[:n])
    stream = Stream(Source(path), {}, follow=True, idle=0.3, folder=tmp_path)
    stream.paused.set()
    stream.start()
    try:
        time.sleep(0.45)
        assert stream.snapshot()[1]["state"] == "running"
        append(path, raw[n:])
        stream.paused.clear()
        wait(stream, lambda d: d["state"] == "complete")
    finally:
        stream.close()
    assert stream.snapshot()[1]["points"] == 1000


def test_stall_without_a_full_point_retains_input_without_empty_history(tmp_path):
    raw = demo()
    path = tmp_path / "stall.vlrx"
    path.write_bytes(raw[: head_size(raw)] + pack(bytes(1)))
    stream = Stream(Source(path), {}, follow=True, idle=0.12, folder=tmp_path)
    stream.start()
    try:
        state = wait(stream, lambda d: d["state"] != "running")
    finally:
        stream.close()
    assert not stream.path.exists() and state["points"] == 0
    assert "1/2 字节" in state["capture"]["issue"]


def test_recorder_cannot_change_the_data_schema(tmp_path):
    raw = demo()
    data = read(io.BytesIO(raw), "test", TraceName)
    m = sessions.describe_items(data)
    w = sessions.Recorder(tmp_path / "test.vlt", m, "{}", "capture")
    try:
        with pytest.raises(ValueError, match="通道"):
            w.write([], meta=[(*m[0][:4], 4, *m[0][5:])])
        assert w.meta == m and w.counts == [0]
    finally:
        w.close()
