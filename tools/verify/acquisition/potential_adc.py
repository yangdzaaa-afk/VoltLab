"""Compare isolated CHI 21.02 timer conversions on synthetic point payloads."""

import csv
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EIP

from tools.verify.acquisition.adc import Numerical
from voltlab.acquisition.decoders.adc import Receiver
from voltlab.acquisition.decoders.potential_adc import CHANNELS, MODES, Potential

SITES = {
    "CP": (0xB8, [(0x750BE3, 0x750E6F), (0x750EC2, 0x750F72), (0x751012, 0x7510B6)]),
    "CPCR": (0x60, [(0x755957, 0x755AA4)]),
    "PSA": (0x4C, [(0x75688D, 0x756A86)]),
    "ISTEP": (0x30, [(0x754926, 0x754A7B)]),
    "ECN": (0x54, [(0x757441, 0x7574C5), (0x757532, 0x757595), (0x7575AD, 0x757624)]),
    "IU": (
        0x74,
        [
            (0x7581FE, 0x7582C2),
            (0x758306, 0x758327),
            (0x758394, 0x7583B5),
            (0x758425, 0x758451),
            (0x758475, 0x758518),
        ],
    ),
}
DISPATCH = [(0x75205C, 0x75207C), (0x755F30, 0x755F40), (0x756E70, 0x756E80), (0x754E54, 0x754E64)]
ALERTS = {0x7574C5: 0x757532, 0x758327: 0x758394, 0x7583B5: 0x758425}


class TimerCheck(Numerical):
    def __init__(self, exe):
        super().__init__(exe)
        im = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        em = self.em
        pages = {start for start, _, _ in em.mem_regions()}

        def copy(x, y):
            for page in range(x & ~4095, y, 4096):
                if page not in pages:
                    em.mem_map(page, 4096)
                    pages.add(page)
            em.mem_write(x, im[x - 0x400000 : y - 0x400000])

        for off, ranges in SITES.values():
            for x, y in ranges:
                copy(x, y)
                em.mem_write(y, b"\x90")
        for x, y in DISPATCH:
            copy(x, y)
        for ad, resume in ALERTS.items():
            em.hook_add(UC_HOOK_CODE, self.alert, resume, ad, ad)

    def run(self, s, raw, q=0.0):
        self.reset()
        k = s.method
        local, parts = SITES[s.channel if s.channel == "IU" else k]
        self.raw = raw
        self.pos = 0
        self.over = False if k == "ECN" else None
        self.flags = []
        bp, ob = self.bp, self.obj
        self.set(bp - local, ob)
        for off, val in [
            (0x1B94, s.mode),
            (0x1B78, int(s.divider)),
            (0x197C, self.x),
            (0x1980, self.y),
            (0x1348, 80),
            (0xF18, int(s.positive == "cathodic")),
            (0x1304, int(s.channel == "U")),
            (0x1358, 3 if s.special_range else 0),
        ]:
            self.set(ob + off, val)
        if s.codes:
            self.set(ob + 0x1BF4, s.codes[0])
            self.set(ob + 0x1BF0, s.codes[1])
        for off, v in [
            (0x18A0, s.full_scale),
            (0x18A4, s.second_scale),
            (0x1820, s.adc_zero),
            (0x1824, s.second_zero),
            (0x1828, s.adc_gain),
            (0x182C, s.second_gain),
            (0x1E3C, s.divider),
            (0x18A8, s.overflow_at),
            (0x1814, q),
            (0x1E5C, s.sensitivity),
        ]:
            self.set(ob + off, v or 0.0, "f")
        self.set(
            bp - {"CP": 0x68, "CPCR": 0x54, "PSA": 0x44, "ISTEP": 0x78, "ECN": 4}[k], s.amplification, "f"
        )
        if k == "ECN":
            self.set(bp - 0xC, 1)
            self.set(bp - 0x20, 1)
            self.set(bp - 0x28, s.interval, "f")
        if k == "CP":
            self.start(parts[0][0], (0x751F3E if raw[0] == 0x63 else parts[0][1]))
            if raw[0] == 0x63:
                return self.pos
            self.start(parts[1][0], parts[2 if s.current else 1][1])
        elif k == "PSA" and raw[0] == 0x63:
            self.start(parts[0][0], 0x756DFE)
            return self.pos
        elif k == "ECN":
            self.start(parts[0][0], parts[0][1] if s.channel == "IU" else parts[-2][1])
            if s.channel == "IU":
                self.start(parts[1][0], parts[-2][1])
            self.start(*parts[-1])
        else:
            self.start(*parts[0])
        assert self.pos == len(raw), (self.pos, len(raw))
        y = bp - {"CP": 0x70, "PSA": 0x48, "CPCR": 0x58}[k] if k in ("CP", "PSA", "CPCR") else self.y
        values = tuple(self.read(y + 160 * j - ob, "f") for j in range(len(s.channel)))
        return (
            values,
            self.over,
            self.read(0x1814, "f") if s.charge else None,
            self.read(0x1E5C, "f") if s.current else None,
            tuple(self.flags) if s.channel == "IU" else (),
        )

    def alert(self, em, addr, size, resume):
        self.over = True
        self.flags.append(addr)
        em.reg_write(UC_X86_REG_EIP, resume)


