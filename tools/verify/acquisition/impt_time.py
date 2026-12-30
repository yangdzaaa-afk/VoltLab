"""Read-only Unicorn probe of vendor IMPT clocks. Does not run an EXE or open a serial port.

Execute against the owner's existing requested CHI 21.02 binary, using their
already available tools/verify code. All USB replies are in-memory synthetic.
Output is JSON; time advance is explicitly injected at half and full received
wire window, not force-set to a desired index as older SpectralHost.verify did.
"""

import hashlib
import json
import struct
import sys
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_EIP

from tools.verify.acquisition.dummy import DEFAULT_CHECK, InternalHost
from tools.verify.acquisition.ocpt_run import OBJ, X
from tools.verify.acquisition.spectral import SITES, SpectralHost
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.adc import single


def forbid_serial():
    # Stand-alone invocation only: do not monkeypatch imports in general
    # development processes. The emulator itself never calls serial APIs.
    try:
        import serial
    except ImportError:
        return

    def no_device(*args, **kwargs):
        raise AssertionError("physical serial access is forbidden")
    serial.Serial = no_device


MAX_WINDOWS = 20


class ClockProbe(SpectralHost):
    def event(self, kind, **kw):
        start = self.get(OBJ + 0x1F3C)
        self.events.append(dict(kind=kind, ticks_ms=self.ticks,
                                timer_start_ms=start,
                                elapsed_ms=self.ticks - start,
                                stored=self.get(OBJ + 0x1340), **kw))

    def settings_boundary(self):
        super().settings_boundary()
        self.floats({0x1604: self.spacing, 0x1620: self.duration})

    def output(self, em, addr, *_):
        # Do not write to the timer in either hook.
        if addr == SITES[0]:
            bp = em.reg_read(UC_X86_REG_EBP)
            self.original.append(tuple(struct.unpack("<f", em.mem_read(bp - off, 4))[0]
                                       for off in (0xC4, 0x64, 0x8C)))
            self.event("native_output", result=list(self.original[-1]))
        else:
            self.event("native_post_output")

    def _windows(self, em, address, size, data):
        super()._windows(em, address, size, data)
        if self.api[address] != b"ReadFile" or self.active is None:
            return
        base, end, half = self.active
        if self.cursor == base + (end - base) // 2 and not half:
            self.ticks += self.wire_ms // 2
            self.active = base, end, True
            self.event("half_full_window", window=len(self.frames_in))
        if self.cursor == end:
            self.ticks += self.wire_ms - self.wire_ms // 2
            self.event("complete_raw_window", window=len(self.frames_in))
            self.active = None

    def observe(self, em, addr, *args):
        InternalHost.observe(self, em, addr, *args)
        if addr != 0x7CC592 or self.frames[-1][0] != 99:
            return
        assert self.get(OBJ + 0x1B88) == sp.N and self.cursor == len(self.rx)
        if not self.get(OBJ + 0x1B94):
            if len(self.frames_in) == getattr(self, "window_budget", MAX_WINDOWS):
                self.halted = "probe window budget"
                em.emu_stop()
                return
            assert self.get(OBJ + 0x1B9C) == 2
            self.frames_in.append(self.synthesize(len(self.frames_in)))
            self.event("pilot_request", window=len(self.frames_in))
            self.rx += self.frames_in[-1][:8]
        else:
            assert self.get(OBJ + 0x1B9C) == 63
            assert self.get(OBJ + 0x136C) > 0
            raw = self.frames_in[-1][8:]
            self.event("full_window_request", window=len(self.frames_in))
            self.active = self.cursor, self.cursor + len(raw), False
            self.rx += raw

    def measure(self, spacing, duration, wire_ms, *, internal=True, amplitude_mv=5):
        self.spacing, self.duration, self.wire_ms = spacing, duration, wire_ms
        self.events, self.frames_in, self.original = [], [], []
        self.active = None
        self.voltage = dict(zero=single(0.008), gain=single(0.994))
        self.em.mem_write(0xD915E8, struct.pack("<f", 1.0))
        plan = sp.Check("IMPT", 2000, 10, 0, True, amplitude_mv=amplitude_mv)
        current = dict(zero=single(0.007), gain=single(0.993))
        self.spec = plan.channel(current, self.voltage)
        error = None
        try:
            self.replay(plan, check=DEFAULT_CHECK, internal=internal, **current)
        except Exception as exc:
            error = str(exc)
        count = self.get(OBJ + 0x1340)
        output = dict(spacing_s=spacing, duration_s=duration, wire_delay_ms=wire_ms,
                      internal=internal, launched=len(self.frames_in), stored=count,
                      complete_rx=self.cursor == len(self.rx), halted=self.halted, error=error,
                      native_eip=hex(self.em.reg_read(UC_X86_REG_EIP)),
                      x=self.series(X, count) if 0 <= count <= MAX_WINDOWS else [],
                      events=self.events,
                      terminal_slots=[slot for slot, _ in self.frames[-17:]],
                      requests=[slot for slot, _ in self.frames])
        return output


