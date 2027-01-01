"""Original IMPT timed storage policy, exercised against 21.02 in Unicorn.

The physical clock is monotonic and is never overwritten by a nominal grid.
After the first accepted complete window the vendor uses a separate logical
clock; the published USB coordinate remains the measured receive time.
"""

from dataclasses import dataclass
from math import isfinite

from ..decoders.adc import single

# Existing in-memory diagnostic records retain the original one-hour guard.
# Ordinary acquisition uses a paged journal for larger budgets.
MAX_ATTEMPTS = 20
MAX_ELAPSED_MS = 30_000
STREAM_MS = 3_600_000
# 12288 data bytes plus eight pilot bytes, 8N1 on the 115200-baud link.
MIN_WINDOW_MS = 12296 * 10 * 1000 // 115200
MAX_STREAM_WINDOWS = STREAM_MS // MIN_WINDOW_MS + 1


def wire_ms(interleaved):
    return (6152 * 10 * 1000 // 115200) if interleaved else MIN_WINDOW_MS


def max_windows(interleaved, *, sample=False):
    if sample:
        return budget(20_000_000, 500_000_000, interleaved=interleaved)[0]
    return STREAM_MS // wire_ms(interleaved) + 1


def budget(spacing_ms, duration_ms, *, interleaved=False, phase_ms=None):
    """One final storage interval plus room for setup and in-flight windows."""
    if (type(spacing_ms) is not int or type(duration_ms) is not int
            or not 1000 <= spacing_ms <= 20_000_000 or not spacing_ms <= duration_ms <= 500_000_000):
        raise ValueError("IMPT 原厂计时参数无效")
    horizon = duration_ms + spacing_ms
    minimum = wire_ms(interleaved)
    if phase_ms is not None:
        # The ADC integrates before sending its 50 bytes. The first late
        # arrival moves the clock origin. Include a complete window at
        # each boundary, independently of the requested storage spacing.
        if interleaved or len(phase_ms) != 2 or any(type(t) is not int or t <= 0 for t in phase_ms):
            raise ValueError("相位积分窗时钟无效")
        minimum = min(phase_ms)
        horizon += 2 * max(phase_ms)
    windows = max(MAX_ATTEMPTS, (horizon + 6000) // minimum + 1)
    elapsed = max(MAX_ELAPSED_MS, ((horizon + 999) // 1000 + 10) * 1000)
    return windows, elapsed


def bounds(spacing_ms, duration_ms, *, interleaved=False, phase_ms=None, paged=False):
    windows, elapsed = budget(spacing_ms, duration_ms, interleaved=interleaved, phase_ms=phase_ms)
    if spacing_ms == duration_ms:
        raise ValueError("IMPT 必须允许至少两个存点，请让时长大于存点间隔")
    if elapsed > STREAM_MS and not paged:
        raise ValueError("IMPT 预计连同末窗和退出余量超出当前采集层 1 小时范围，不自动缩短设定")
    return windows, elapsed


@dataclass(frozen=True)
class Decision:
    index: int
    logical_ms: int
    stored: bool
    native_seconds: int | None
    ending: bool


class Clock:
    def __init__(self, spacing_ms, duration_ms, *, interleaved=False, phase_ms=None):
        # A dry replay can examine the full parameter domain. Only the
        # physical driver additionally applies bounds() before USB access.
        self.windows, self.elapsed_ms = budget(
            spacing_ms, duration_ms, interleaved=interleaved, phase_ms=phase_ms
        )
        self.spacing = single(spacing_ms / 1000)
        self.duration = single(duration_ms / 1000)
        self.offset = 0
        self.stored = 0
        self.attempts = 0
        self.last = -1
        self.ended = False

    def feed(self, decision_ms):
        if (
            self.ended or type(decision_ms) is not int
            or not self.last < decision_ms <= self.elapsed_ms
            or self.attempts >= self.windows
        ):
            raise ValueError("IMPT 计时超出保护、顺序异常或截止后仍有新窗")
        self.last = decision_ms
        self.attempts += 1
        logical = decision_ms - self.offset
        store = single(logical / 1000) >= (self.stored + 1) * self.spacing
        native = None
        if store:
            if not self.stored:
                # The native first saved point supplies the reference clock,
                # even if the transfer took much longer than the interval.
                # 75F282/75F304 compare binary32 seconds, then truncate
                # spacing * 1000 for the timer origin. Do not round to seconds.
                logical = int(self.spacing * 1000)
                self.offset = decision_ms - logical
            self.stored += 1
            native = logical // 1000
            # Probe 5.1 s / 5.5 s both stored x=6, not x=5.
            self.ended = native >= self.duration
        return Decision(self.attempts, logical, store, native, self.ended)


def arrival_valid(arrival, decision_ms, prior, *, limit=MAX_ELAPSED_MS):
    return (
        type(arrival) in (int, float) and isfinite(arrival)
        and arrival > prior >= -1 and 0 <= arrival
        and int(arrival * 1000) <= decision_ms <= limit
    )
