"""No adapter needed. Exercise the two fixed reads and all early returns."""

import struct
from unittest.mock import Mock

import pytest

from voltlab.acquisition import link660
from voltlab.acquisition.calibration import adc_fields


def record():
    values = [0.0] * 4 + [9.0, -2.4, -9.0, 2.4] + [0.0] * 10
    return struct.pack(
        "<18I", *[round(32768 * 50000 * (1 + x / s)) for x, s in zip(values, (10.0, 2.5) * 9)]
    )


def run(monkeypatch, replies, *, expect_failure=False):
    monkeypatch.setattr(link660, "sleep", lambda _: None)
    monkeypatch.setattr(link660, "candidates", lambda: ["COM8"])
    sent = []

    class Fake:
        is_open = False
        in_waiting = 0

        def __enter__(self):
            self.is_open = True
            return self

        def __exit__(self, *_):
            self.is_open = False

        def write(self, packet):
            sent.append(packet)
            return len(packet)

        def read(self, n):
            item = replies.pop(0)
            assert n >= len(item)
            return item

    fake = Fake()
    monkeypatch.setattr(link660.serial, "Serial", Mock(return_value=fake))
    report = {}

    def query():
        return link660.probe(dict(port="COM8", baud=115200, confirmed=True, adc=True), trace=report)

    if expect_failure:
        with pytest.raises((ValueError, OSError)):
            query()
        assert "adc" not in report
    else:
        query()
    assert report["closed"] and not fake.is_open
    return sent, report


def test_fixed_read_order(monkeypatch):
    data = record()
    echo = [b"\x55", b"\xaa"]
    sent, report = run(monkeypatch, [*echo, data[:4], *echo, data])
    assert sent == [*echo, bytes([112, 0, 2, 0, 0, 0, 4, 0]), *echo, bytes([112, 0, 2, 0, 0, 0, 72, 0])]
    assert len(report["frames"]) == 4 and len(report["adc"]["rows"]) == 4
    for i, row in enumerate(report["adc"]["rows"]):
        assert row["channel"] == i // 2 + 1
        assert row["span"] == (10.0, 2.5)[i % 2]
        assert row["zero"] == 0.0 and row["gain"] == pytest.approx(1, abs=1e-6)


@pytest.mark.parametrize("prefix", [b"", bytes(3), bytes(4), bytes([255]) * 4, bytes([1]) * 4])
def test_invalid_prefix_never_attempts_a_second_handshake(monkeypatch, prefix):
    sent, _ = run(monkeypatch, [b"\x55", b"\xaa", prefix], expect_failure=True)
    assert len(sent) == 3


@pytest.mark.parametrize("reply", [record()[:-1], bytes(72), record()[:4] + bytes(68)])
def test_incomplete_changed_or_bad_record(monkeypatch, reply):
    sent, _ = run(
        monkeypatch, [b"\x55", b"\xaa", record()[:4], b"\x55", b"\xaa", reply], expect_failure=True
    )
    assert len(sent) == 6


def test_fails_on_second_handshake(monkeypatch):
    sent, _ = run(monkeypatch, [b"\x55", b"\xaa", record()[:4], b"\x55", b""], expect_failure=True)
    assert len(sent) == 5


def test_no_fallback_to_unity():
    bad = record()[:16] + bytes(56)
    with pytest.raises(ValueError):
        adc_fields(bad[:4], bad)
