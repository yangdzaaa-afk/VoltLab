"""Small host-only fixtures from isolated numerical paths with invented inputs."""

import struct

import pytest

from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt import audit_cycle, timing
from voltlab.acquisition.requests import Request

ECHO = b"\x55\xaa"


def test_capacity_resolved_interval_and_header_are_consistent():
    value = timing(11e-6, 0.00009, 0.0001, 1000, 1e-6, 5e-6, 50)
    assert (value.interval, value.count, value.mode) == (single(15e-6), 6, 1)
    assert (value.low, value.high) == (8, 3)
    words = [0] * 37
    words[9:13] = [64036, 0, 123, 456]
    words[15:17] = [6, 0]
    words[19:23] = [1, 0, 8, 3]
    assert not value.mismatches(Request(26, tuple(words)))
    words[16] = 2
    words[22] = 5
    assert value.mismatches(Request(26, tuple(words))) == ("count", "high")
    longer = timing(11e-6, 0.00009, 0.0001, 3, 1e-6, 5e-6, 50)
    assert longer.interval == value.interval * 2 and longer.count == 3


@pytest.mark.parametrize(
    ("dt", "mode", "reload", "prescale", "factor", "low", "high"),
    [
        (1e-6, 0, 65436, 0, None, None, None),
        (8e-6, 0, 64736, 0, None, None, None),
        (9e-6, 1, 64636, 0, None, 4, 2),
        (0.0014, 2, 53870, 1, None, 512, 9),
        (0.01, 2, 3036, 2, 16, 4096, 12),
        (0.015, 4, 319, 2, 23, 14980, 0),
        (0.035, 4, 722, 2, 54, 20000, 0),
        (0.1, 5, 177, 2, 153, 34463, 1),
        (50, 5, 2, 3, 6358, 0, 256),
    ],
)
def test_timer_branches(dt, mode, reload, prescale, factor, low, high):
    t = timing(dt, min(400, dt * 9), 0.0001, 1000, 1e-6, 5e-6, 50)
    assert (t.mode, t.reload, t.prescale, t.factor, t.low, t.high) == (
        mode,
        reload,
        prescale,
        factor,
        low,
        high,
    )


@pytest.mark.parametrize(
    ("field", "invalid"), [(0, float("nan")), (1, 0), (2, False), (3, 1.5), (4, 0), (5, -1), (6, 110)]
)
def test_incomplete_profile_is_rejected(field, invalid):
    args = [0.1, 5, 0.0001, 1000, 1e-6, 5e-6, 60]
    args[field] = invalid
    with pytest.raises(ValueError):
        timing(*args)


def cycle():
    def pair(slot, *payload):
        return ECHO + struct.pack(f"<HH{len(payload)}H", slot, len(payload), *payload), ECHO

    return [
        pair(48),
        pair(93, 0),
        pair(94, 0),
        pair(95, 0),
        pair(92, 1),
        pair(91, 1),
        pair(26, *([0] * 37)),
        pair(1),
        pair(47),
    ]


def test_exit_variants_are_not_interchangeable():
    records = cycle()
    assert audit_cycle(records).complete
    assert audit_cycle(records[:7]).missing == (8, 9)
    with pytest.raises(ValueError):
        audit_cycle(records, omit_first_exit=True)
    records.pop(-2)
    assert not audit_cycle(records).complete
    assert audit_cycle(records, omit_first_exit=True).failures == (7,)
    tx, rx = records[6]
    updated = bytearray(tx)
    struct.pack_into("<H", updated, 6 + 2 * 23, 1)
    records[6] = (bytes(updated), rx)
    assert audit_cycle(records, omit_first_exit=True).complete


@pytest.mark.parametrize("position", range(9))
def test_failed_exchange_is_not_masked_by_later_success(position):
    records = cycle()
    records[position] = (b"\x55" * 11, b"")
    result = audit_cycle(records)
    assert result.failures == (position + 1,) and not result.complete
