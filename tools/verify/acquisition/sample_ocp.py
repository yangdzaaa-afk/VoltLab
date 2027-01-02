"""Reproduce OCPT clock, single-channel ADC and duration boundaries in memory."""

import argparse
from pathlib import Path

from tools.verify.acquisition.daily_native import forbid_serial
from tools.verify.acquisition.ocpt_run import ECHO, OBJ, Host, X, Y
from voltlab.acquisition.checks.native_adc import open_circuit
from voltlab.acquisition.decoders.adc import ExtendedChannel, single


def compare(h, dt, n):
    p = open_circuit(dt, n * dt)
    t = p.timing
    div = 1 if t.mode <= 2 else t.low + 65536 * t.high
    ch = ExtendedChannel(
        "OCPT", t.mode, t.count, 10.0, single(0.007), single(0.993), single(9.8), t.interval, divider=div
    )
    raw = b"".join(
        int((32700 + i % 140) * div + (i % (div if div > 1 else 1))).to_bytes(ch.size, "little")
        for i in range(n + 2)
    )
    h.init(dt, dt * n, raw=raw)
    arr = [x[0][len(ECHO) :] for x in h.records]
    cmds = (*p.setup, (p.request, 0), *p.finish)
    assert len(arr) == len(cmds) == 39
    assert all(echo == ECHO for _, echo in h.records)
    waits = []
    for i, (_, delay) in enumerate(cmds, 1):
        if delay:
            waits.append((i, delay))
        if i == 25 and not p.count_end:
            waits.extend([(i, 100), (i, 100)])
    assert waits == h.waits and h.used == n * ch.size
    assert h.tx == b"".join(
        cmd + (b"\x1b\x1b" if j == 25 and not p.count_end else b"")
        for j, (cmd, _) in enumerate(h.records, 1)
    )
    for i, (a, (b, _)) in enumerate(zip(arr, cmds)):
        if a != b:
            raise AssertionError(
                (
                    "packet",
                    i,
                    [
                        (
                            j,
                            int.from_bytes(a[j : j + 2], "little"),
                            int.from_bytes(b[j : j + 2], "little"),
                        )
                        for j in range(0, len(a), 2)
                        if a[j : j + 2] != b[j : j + 2]
                    ],
                )
            )
    assert h.get(OBJ + 0x1340) == t.count == n
    for i, (x, y) in enumerate(zip(h.series(X, n), h.series(Y, n))):
        expected = ch.sample(raw[i * ch.size : (i + 1) * ch.size], i, 0)
        if y != expected.value:
            raise AssertionError(("Y", i, y, expected.value))
        if x != single((i + 1) * t.interval):
            raise AssertionError(("X", i, x, single((i + 1) * t.interval), single((i + 1) * single(dt))))
    return n


class Primary(Host):
    def settings_boundary(self):
        # Use the full original constructor's history and buffer boundaries.
        # This probe stops before the first data word.
        from .it_history import INITIAL

        self.put(OBJ + 0x1348, INITIAL[0])
        self.put(OBJ + 0x134C, INITIAL[1])

    def observe(self, em, addr, *args):
        if addr == 0x7595A7:
            self.halted = "before raw"
            em.emu_stop()
            return
        super().observe(em, addr, *args)


def adjusted_cases():
    for us in (1, 3, 8, 9, 10, 15, 25, 95, 100, 250, 300):
        for seconds in (262121 * us / 1e6, 1040000 * us / 1e6, 401, 500000):
            yield us, seconds
    yield from ((1, 4295), (1, 4295.1), (3, 12885.1), (300, 300))


def verify_adjusted(p):
    """Capture original settings before sizing, and slot 26 after doubling."""
    modes = set()
    wrapped = {}
    for us, seconds in adjusted_cases():
        dt = us / 1e6
        p.init(dt, seconds)
        m = open_circuit(dt, seconds, policy="native")
        t = m.timing
        # At the f32 boundary 9 µs × 262121 rounds down inside 21.02.
        assert m.interval_factor > 1 or (us == 9 and t.count == 262120)
        modes.add(t.mode)
        assert p.halted == "before raw" and len(p.records) == 25
        assert p.waits == [(i, d) for i, (_, d) in enumerate(m.setup, 1) if d]
        assert [cmd for cmd, _ in p.records[:-1]] == [ECHO + cmd for cmd, _ in m.setup]
        if m.wrapped_count is not None:
            # The host prematurely accepts the low word of a 64-bit count.
            # Compare the corrected main request against the same duration
            # and effective clock; the original filter check remains above.
            wrapped[us, seconds] = p.get(OBJ + 0x1B88)
            assert wrapped[us, seconds] == m.wrapped_count
            assert p.records[-1][0] != ECHO + m.request
            p.init(t.interval, seconds)
        assert t.count == p.get(OBJ + 0x1B88)
        assert t.interval == p.f(0x15FC) and t.mode == p.get(OBJ + 0x1B94)
        assert p.records[-1][0] == ECHO + m.request
    assert modes == {0, 1, 2, 4, 5}
    assert wrapped == {(1, 4295): 32714, (1, 4295.1): 132812, (3, 12885.1): 65755}


def verify(exe):
    forbid_serial()
    h = Host(exe)
    short = [*range(1, 10), *range(10, 100, 5), *range(100, 1000, 50), *range(1000, 2500, 100)]
    buffered = sum(compare(h, us / 1e6, max(100, 1000 // us + 1)) for us in short)
    grid = [k / 10000 for k in range(25, 101)] + [
        0.0101,
        0.01713,
        0.09997,
        0.09998,
        0.1,
        0.12,
        0.25,
        0.99977,
        0.99978,
        1.0,
        1.2345,
        9.997,
        9.998,
        10.0,
        30.0,
        50.0,
    ]
    n = sum(compare(h, dt, int(1 / dt) + 5) for dt in grid)
    # The long series are stopped before the first byte, not a duration test.
    p = Primary(exe)
    verify_adjusted(p)
    totals = []
    for dt in (1e-6, 0.0003):
        p.init(dt, dt * 262120)
        assert p.records[-1][0] == ECHO + open_circuit(dt, dt * 262120).request
        # At the next point 21.02 doubles the spacing without asking.
        # Verify what it sent, and that VoltLab won't replace the user's dt.
        seconds = dt * 262121
        p.init(dt, seconds)
        assert p.records[-1][0] == ECHO + open_circuit(dt * 2, seconds).request
        try:
            open_circuit(dt, seconds)
        except ValueError as exc:
            assert "262120" in str(exc)
        else:
            raise AssertionError("超过原厂缓冲容量时必须提示实际间隔变化")
    for dt, duration in ((1, 86400), (0.05, 12000), (30, 500000), (0.005, 3600)):
        p.init(dt, duration)
        native = open_circuit(dt, duration)
        assert (
            p.halted == "before raw"
            and len(p.records) == 25
            and p.get(OBJ + 0x1B88) == native.timing.count
        )
        assert p.records[-1][0] == ECHO + native.request
        totals.append(native.timing.count)
    return len(grid) + len(short), n + buffered, totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(verify(parser.parse_args().exe))