class RecordProbe(ClockProbe):
    """Replay actual short and full replies at recorded monotonic decision times."""

    def synthesize(self, i):
        return self.inputs[i]

    def event(self, kind, **kw):
        if kind == "complete_raw_window":
            if self.initial is None:
                self.initial = self.get(OBJ + 0x1F3C)
            # The next native tick call increments the counter once. Keep
            # the origin fixed even after the original adjusts its own clock.
            self.ticks = self.initial + self.decisions[len(self.frames_in) - 1] - 1
        super().event(kind, **kw)

    def compare(self, path):
        from tools.verify.acquisition.dummy import Y
        from voltlab.acquisition import external_impedance
        from voltlab.workflow import sessions

        items, _, state = sessions.load(path, single_input=True)
        name = items[0][0]
        md = name.metadata
        plan = external_impedance.resolve(md["检查设置"])
        if state != "complete" or not isinstance(plan, sp.Timed):
            raise ValueError("需要完整的 IMPT 定时采集记录")
        timed = md["定时窗核查"]
        self.initial = None
        self.window_budget = len(timed)
        stored = iter(name.frames)
        self.inputs = [next(stored) if e["stored"] else bytes.fromhex(e["raw_hex"]) for e in timed]
        self.decisions = [e["decision_ms"] for e in timed]
        self.spacing, self.duration, self.wire_ms = plan.spacing_ms / 1000, plan.duration_ms / 1000, 0
        self.events, self.frames_in, self.original = [], [], []
        self.active = None
        current = dict(zero=md["ADC 零点 / V"], gain=md["ADC 增益"])
        self.voltage = dict(zero=md["第二通道零点 / V"], gain=md["第二通道增益"])
        self.em.mem_write(0xD915E8, struct.pack("<f", md["设备参考系数"]))
        self.spec = plan.channel(current, self.voltage, external=True)
        self.replay(plan, check=md["启动检查"]["raw"].to_bytes(4, "little"), internal=False, **current)
        assert not self.halted and self.cursor == len(self.rx)
        assert self.frames_in == self.inputs and len(self.original) == len(timed)
        n = len(name.frames)
        assert self.get(OBJ + 0x1340) == n
        assert self.series(X, n) == tuple(e["native_seconds"] for e in timed if e["stored"])
        assert self.series(Y, n) == tuple(items[1][1][2])
        for j, (raw, point) in enumerate(zip(self.inputs, self.original, strict=True), 1):
            data, _ = self.spec.sample(raw, j)
            assert (*data.values, data.auxiliary[14]) == point
        return dict(windows=len(timed), stored=n, logical=self.series(X, n))


def main():
    forbid_serial()
    path = Path(sys.argv[1])
    if len(sys.argv) == 4 and sys.argv[2] == "--record":
        if not __debug__:
            raise SystemExit("原厂回放不能关闭断言")
        print(json.dumps(RecordProbe(path).compare(Path(sys.argv[3]))))
        return
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    probes = []
    # All settings within UI min interval 1 s and duration >= interval.
    # 2.1 s wire delay deliberately exceeds the 1 s request and falls
    # inside several deadlines. Short transfer is a distinct input case.
    cases = ((1, 5, 2100), (3, 5, 2100), (4, 9, 2100),
             (1, 2, 2100), (1, 2.5, 2100), (1, 5, 300), (3, 5, 300),
             (1, 5.1, 300), (1, 5.5, 300), (1, 1, 183), (1.25, 4, 300), (3, 3, 2100))
    host = ClockProbe(path)
    for interval, duration, wire in cases:
        result = host.measure(interval, duration, wire)
        probes.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
    # This run is also emulator-only, validating selector and time semantics;
    # does not imply physical external routing or actual impedance accuracy.
    result = host.measure(1, 5, 2100, internal=False)
    probes.append(result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    print(json.dumps(dict(vendor_sha256=digest, source="Unicorn synthetic clock/bytes only",
                          cases=len(probes), errors=sum(bool(p["error"] or p["halted"]) for p in probes))),
          flush=True)


if __name__ == "__main__":
    main()
