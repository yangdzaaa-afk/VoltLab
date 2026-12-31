"""Check fixed-range 21.02 slot 16 against the installed host in memory only."""

import argparse
from pathlib import Path

from voltlab.acquisition.checks import chrono

from .daily_native import forbid_serial
from .pulse_scan import PulseHost


def cases():
    for method in ("CA", "CC"):
        for dt, per, n, start, first, second in (
            (1, 5, 3, 4, -12, 15),
            (7, 17, 5, 4, -12, 15),
            (8, 120, 2, -6, 12, -16),
            (9, 101, 1, 0, 14, -15),
            (10, 37, 4, 4, -19, 12),
            (99, 11, 3, -6, 16, -15),
            (100, 11, 3, 4, -12, 15),
            (130, 11, 3, 4, -12, 15),
            (131, 11, 3, 4, -12, 15),
            (132, 10, 3, 4, -12, 15),
            (251, 11, 4, -6, 12, -16),
            (1000, 11, 4, 0, 581, -418),
            (9997, 11, 4, 0, -581, 418),
            (10000, 5, 3, 0, 581, -418),
            (10, 5, 320, 0, 15, -15),
            (5, 5000, 20, 0, 15, -15),
        ):
            yield chrono.compile_plan(
                dict(
                    method=method,
                    start_mv=start,
                    first_mv=first,
                    second_mv=start if method == "CC" else second,
                    hold_ms=per * dt,
                    sample_ms=dt,
                    segments=n,
                )
            )


def verify(exe):
    forbid_serial()
    h = PulseHost(exe)
    complete = received = prefix = 0
    for p in cases():
        for internal in (True, False):
            if p.count <= 4000:
                assert h.verify(p, internal=internal) == p.count
                complete += 1
                received += p.count
            else:
                # Exercise both count words without synthesizing a long acquisition.
                word = (32768 * (p.timing.low + 65536 * p.timing.high)).to_bytes(p.timing.mode, "little")
                assert h.verify(p, internal=internal, partial=True, raw=word * 4) == 4
                prefix += 1
    print(f"21.02 CA/CC complete={complete} points={received} large-count prefix only={prefix}")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
