"""21.02 i-t zero actions in Unicorn. Synthetic inputs only. No device transport."""

import argparse
import struct
from pathlib import Path
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE

from voltlab.acquisition.checks.native_adc import timed_voltage_us
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.runtime_origin import available

from .daily_native import forbid_serial
from .dummy import OBJ, VIEW, X, Y
from .it_stream_clock import ClockHost, PairedClock

CURRENT, TIME = 0xE175CC, 0xE175D0


def menu(h):
    h.load(0x50FB10, 0x50FB58)
    h.load(0x4E9690, 0x4E96EE)
    h.reset()
    for method, index in (("i-t", 11), ("CV", 0)):
        h.put(VIEW + 0x800868, index)
        for dt in (0.001, 0.0019998, 0.002, 0.2):
            h.em.mem_write(VIEW + 0x800B18, struct.pack("<f", dt))
            spec = SimpleNamespace(method=method, mode=2, interval=dt)
            assert h.run(0x50FB10, obj=VIEW) == available(spec)
    for code, handler, flag in ((0x80D5, 0x4E9690, CURRENT), (0x80D8, 0x4E96C0, TIME)):
        h.load(0xC2ACA0, 0xC2ACE8)
        assert bytes(h.em.mem_read(0xC2ACA0 if flag == CURRENT else 0xC2ACD0, 24)) == struct.pack(
            "<6I", 273, 0, code, code, 57, handler
        )
        for active, blocked in ((0, 0), (1, 1), (1, 0)):
            h.put(VIEW + 0x802468, active)
            h.put(0xE17DD8, blocked)
            h.put(flag, 0)
            h.run(handler, obj=VIEW)
            assert h.get(flag) == int(active and not blocked)
        h.put(flag, 0)


def compare(h, us, code, *, stress=False):
    # 0x735077 / 0x73812F poll after a complete point. Time takes priority
    # over a simultaneous current request. The latter survives to the next point.
    n = 13
    h.sens = single(10.0**-code)
    h.program = timed_voltage_us(0.005, us, n, code, ratio=1.0, auxiliary=h.auxiliary)
    h.input_points = n + 3
    plan = SimpleNamespace(
        method="i-t", range_code=code, sensitivity=h.sens, mv=5, interval=us / 1e6, count=n
    )
    seen = 0
    charge = clock = offset = 0.0
    expected = bytearray()
    base = None

    def point(em, addr, *_):
        nonlocal seen, charge, clock, offset, base
        if base is None:
            base = len(h.tx)
        assert h.tx[base:] == expected
        width = h.spec.size
        raw = h.raw[seen * width : (seen + 1) * width]
        seen += 1
        j = seen if seen <= 3 else seen - 3
        assert h.get(OBJ + 0x1340) == j
        decoded = h.spec.sample(raw, j, charge)
        clock = single(clock + h.spec.interval)
        charge = decoded.charge
        assert h.f(0x1814) == charge and h.series(X, j)[-1] == clock
        assert h.series(Y, j)[-1] == decoded.value
        if h.auxiliary:
            position = h.get(OBJ + 0x1348) // 2 + j - 1

            assert struct.unpack("<f", em.mem_read(h.get(OBJ + 0x1980) + 4 * position, 4))[
                0
            ] == h.spec.voltage(raw)
        if stress and seen == 1:
            # Exercise both compensation signs and the clamp without ADC overload.
            primary = width // (2 if h.auxiliary else 1)
            frames = bytearray(h.raw)
            for i, adc in ((1, 8000), (3, 8000), (6, 55000)):
                frames[i * width : i * width + primary] = (adc * h.spec.divider).to_bytes(
                    primary, "little"
                )
            h.raw = bytes(frames)
            h.rx = h.rx[: h.begin] + h.raw
        if seen == 3:
            # 0x738A91 drains two (primary word, uint24) pairs in
            # modes 24/25/34/35 before restarting the paired display.
            if h.auxiliary and h.spec.wire_mode in (24, 25, 34, 35):
                drain = bytes(width + 6)
                h.rx = h.rx[: h.cursor] + drain + h.rx[h.cursor :]
            h.put(TIME, 1)
            h.put(CURRENT, 1)
            clock = charge = 0.0
        if seen in (2, 4, 7):
            if seen == 4:
                assert h.get(CURRENT) == 1 and h.get(TIME) == 0
            else:
                h.put(CURRENT, 1)
            h.rx = h.rx[: h.cursor] + b"\xfe\xfe" + h.rx[h.cursor :]
            # Native compensation uses the calibrated primary ADC voltage,
            # before sign/sensitivity, independent of auxiliary voltage.
            v = decoded.volts
            for field in (0x1A50, 0x1A54):
                if h.get(OBJ + field) == 1:
                    v = single(v / 10)
            offset = single(max(-9.99, min(9.99, offset - v)))
            word = int(offset * 32767 / 10 / h.f(0x1830) + 32768 + single(0.1))
            expected.extend(struct.pack("<BH", 2, word))

    site = 0x73812F if h.auxiliary else 0x735077
    h.em.hook_add(UC_HOOK_CODE, point, begin=site, end=site)
    h.replay(plan, internal=False)
    assert seen == n + 3 and h.cursor == len(h.rx) and not h.halted
    assert h.get(OBJ + 0x1340) == n and h.get(CURRENT) == h.get(TIME) == 0
    assert [ms for _, ms in h.waits].count(2) >= 3
    return expected.hex()


def verify(exe):
    forbid_serial()
    menu(ClockHost(exe))
    print("2 ms primary:", compare(ClockHost(exe), 2000, 4))
    clipped = compare(ClockHost(exe), 100000, 4, stress=True)
    assert compare(PairedClock(exe), 100000, 4, stress=True) == clipped
    print("Primary and paired clamp:", clipped)
    for us, code in ((10000, 4), (10000, 10), (100000, 11), (200000, 12)):
        a = compare(ClockHost(exe), us, code)
        assert compare(PairedClock(exe), us, code) == a
        print(f"{us} us, range {code}: {a}, primary and paired matched")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
