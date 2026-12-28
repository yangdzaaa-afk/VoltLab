"""Reproduce OCPT host arithmetic and lifecycle with simulated I/O only."""

import argparse
import csv
import struct
from pathlib import Path
from random import Random

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.verify.acquisition.transport import HANDSHAKE, OBJ, SEND, STACK, NativeTransport
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.acquisition.ocpt import audit_cycle, timing
from voltlab.acquisition.requests import inspect_request

FRAME = STACK - 0x2000
X = OBJ + 0x4000
Y = OBJ + 0x8000
ECHO = b"\x55\xaa"


class Cycle(NativeTransport):
    def __init__(self, exe):
        super().__init__(exe)
        for start, end in (
            (0x4F3D40, 0x4F3D97),
            (0xC28338, 0xC28358),
            (0x4E704B, 0x4E7057),
            (0x4E7817, 0x4E781D),
            (0x70750E, 0x70753F),
        ):
            self.load(start, end)
        for start, end in (
            (0x7C9FA0, 0x7CA0E0),
            (0x70DCF0, 0x70DD6D),
            (0x759555, 0x759DF8),
            (0x713B60, 0x713C8B),
            (0x70CBA0, 0x70CC21),
            (0x701100, 0x701136),
            (0xC72978, 0xC7297C),
            (0xBFF144, 0xBFF148),
            (0xC14B80, 0xC14B88),
            (0xC08398, 0xC083A8),
        ):
            self.load(start, end)
        for start, end in (
            (0x758EBE, 0x759549),
            (0x74E640, 0x74E853),
            (0x725C30, 0x725CDF),
            (0xBF963C, 0xBF9640),
            (0xC1BAF8, 0xC1BB08),
            (0xC23528, 0xC235B0),
            (0xC2BA90, 0xC2BC78),
            (0xC72B14, 0xC72C18),
            (0xC72940, 0xC72950),
            (0xC083B0, 0xC083B8),
            (0xC08F70, 0xC08F78),
        ):
            self.load(start, end)
        # No conditional termination at the value-filter callback.
        self.stub(0x70C840, 1, lambda em, *_: em.reg_write(UC_X86_REG_EAX, 0))
        for addr in (
            SEND,
            HANDSHAKE,
            0x7CC592,
            0x7599F1,
            0x7595A7,
            0x759DB3,
            0x759D67,
            0x759673,
            0x759D13,
        ):
            self.em.hook_add(UC_HOOK_CODE, self.observe, begin=addr, end=addr)

    def observe(self, em, addr, *_):
        if addr == SEND:
            slot = self.get(em.reg_read(UC_X86_REG_ESP) + 4)
            self.frames.append((slot, len(self.tx)))
            self.last_rx = self.cursor
        elif addr == 0x7CC592:
            self.records.append(
                (bytes(self.tx[self.frames[-1][1] :]), self.rx[self.last_rx : self.cursor])
            )
        elif addr == HANDSHAKE:
            if len(self.frames) != self.missing:
                assert self.cursor == len(self.rx)
                self.rx += ECHO
        elif addr == 0x7595A7:
            self.start_flag = self.get(OBJ + 0x19A4)
            # Supply simulated data independently of dispatch success.
            self.rx += self.raw
        elif addr == 0x7599F1:
            # Skip status formatting, plot scaling and MFC drawing only.
            em.reg_write(UC_X86_REG_EIP, 0x759CEA)
        elif addr == 0x759D67:
            self.used = self.cursor - (len(self.rx) - len(self.raw))
        elif addr == 0x759DB3:
            self.between = len(self.tx)
            self.rx = self.rx[: self.cursor]
            self.cancel_at = None
        else:
            self.exit_at = addr

    def between_runs(self, hold):
        # Execute the selected assignment AFTER the string comparison,
        # then the global-to-stack copy and the separate request-field branch.
        for start, name in ((0x4F3D40, "cellon"), (0x4F3D6E, "celloff")):
            literal = self.get(start + 1)
            assert self.em.mem_read(literal, 2 * len(name) + 2).decode("utf-16le") == name + "\0"
        entry = 0x4F3D5A if hold else 0x4F3D88
        self.put(0xE178B8, 1 - hold)
        self.run(entry, end=entry + 10)
        self.run(0x4E704B, end=0x4E7057)
        self.run(0x4E7817, end=0x4E781D)
        from unicorn.x86_const import UC_X86_REG_ECX

        source = self.em.reg_read(UC_X86_REG_ECX)
        assert source == FRAME - 0x325C and self.get(source + 0xF68) == hold
        self.put(OBJ + 0xF68, self.get(source + 0xF68))
        self.put(FRAME - 0x27C, OBJ)
        self.put(OBJ + 0x1BA0, 1 - hold)
        self.run(0x70750E, end=0x70753F)
        assert self.get(OBJ + 0x1BA0) == hold

    def sample(self, mode, n=8, cap=32, missing=0, hold=0, dt=0.125, duration=None, cut=None):
        if not 2 <= n <= 2000 or cap not in range(2, 4001, 2) or (missing and cut is not None):
            raise ValueError("Invalid simulation fixture")
        self.reset()
        self.frames = []
        self.records = []
        self.missing = missing
        self.exit_at = 0
        self.used = None
        self.between = None
        self.put(FRAME - 0x40, OBJ)
        self.put(FRAME + 8, 0)
        self.put(OBJ + 0x1B88, n)
        self.put(OBJ + 0x1B94, mode)
        self.put(OBJ + 0x1348, cap)
        self.put(OBJ + 0x1488, 37)
        self.put(OBJ + 0x197C, X)
        self.put(OBJ + 0x1980, Y)
        self.between_runs(hold)
        self.put(OBJ + 0x12F0, 26)
        self.em.mem_write(FRAME - 0x24, struct.pack("<f", 1.0))
        spec = Channel(
            "OCPT", mode, n, 2.5, 0.003, 1.015, 2.4, dt, divider={4: 2048, 5: 100000}.get(mode, 1)
        )
        for offset, value in [
            (0x15FC, dt),
            (0x1620, duration if duration is not None else n * dt),
            (0x18A0, spec.full_scale),
            (0x1820, spec.adc_zero),
            (0x1828, spec.adc_gain),
            (0x1E3C, spec.divider),
        ]:
            self.em.mem_write(OBJ + offset, struct.pack("<f", value))
        self.raw = b"".join(
            (int((29003 + i * 13) * spec.divider) + i).to_bytes(spec.size, "little") for i in range(n + 2)
        )
        if cut is not None:
            self.raw = self.raw[:cut]
            self.cancel_at = 14 + cut
        self.run(0x759555, end=0x759DD7, limit=1500000)
        if self.halted:
            self.used = len(self.raw)
        pts = self.get(OBJ + 0x1340)

        def arr(pointer):
            return struct.unpack("<%df" % pts, self.em.mem_read(pointer, pts * 4))

        return spec, arr(X), arr(Y)

    def timing(self, dt, seconds, threshold, capacity, adc_tick, overhead, hz):
        self.reset()
        self.put(FRAME - 0x40, OBJ)
        self.put(OBJ + 0x134C, capacity)
        self.put(OBJ + 0x135C, hz)
        for offset, value in [
            (0x1604, dt),
            (0x1620, seconds),
            (0x1E48, threshold),
            (0x181C, adc_tick),
            (0x1E40, overhead),
        ]:
            self.em.mem_write(OBJ + offset, struct.pack("<f", value))
        self.run(0x758EBE, end=0x759549)
        result = struct.unpack("<f", self.em.mem_read(OBJ + 0x15FC, 4))[0]
        self.frames = []
        self.records = []
        self.missing = 0
        self.run(SEND, 26)
        return result, inspect_request(bytes(self.tx), self.rx)


