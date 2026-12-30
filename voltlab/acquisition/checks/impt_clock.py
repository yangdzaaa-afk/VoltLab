"""Original IMPT timed storage policy, exercised against 21.02 in Unicorn.

The physical clock is monotonic and is never overwritten by a nominal grid.
After the first accepted complete window the vendor uses a separate logical
clock; the published USB coordinate remains the measured receive time.
"""

from dataclasses import dataclass
from math import isfinite

MAX_ATTEMPTS = 20
MAX_ELAPSED_MS = 30_000


def bounds(spacing_ms, duration_ms):
    # Integer second intervals and a short duration, within the independently
    # replayed envelope. Preserve fractional duration in tenths of a second.
    if (
        type(spacing_ms) is not int or spacing_ms not in (1000, 3000, 4000)
        or type(duration_ms) is not int or duration_ms % 100
        or not spacing_ms < duration_ms <= 9000
    ):
        raise ValueError("IMPT 暂限 1/3/4 s 间隔、时长大于间隔且不超过 9 s（0.1 s 精度）")


@dataclass(frozen=True)
class Decision:
    index: int
    logical_ms: int
    stored: bool
    native_seconds: int | None
    ending: bool


class Clock:
    def __init__(self, spacing_ms, duration_ms):
        # Pure replay also permits probe values outside the released envelope.
        if (
            type(spacing_ms) is not int or type(duration_ms) is not int
            or not 1000 <= spacing_ms <= duration_ms <= 9000
        ):
            raise ValueError("IMPT 原厂计时参数无效")
        self.spacing = spacing_ms
        self.duration = duration_ms
        self.offset = 0
        self.stored = 0
        self.attempts = 0
        self.last = -1
        self.ended = False

    def feed(self, decision_ms):
        if (
            self.ended or type(decision_ms) is not int
            or not self.last < decision_ms <= MAX_ELAPSED_MS
            or self.attempts >= MAX_ATTEMPTS
        ):
            raise ValueError("IMPT 计时超出保护、顺序异常或截止后仍有新窗")
        self.last = decision_ms
        self.attempts += 1
        logical = decision_ms - self.offset
        store = logical >= (self.stored + 1) * self.spacing
        native = None
        if store:
            if not self.stored:
                # The native first saved point supplies the reference clock,
                # even if the transfer took much longer than the interval.
                self.offset = decision_ms - self.spacing
                logical = self.spacing
            self.stored += 1
            native = logical // 1000
            # Probe 5.1 s / 5.5 s both stored x=6, not x=5.
            self.ended = native * 1000 >= self.duration
        return Decision(self.attempts, logical, store, native, self.ended)


def arrival_valid(arrival, decision_ms, prior):
    return (
        type(arrival) in (int, float) and isfinite(arrival)
        and arrival > prior >= -1 and 0 <= arrival
        and int(arrival * 1000) <= decision_ms <= MAX_ELAPSED_MS
    )