def cases():
    rng = np.random.default_rng(6672)
    for k, modes in MODES.items():
        for ch in CHANNELS.get(k, ("E",)):
            for m in modes:
                for j in range(4):
                    span = 10.0 if j % 2 else 2.5
                    div = {1: 1, 2: 1, 3: 233, 4: 60001, 5: 14661819}[m]
                    s = Potential(
                        k,
                        m,
                        36,
                        span,
                        0.013,
                        1.002,
                        0.0134,
                        ch,
                        div,
                        1 if ch == "I" or k == "ISTEP" else (1, 10, 100, 1000 if k == "ECN" else 1)[j],
                        ("anodic" if j % 2 else "cathodic") if "I" in ch else None,
                        span * 0.88 if k == "ECN" else None,
                        1e-6 if k == "ECN" and "I" in ch else None,
                        (0, 6) if k == "CP" and ch == "I" else (),
                        j > 1 and ch == "I" and k == "CP",
                        (10.0 if span == 2.5 else 2.5) if ch == "IU" else None,
                        0.0021 if ch == "IU" else None,
                        1.063 if ch == "IU" else None,
                    )
                    words = []
                    for i in range(s.length):
                        raw = bytearray()
                        if k in ("CP", "PSA"):
                            raw.append(i % 2 + 2 * (ch == "I"))
                            if m == 1:
                                raw.append(199)
                        for u in range(len(ch)):
                            v = (
                                [0, 65535, 32768, 30111, 64700][(i + u) % 5] * div
                                if i < 5
                                else int(rng.integers(0, 65536 * div))
                            )
                            raw += v.to_bytes(max(m, 2), "little")
                        words.append(bytes(raw))
                    yield s, words


def compare(exe, dest):
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    em = TimerCheck(exe)
    rows = []
    for s, words in cases():
        r = Receiver(s)
        packets = []
        payload = b"".join(words)
        for i in range(0, len(payload), 11):
            packets.extend(r.feed(payload[i : i + 11]))
        assert r.close() == "payload" and r.count == s.length
        q = 0.0
        for j, (raw, p) in enumerate(zip(words, packets, strict=True)):
            got = (
                p.values,
                p.overflow,
                p.charge,
                p.sensitivity,
                tuple(ad for ad, over in zip((0x758327, 0x7583B5), p.auxiliary[1:]) if over)
                if s.channel == "IU"
                else (),
            )
            ref = em.run(s, raw, q)
            assert got == ref, (s, j, ref, got)
            q = p.charge
        if s.method in ("CP", "PSA"):
            assert em.run(s, b"\x63") == 1
        rows.append(
            [
                s.method,
                s.mode,
                s.channel,
                s.positive,
                s.divider,
                s.amplification,
                s.special_range,
                s.size,
                r.count,
                r.count * len(s.channel),
                r.overflows if s.method == "ECN" else None,
                q,
                "OK",
            ]
        )
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        cw = csv.writer(f)
        cw.writerow(
            [
                "method",
                "mode",
                "channel",
                "positive",
                "divider",
                "amp",
                "special",
                "bytes",
                "points",
                "outputs",
                "overflows",
                "final_Q",
                "compared",
            ]
        )
        cw.writerows(rows)
    print(
        len(rows),
        "conditions",
        sum(r[8] for r in rows),
        "frames",
        sum(r[9] for r in rows),
        "values",
        sum(r[10] or 0 for r in rows),
        "overflow flags",
    )


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
