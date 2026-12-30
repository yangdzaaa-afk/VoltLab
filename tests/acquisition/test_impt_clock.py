"""Decision vectors from original 21.02 Unicorn, not a device simulation claim."""

import pytest

from voltlab.acquisition.checks.impt_clock import Clock

# Absolute decision ms relative to original timer's initial value. The original
# GetTickCount return at the output decision increments the observed hook by 1 ms.
# Source EXE SHA256 c128f682...d4; capture JSONL SHA256 833aee29...54b0 and
# eeb7063c...8d. Expected stored window indices and native X from that replay.
CASES = (
    (1000, 5000, [2917, 5548, 8179], [1, 2, 3], [1, 3, 6]),
    (3000, 5000, [2917, 5546, 8177, 10806], [2, 4], [3, 8]),
    (4000, 9000, [2917, 5546, 8177, 10806], [2, 4], [4, 9]),
    (1000, 2000, [2917, 5548], [1, 2], [1, 3]),
    (1000, 2500, [2917, 5548], [1, 2], [1, 3]),
    (1000, 5000, [1117, 1948, 2777, 3608, 4439, 5270], [1, 3, 4, 5, 6], [1, 2, 3, 4, 5]),
    (3000, 5000, [1117, 1946, 2775, 3604, 4435, 5264, 6093, 6922], [4, 8], [3, 6]),
    (1000, 5000, [2917, 5548, 8179], [1, 2, 3], [1, 3, 6]),  # external selector
    (1000, 5100, [1117, 1948, 2777, 3608, 4439, 5270, 6101, 6930], [1, 3, 4, 5, 6, 8], [1, 2, 3, 4, 5, 6]),
    (1000, 5500, [1117, 1948, 2777, 3608, 4439, 5270, 6101, 6930], [1, 3, 4, 5, 6, 8], [1, 2, 3, 4, 5, 6]),
    (1000, 1000, [1000], [1], [1]),  # pure replay; not a released complete curve
    (1250, 4000, [1117, 1946, 2777, 3606, 4437, 5266], [2, 4, 6], [1, 2, 4]),
    (3000, 3000, [2917, 5546], [2], [3]),
)


@pytest.mark.parametrize("spacing,duration,ms,indices,x", CASES)
def test_original_storage_and_duration_logic(spacing, duration, ms, indices, x):
    clock = Clock(spacing, duration)
    decisions = [clock.feed(t) for t in ms]
    assert [d.index for d in decisions if d.stored] == indices
    assert [d.native_seconds for d in decisions if d.stored] == x
    assert [d.ending for d in decisions] == [False] * (len(ms) - 1) + [True]
    with pytest.raises(ValueError):
        clock.feed(ms[-1] + 100)


# 21.02 ClockProbe.measure, external=WE1, 2 mV, injected ReadFile delays.
# Each timestamp is relative to the initial origin, before the first stored point resets it.
@pytest.mark.parametrize("spacing,duration,times,expected", [
    (2000, 12000, [2917, 5548, 8179, 10810, 13441], [2, 4, 7, 9, 12]),
    (2500, 12000, [2917, 5548, 8179, 10810, 13441], [2, 5, 7, 10, 13]),
    (3123, 12345, [2917, 5546, 8177, 10806, 13437, 16068], [3, 8, 11, 13]),
    (10000, 120000, [11117, 21948, 32779, 43610, 54441, 65272, 76103, 86934, 97765, 108596, 119427, 130258],
        [10, 20, 31, 42, 53, 64, 74, 85, 96, 107, 118, 129]),
])
def test_native_extended_timestamps(spacing, duration, times, expected):
    clock = Clock(spacing, duration)
    results = [clock.feed(t) for t in times]
    assert [r.native_seconds for r in results if r.stored] == expected
    assert clock.ended and results[-1].ending
