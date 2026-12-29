"""No adapter needed. Exercise the two fixed reads and all early returns."""

import struct
from unittest.mock import Mock

import pytest

from voltlab.acquisition import link660
from voltlab.acquisition.calibration import (
    adc_fields,
    charge_comparison,
    checked_record,
    converter_fields,
)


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


def full_record():
    words = list(struct.unpack("<8I", record()[:32])) + [40960, 24576]
    for delta in (1.3, -1.984, 9.92, -1.984):
        words.extend(round(32768 * 50000 * (1 + d / 10)) for d in (-delta / 2, delta / 2))
    return struct.pack("<18I", *words)


def test_complete_record_on_existing_read_path(monkeypatch):
    raw = full_record()
    echo = [b"\x55", b"\xaa"]
    sent, report = run(monkeypatch, [*echo, raw[:4], *echo, raw])
    assert len(sent) == 6
    data = checked_record(report["adc"])
    assert struct.pack("<18I", *data["words"]) == raw
    assert data["charge"] == dict(factor=1.0, valid=True)
    assert [r["band"] for r in data["dac"]] == [2, 3, 4, 5]
    for row in data["dac"]:
        assert row["valid"] is True and row["factor"] == pytest.approx(1, abs=2e-6)


@pytest.mark.parametrize("word", [8, 9, 10, 13, 15, 16])
def test_bad_optional_pair_kept_and_flagged_separately(word):
    raw = bytearray(full_record())
    struct.pack_into("<I", raw, 4 * word, 0xFFFFFFFF)
    report = converter_fields(raw[:4], raw)
    assert report["rows"] == adc_fields(raw[:4], raw)
    assert [r["valid"] for r in [report["charge"], *report["dac"]]] == [
        i != (word - 8) // 2 for i in range(5)
    ]
    assert checked_record(report) == report


@pytest.mark.parametrize("pair", [(24576, 40960), (40960, 20000), (40960, 30000), (90000, 73616)])
def test_never_certify_native_cc_substitution(pair):
    raw = bytearray(full_record())
    struct.pack_into("<2I", raw, 32, *pair)
    report = converter_fields(raw[:4], raw)
    assert report["charge"]["factor"] == pytest.approx((pair[0] - pair[1]) / 16384)
    assert not report["charge"]["valid"]


@pytest.mark.parametrize("key", ["dac", "rows", "charge", "words"])
def test_recompute_before_trusting_remote_report(key):
    raw = full_record()
    report = converter_fields(raw[:4], raw)
    report[key] = []
    with pytest.raises(ValueError):
        checked_record(report)


@pytest.mark.parametrize(
    "delta,status", [(16000, "polarity"), (-16000, "consistent"), (0, "outside"), (28000, "outside")]
)
def test_native_creation_and_reload_have_different_sign_rules(delta, status):
    raw = bytearray(full_record())
    struct.pack_into("<2I", raw, 32, 32768, 32768 + delta)
    info = converter_fields(raw[:4], raw)
    result = charge_comparison(info)
    assert result["status"] == status
    assert result["creation"] == abs(delta / 16384)
    assert result["loaded"] == (16000 / 16384 if delta == -16000 else 1)
    if status == "outside":
        assert result["relative_pct"] is None
    else:
        assert result["relative_pct"] == pytest.approx(2.4 if delta > 0 else 0)
    assert info["charge"]["factor"] == -delta / 16384


@pytest.mark.parametrize(
    "section,key,replacement",
    [("rows", "gain", True), ("charge", "factor", True), ("charge", "valid", 1)],
)
def test_invalid_number_types_not_accepted_even_for_unity(section, key, replacement):
    raw = full_record()
    report = converter_fields(raw[:4], raw)
    r = report[section] if section == "charge" else report[section][0]
    r[key] = replacement
    with pytest.raises(ValueError):
        checked_record(report)
