"""Append-only VLRX file boundaries, read-only views and per-frame publication."""

import io

import numpy as np
import pytest

from voltlab.acquisition.framing import HEADER, MAGIC
from voltlab.acquisition.rx_capture import Capture, demo, impedance_demo, pack, pulse_demo, read
from voltlab.data import TraceName


def split(data):
    n, _ = HEADER.unpack_from(data, len(MAGIC))
    pos = len(MAGIC) + HEADER.size + n
    return data[:pos], data[pos:]


def append(stream, raw):
    pos = stream.tell()
    stream.seek(0, 2)
    stream.write(raw)
    stream.seek(pos)


@pytest.mark.parametrize("factory", [demo, pulse_demo, impedance_demo])
def test_incremental_read_and_immutable_prefix(factory):
    raw = factory()
    start, frames = split(raw)
    fp = io.BytesIO(start)
    c = Capture(fp, "test")
    assert c.count == 0 and c.advance(fp, follow=True) is None
    assert c.status == "等待数据"
    sample = None
    while frames:
        n = min(len(frames), max(120, len(frames) // 8))
        append(fp, frames[:n])
        frames = frames[n:]
        while c.advance(fp, follow=True):
            if not c.count:
                continue
            items = c.traces(TraceName)
            for name, (k, x, y, z) in items:
                assert len(x) == len(y) == c.count
                assert name.metadata["有效点数"] == c.count
                assert not x.flags.writeable and not y.flags.writeable
                if z is not None:
                    assert not z.flags.writeable
                for v in name.source.values():
                    assert len(v) == c.count and not v.flags.writeable
            if sample is None:
                sample = items[0][1][2]
                expected = sample.copy()
    assert c.closed and not c.issue and c.status == "收齐预期字节"
    assert c.count == c.spec.length
    assert not c.advance(fp, follow=True)
    np.testing.assert_array_equal(sample, expected)
    a = c.traces(TraceName)
    b = read(io.BytesIO(raw), "test", TraceName)
    for (name, data), (other, signal) in zip(a, b, strict=True):
        assert name == other and name.metadata == other.metadata
        for col, ref in zip(data, signal, strict=True):
            np.testing.assert_array_equal(col, ref)
        assert name.source.keys() == other.source.keys()
        for key in name.source:
            np.testing.assert_array_equal(name.source[key], other.source[key])


@pytest.mark.parametrize("n", [1, 4, 7, 8, 9, 22, 64])
def test_mid_frame_does_not_consume_or_expose_partial_data(n):
    head, frames = split(demo())
    fp = io.BytesIO(head + frames[:n])
    c = Capture(fp, "input")
    for _ in range(3):
        assert c.advance(fp, follow=True) is None
        assert fp.tell() == len(head) and c.count == 0 and not c.closed
    append(fp, frames[n:65])
    assert c.advance(fp, follow=True)
    assert c.count == 28 and len(c.receiver.pending) == 1
    assert c.traces(TraceName)[0][1][2].shape == (28,)
    append(fp, frames[65:130])
    assert c.advance(fp, follow=True) and c.count == 57
    c.finish("手动结束")
    assert c.issue == "手动结束" and c.status == "异常截断"
    assert not c.advance(fp, follow=True)


def test_corrupt_frame_poisoned_without_skipping_to_later_bytes():
    head, frames = split(demo())
    damaged = bytearray(frames)
    damaged[65 + 12] ^= 1
    fp = io.BytesIO(head + damaged)
    c = Capture(fp, "broken")
    assert c.advance(fp, follow=True) and c.count == 28
    prefix = c.digest.hexdigest()
    assert not c.advance(fp, follow=True)
    assert "校验失败" in c.issue and c.closed
    assert not c.advance(fp, follow=True)
    assert c.count == 28 and c.digest.hexdigest() == prefix
    assert "片段" in c.traces(TraceName)[0][0]


def test_complete_count_does_not_hide_an_extra_block():
    fp = io.BytesIO(demo() + pack(b"extra"))
    c = Capture(fp, "test")
    while c.advance(fp, follow=True):
        pass
    assert c.count == 1000 and c.closed
    assert "还有记录块" in c.issue
