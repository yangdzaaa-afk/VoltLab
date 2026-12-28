"""In-memory component, direction, range and ADC differential checks."""

import csv
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE

from tools.verify.acquisition.adc import Numerical
from voltlab.acquisition.decoders.adc import Receiver
from voltlab.acquisition.decoders.pulse_adc import WIDTH, Pulse
from voltlab.formats.chi_archive import NUMBER

SITES = {
    "DPV": (0x1C, [(0x726338, 0x7267C8)]),
    "NPV": (0x1C, [(0x726338, 0x7267C8)]),
    "SWV": (0x30, [(0x72A3A7, 0x72A7AF)]),
    "DNPV": (0x28, [(0x74F0D1, 0x74F2A1), (0x74F2F0, 0x74F3A2)]),
    "HMV": (0x28, [(0x731A5E, 0x731B6D)]),
    "DPA": (0x74, [(0x73B171, 0x73B343)]),
    "DDPA": (0xAC, [(0x73FD52, 0x740022), (0x740469, 0x74057F)]),
    "TPA": (0x88, [(0x742912, 0x7429B0), (0x742BB1, 0x742C5B)]),
    "ACV": (0x6C, [(0x72D005, 0x72D21E), (0x72D7BA, 0x72D85F)]),
    "FTACV": (0x68, [(0x72E891, 0x72E9D1)]),
    "STEP": (0x6C, [(0x74D864, 0x74DA57)]),
    "IPAD": (0x50, [(0x746FBE, 0x747219)]),
    "BE": (0x54, [(0x75A9AF, 0x75AB05)]),
}
SITES["SHACV"] = SITES["ACV"]
ALERTS = {
    0x726522: 0x72658F,
    0x726712: 0x72677F,
    0x72A69E: 0x72A70B,
    0x74F332: 0x74F3A2,
    0x73B269: 0x73B2D9,
    0x7404FD: 0x74057F,
    0x742BD9: 0x742C5B,
    0x72E922: 0x72E9AE,
    0x74D9A7: 0x74DA14,
    0x74703C: 0x7470A1,
    0x747139: 0x7471A6,
}


class PulseCheck(Numerical):
    def __init__(self, exe):
        super().__init__(exe)
        im = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        em = self.em
        pages = {start for start, _, _ in em.mem_regions()}

        def copy(x, y):
            for page in range(x & ~4095, y, 4096):
                if page not in pages:
                    if not any(i <= page <= j for i, j, _ in em.mem_regions()):
                        em.mem_map(page, 4096)
                    pages.add(page)
            em.mem_write(x, im[x - 0x400000 : y - 0x400000])

        for off, ranges in SITES.values():
            for x, y in ranges:
                for ad, resume in sorted(ALERTS.items()):
                    if x < ad < y:
                        copy(x, ad)
                        x = resume
                if x < y:
                    copy(x, y)
                em.mem_write(y, b"\x90")
        for x, y in [(0x72ABE4, 0x72AC14), (0x431870, 0x4318ED)]:
            copy(x, y)
        for ad, resume in ALERTS.items():
            em.mem_write(ad, b"\x90")
            em.hook_add(UC_HOOK_CODE, self.alert, resume, ad, ad)
        em.mem_map(0x45C000, 4096)
        em.mem_write(0x45C300, bytes.fromhex("d9442404d9fac3"))  # sqrt(float)

    def run(self, spec, raw, charge=0.0):
        self.reset()
        k = spec.method
        local, slices = SITES[k]
        self.set(self.bp - local, self.obj)
        self.raw = raw
        self.pos = 0
        self.over = None if k in ("ACV", "SHACV", "BE") else False
        self.set(self.obj + 0x197C, self.x)
        self.set(self.obj + 0x1980, self.y)
        self.set(self.obj + 0x12F0, NUMBER[k])
        self.set(self.obj + 0x1348, 120)
        self.set(self.obj + 0x1B94, spec.mode)
        self.set(self.obj + 0x1C08, spec.cycles or 0)
        self.set(self.obj + 0x1358, 3 if spec.special_range else 0)
        self.set(self.obj + 0xF18, int(spec.positive == "cathodic"))
        self.set(self.obj + 0xFF0, int(k == "BE" and spec.fixed_code is None))
        self.set(self.obj + 0x1A3C, spec.fixed_code or 0)
        self.set(self.obj + 0x1B78, int(spec.divider))
        for addr, val in [
            (0x18A0, spec.full_scale),
            (0x18A8, spec.overflow_at),
            (0x1820, spec.adc_zero),
            (0x1828, spec.adc_gain),
            (0x1E5C, spec.sensitivity or 0),
            (0x1E3C, spec.divider),
            (0x15FC, spec.interval),
            (0x1814, charge or 0.0),
            (0x1628, spec.pulse or 0),
        ]:
            self.set(self.obj + addr, val, "f")
        if k == "DNPV":
            self.set(self.bp - 0x14, spec.divider, "f")
        if k == "BE":
            self.set(self.bp - 0x2C, spec.interval, "f")
        divisors = {"DPA": [0x2C, 0x44], "DDPA": [0x48, 0x70, 0x34, 0x24], "TPA": [0x48]}
        for off, val in zip(divisors.get(k, []), spec.divisors, strict=True):
            self.set(self.bp - off, val, "f")
        for x, y in slices:
            self.start(x, y)
        assert self.pos == len(raw)
        if k == "HMV":
            self.over = bool(self.read(self.bp - 8 - self.obj, "I"))
        offsets = {
            "DPA": [0x24, 0x50, 0x34],
            "DDPA": [0x88, 0x50, 0x3C, 0x78],
            "TPA": [0x28],
            "STEP": [4],
            "BE": [0x28],
        }
        if k in offsets:
            values = tuple(self.read(self.bp - off - self.obj, "f") for off in offsets[k])
        else:
            values = tuple(self.read(self.y + 160 * j - self.obj, "f") for j in range(len(spec.labels)))
        q = self.read(0x1814, "f") if spec.charge else None
        return values, self.over, q, self.read(0x1E5C, "f")


