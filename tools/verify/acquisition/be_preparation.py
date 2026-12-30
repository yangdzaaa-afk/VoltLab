"""Two-stage BE native request, handoff and background audit without serial I/O."""

import argparse
import struct
from pathlib import Path

from voltlab.acquisition.checks import be_history, electrolysis
from voltlab.acquisition.decoders.adc import single

from .be_history import History
from .daily_native import forbid_serial


class DualStage(History):
    def settings_boundary(self):
        super().settings_boundary()
        self.floats({0x1638: self.pre_mv / 1000})

    def compare_stages(self, mv, pre_mv, dt, automatic, ratio, pre_ms):
        self.pre_mv = pre_mv
        self.pre, self.interval, self.sign, self.capacity = (
            pre_ms / 1000,
            dt,
            -1 if pre_mv < 0 else 1,
            2000,
        )
        self.timing = be_history.clock(dt, automatic=automatic)
        self.main_count = self.planned = 13
        self.pre_count = be_history.pre_count(self.pre)
        self.threshold, self.measured, self.ratios, self.accesses = 0, None, [], set()
        ratio = single(ratio)
        self.em.mem_write(0xD915E8, struct.pack("<f", ratio))
        main = electrolysis.continuous(mv, round(dt * 1000), 13, automatic=automatic, ratio=ratio)
        pre = electrolysis.preparation(main, pre_mv, pre_ms, ratio)
        self.replay(main, zero=0.0017, gain=0.993, internal=False)
        self.compare()
        assert self.measured is not None and not self.accesses and self.pre_count == pre.count
        packets = (*pre.setup, (pre.request, 0), *pre.finish, (main.request, 0), *main.finish)
        tx = bytearray()
        waits = []
        for i, ((body, delay), (frame, echo)) in enumerate(zip(packets, self.records, strict=True), 1):
            assert echo == b"\x55\xaa" and frame == echo + body, (i, frame.hex(), body.hex())
            tx += frame
            if delay:
                waits.append((i, delay))
            if body[:2] == b"\x1b\x00":
                tx += b"\x1b\x1b"
                waits.extend([(i, 100)] * 3)
        assert tx == self.tx and waits == self.waits
        return self.pre_count, self.main_count


def verify(exe):
    if not __debug__:
        raise RuntimeError("核对工具依赖断言")
    forbid_serial()
    host = DualStage(exe)
    cases = [
        (5, -5, 0.2, 1, 0.5),
        (-5, 5, 0.1, 0.997, 1.2),
        (-5, -5, 0.5, 1, 0.1),
        (0, 0, 1, 1, 0.9),
        (8, 3, 0.125, 1, 1.5),
    ]
    return [
        host.compare_stages(m, v, dt, auto, ratio, round(pre * 1000))
        for auto in (False, True)
        for m, v, dt, ratio, pre in cases
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    rows = verify(parser.parse_args().exe)
    print(
        f"21.02 BE: {len(rows)} full replays, {sum(a for a, b in rows)} pre, {sum(b for a, b in rows)} main (no USB)"
    )
