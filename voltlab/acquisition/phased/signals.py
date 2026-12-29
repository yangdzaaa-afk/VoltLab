"""Synthetic CP and PSA input. Never infer an experimental response or open a port."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Epoch:
    segment: int
    tag: int
    points: int
    start: float
    end: float


def calibration(span):
    return dict(channel=1, span=span, zero=0.0, gain=1.0)


def monitor_count(plan):
    if plan.method == "CP":
        return plan.current_count
    # A synthetic deposition clock, independent of the stripping interval.
    ms = int(plan.duration * 1000) if plan.depositing else 0
    return min(ms, 1_000_000, max(2, ms // 200))


def epochs(plan, voltages):
    if plan.method == "PSA":
        yield Epoch(1, int(plan.dep < plan.end), voltages, plan.dep, plan.end)
        return
    first = int(plan.first == "a")
    level = (plan.low + plan.high) / 2
    for index in range(plan.segments):
        side = (first + index) % 2
        bound = (plan.low, plan.high)[side]
        holds = plan.counts[2 + side]
        # Timed and voltage-priority trials both use a known length.
        # Only the simulated endpoint differs. Neither predicts when a cell trips.
        end = bound if holds or not plan.timed else bound * 0.80 + level * 0.20
        yield Epoch(index + 1, side, plan.counts[side], level, end)
        level = end
        if holds:
            # 3 and 2 select words 29 and 30 respectively in the CP current reader.
            yield Epoch(index + 1, 3 - side, holds, bound, bound)


def _encode(phase, spec, data):
    counts = np.rint((1 + data / spec.full_scale) * 32768 * spec.divider)
    if np.any(counts < 0) or np.any(counts > 65535 * spec.divider):
        raise ValueError("当前参数生成的试读信号超过接收量程")
    body = counts.astype("<u4").view(np.uint8).reshape(-1, 4)
    packets = np.empty((len(body), spec.size), np.uint8)
    packets[:, 0] = phase.tag
    if spec.mode == 1:
        packets[:, 1] = 0x63  # A valid payload byte at this offset, never a terminator.
    packets[:, -max(2, spec.mode) :] = body[:, : max(2, spec.mode)]
    return packets.tobytes()


def _potential(phase, spec, u):
    ramp = u - 0.11 * np.sin(2 * np.pi * u)
    values = phase.start + (phase.end - phase.start) * ramp
    return -spec.amplification * values


def _hold(phase, spec, u):
    # Bounded bipolar amplifier voltages for the tag-specific gain.
    sign = 1 if phase.tag == 2 else -1
    return sign * (0.025 + 0.21 * np.exp(-6 * u))


def _deposition(plan, n, block):
    ms = int(plan.duration * 1000)
    for start in range(0, n, block):
        # The deliberately nonuniform clock makes use of a fixed dt detectable in tests.
        ticks = np.arange(start + 1, min(n, start + block) + 1, dtype=np.int64)
        times = ticks * ms // n
        if ms >= 4 * n:
            times -= np.where((ticks % 2 == 1) & (ticks < n), ms // (n * 5), 0)
        value = (-1 if plan.dep < plan.end else 1) * (0.04 + 0.7 / np.sqrt(1 + times * 0.004))
        raw = np.rint((1 + value / 10) * 32768 * 9999).astype("<u4")
        yield times, raw


def blocks(plan, voltages, current_count, voltage, current):
    """Give the receiver work in bounded chunks, splitting status and data bytes."""
    target = min(4096, max(2, (voltages + current_count) // 100))
    if plan.method == "PSA" and current_count:
        for times, raw in _deposition(plan, current_count, target):
            yield (times, raw)
    buffered = bytearray()
    stride = (voltage.size * target) | 1
    for phase in epochs(plan, voltages):
        spec = voltage if phase.tag < 2 else current
        for start in range(0, phase.points, 4096):
            u = np.arange(start + 1, min(start + 4096, phase.points) + 1) / phase.points
            values = (_potential if phase.tag < 2 else _hold)(phase, spec, u)
            buffered.extend(_encode(phase, spec, values))
            while len(buffered) >= stride:
                yield bytes(buffered[:stride])
                del buffered[:stride]
    if buffered:
        yield bytes(buffered)
    yield b"\x63"