def cases():
    rng = np.random.default_rng(21221)
    for k, modes in WIDTH.items():
        for m, widths in modes.items():
            for n in range(4):
                cap = (10.0, 2.5)[n % 2]
                forward = n < 2 or k == "FTACV"
                div = {1: 1, 2: 1, 3: 186, 4: 64019, 5: 14_095_627}[max(widths)]
                ds = []
                cycles = None
                if k in ("DPA", "DDPA", "TPA"):
                    ds = [1_662_001 + 7127 * j for j in range(len(widths))]
                    div = 1
                if k in ("ACV", "SHACV"):
                    div = 30_101
                    cycles = 256
                spec = Pulse(
                    k,
                    m,
                    41,
                    cap,
                    0.004621,
                    1.0035,
                    cap * 0.98,
                    0.0103,
                    "cathodic" if forward else "anodic",
                    None if k == "BE" else (1e-4, 1e-6)[n % 2],
                    div,
                    (-0.055 if n % 2 else 0.05) if k == "DPV" else None,
                    ds,
                    cycles,
                    special_range=(k == "BE" and n in (1, 2)),
                    fixed_code=(3 if k == "BE" and n >= 2 else None),
                )
                words = []
                for i in range(spec.length):
                    raw = bytearray()
                    for j, w in enumerate(spec.widths):
                        if w == 1:
                            raw += bytes([i % 13 if k == "BE" else i % 2])
                            continue
                        mult = ds[j] if ds else div
                        if k == "IPAD" and j < 2:
                            mult = 1
                        if k in ("ACV", "SHACV"):
                            mult = div * (cycles >> 2) if j < 4 else 1
                        q = (
                            [0, 65535, 32768, 32111, 655, 64881, 64700][(i + j) % 7] * mult
                            if i < 7
                            else int(rng.integers(0, 65536 * mult))
                        )
                        raw += q.to_bytes(w, "little")
                    words.append(bytes(raw))
                yield spec, words


def compare(exe, dest):
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    em = PulseCheck(exe)
    rows = []
    for spec, words in cases():
        r = Receiver(spec)
        points = []
        payload = b"".join(words)
        for i in range(0, len(payload), 7):
            points.extend(r.feed(payload[i : i + 7]))
        q = 0.0
        assert r.close() == "payload" and r.count == spec.length
        for j, (packet, p) in enumerate(zip(words, points, strict=True)):
            ref = em.run(spec, packet, q)
            got = p.values, p.overflow, p.charge, p.sensitivity
            assert ref == got, (spec, j, ref, got)
            q = p.charge
        rows.append(
            [
                spec.method,
                spec.mode,
                spec.positive,
                spec.pulse,
                spec.divider,
                spec.fixed_code,
                spec.special_range,
                spec.size,
                len(points),
                len(points) * len(spec.labels),
                r.overflows if points[0].overflow is not None else None,
                q,
                "OK",
            ]
        )
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "method",
                "mode",
                "positive",
                "pulse",
                "divider",
                "range_code",
                "special",
                "point_bytes",
                "points",
                "outputs",
                "overflows",
                "final_Q",
                "compared",
            ]
        )
        w.writerows(rows)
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