def testcases():
    rng = Random(660)
    for hz in (50, 60):
        for dt in (
            1e-6,
            7.2e-6,
            8e-6,
            9e-6,
            1.1e-5,
            0.00017,
            0.0014,
            0.0099999,
            0.01,
            0.015,
            0.035,
            0.1,
            0.33,
            1.51,
            10,
            50,
            100,
            0.00065536,
            0.00786432,
            42.94967296,
        ):
            yield (dt, min(400, dt * 9), 0.0001, 1000, 0.000001, 5e-6, hz)
    for k in range(1000):
        dt = 10 ** rng.uniform(-6, 1.8)
        yield (
            dt,
            min(400, dt * rng.randint(4, 100000)),
            rng.choice([0.0001, 0.0005]),
            rng.choice([2000, 80000]),
            rng.choice([1e-6, 2.5e-6]),
            rng.choice([3e-6, 6e-6]),
            rng.choice((50, 60)),
        )


def verify_timing(native):
    for args in testcases():
        expected = timing(*args)
        dt, request = native.timing(*args)
        assert expected.interval == dt and not expected.mismatches(request), (args, expected, dt, request)
        yield (*args, dt, expected.mode, expected.count, *request.words[9:13], *request.words[21:23])


def reduced(spec, raw, cap):
    # Model the two-stage averaging and the final time-axis reconstruction.
    group = 1
    pending = 0
    total = 0.0
    values = []
    for off in range(0, len(raw) - spec.size + 1, spec.size):
        point = spec.sample(raw[off : off + spec.size], off // spec.size, 0)
        total = single(total + point.value)
        pending += 1
        if pending == group:
            values.append(single(total / group))
            total = pending = 0
            if len(values) == cap:
                values = [single((x + y) / 2) for x, y in zip(values[::2], values[1::2])]
                group *= 2
    return tuple(single(k * group * single(spec.interval)) for k in range(1, len(values) + 1)), tuple(
        values
    )


def verify_cycle(native):
    for mode in (0, 1, 2, 4, 5):
        width = max(2, mode)
        cases = [
            ("normal", {}),
            ("alternate-exit", dict(hold=1)),
            ("longer", dict(duration=1.02)),
            ("shorter", dict(duration=0.98)),
            ("compress", dict(n=19, cap=8)),
            ("clock", dict(n=100, dt=0.01, cap=256)),
            ("compress-clock", dict(n=100, dt=0.01, cap=32)),
        ]
        cases.extend(("missing-echo", dict(missing=i)) for i in range(1, 10))
        cases.extend(("cancel", dict(cut=width * 2 + i)) for i in range(width))
        for label, kwargs in cases:
            spec, x, y = native.sample(mode, **kwargs)
            audit = audit_cycle(native.records, omit_first_exit=bool(kwargs.get("hold")))
            missing = kwargs.get("missing", 0)
            assert audit.failures == ((missing,) if missing else ())
            assert native.start_flag == int(missing != 7)
            assert native.delays.count(200) == (10 if missing else 0)
            assert native.used is not None
            expected = reduced(spec, native.raw[: native.used], kwargs.get("cap", 32))
            if native.halted:
                assert label == "cancel" and width == 2 and kwargs["cut"] % width
                assert native.halted == "queue-poll-limit" and audit.missing == (8, 9)
                reason = native.halted
            else:
                assert not audit.missing and native.get(OBJ + 0x19A4) == int(missing != 9)
                assert native.tx[len(native.records[6][0]) + native.frames[6][1] : native.between] == (
                    bytes([27, 27]) if native.exit_at or label == "cancel" else b""
                )
                reason = {
                    0x759673: "time-before",
                    0x759D13: "time-after",
                    0: "cancel" if label == "cancel" else "count",
                }[native.exit_at]
            expected_used = kwargs.get("cut", spec.length * width)
            if label == "compress-clock" and mode < 2:
                expected_used += width
            assert native.used == expected_used, (label, mode, native.used, expected_used)
            assert expected == (x, y), (label, mode, x, expected)
            yield (
                mode,
                label,
                missing,
                kwargs.get("cut", ""),
                native.used,
                len(y),
                len(native.records),
                native.start_flag,
                native.get(OBJ + 0x19A4),
                reason,
                audit.complete,
            )


def main():
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="离线比对 OCPT 的计时、数据和退出，不连接设备")
    parser.add_argument("exe", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    native = Cycle(args.exe)
    times = list(verify_timing(native))
    cycles = list(verify_cycle(native))
    args.folder.mkdir(parents=True, exist_ok=True)
    for name, columns, rows in (
        (
            "timing",
            "interval duration threshold capacity adc_tick overhead hz resolved mode count reload prescale factor_lo factor_hi accum_lo accum_hi",
            times,
        ),
        (
            "cycles",
            "mode case failed_exchange cut consumed_bytes stored_points calls before_read_flag last_flag host_exit host_transcript_complete",
            cycles,
        ),
    ):
        with (args.folder / (name + ".csv")).open("x", encoding="utf-8-sig", newline="") as fp:
            csv.writer(fp).writerows([columns.split(), *rows])
    print(
        f"计时 {len(times)} 组，流程 {len(cycles)} 组，缺失回显 {sum(row[2] > 0 for row in cycles)} 组。未连接仪器。"
    )


if __name__ == "__main__":
    main()
