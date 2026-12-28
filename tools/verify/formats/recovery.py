"""Check the short-lived CHI recovery data structure against 21.02 in memory.

No CFile, instrument handles, application startup or code from the vendor
are included in VoltLab. Only bounded numerical slices run in this tool.
"""

from pathlib import Path
import csv
import sys
import struct
import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP
from tools.verify.formats.archive import Archive


class Retrieval(Archive):
    doc = 0x3000000

    def __init__(self, exe):
        super().__init__(exe)
        image = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        em = self.em
        em.mem_map(self.doc, 0x810000)
        for addr, size in [(0x701000, 0x2000), (0x4CE000, 0x12000)]:
            em.mem_map(addr, size)
        for x, y in [
            (0x7014F2, 0x702234),
            (0x4CEE2E, 0x4CEECE),
            (0x4CF095, 0x4D1DEF),
            (0x4D2044, 0x4D20B4),
        ]:
            em.mem_write(x, image[x - 0x400000 : y - 0x400000])
        em.mem_map(0x4A4000, 0x1000)
        em.mem_map(0xE17000, 0x1000)
        em.mem_map(0xAD7000, 0x1000)
        em.mem_write(0x4A4349, image[0xA4349:0xA47B2])
        em.mem_write(0xD91724, image[0x991724:0x99172C])
        em.mem_write(0xAD7E1F, bytes.fromhex("c20800"))
        em.hook_add(UC_HOOK_CODE, self.consume, None, 0xAD7E1F, 0xAD7E1F)
        self.header_only = False

        def boundary(uc, addr, size, unused):
            if self.header_only:
                uc.emu_stop()

        em.hook_add(UC_HOOK_CODE, boundary, None, 0x4CFE2D, 0x4CFE2D)
        for addr, callback in [(0x701100, self.emit), (0x4DE610, self.consume)]:
            em.mem_write(addr, bytes.fromhex("c20400"))
            em.hook_add(UC_HOOK_CODE, callback, None, addr, addr)

    def emit(self, em, addr, size, _):
        sp = em.reg_read(UC_X86_REG_ESP)
        ret, src = struct.unpack("<II", em.mem_read(sp, 8))
        self.written.append((ret - 5, src - self.obj if src < self.bp - 0x10000 else src - self.bp))
        self.raw += em.mem_read(src, 4)

    def consume(self, em, addr, size, _):
        sp = em.reg_read(UC_X86_REG_ESP)
        ret, dst = struct.unpack("<II", em.mem_read(sp, 8))
        data = self.raw[self.pos : self.pos + 4]
        self.consumed.append((ret - 5, dst - self.doc if dst >= self.doc else dst - self.bp))
        if data:
            em.mem_write(dst, bytes(data))
        self.pos += len(data)
        em.reg_write(UC_X86_REG_EAX, len(data))

    def write(self, t, values=None):
        self.reset()
        self.set(self.bp - 0x27C, self.obj)
        for off, v in zip([0x2C, 0x104, 0x100, 0x20, 0x120, 0x110], [2026, 4, 25, 18, 19, 20]):
            self.set(self.bp - off, v)
        self.set(self.obj + 0x12F0, t)
        for off, val in (values or {}).items():
            self.set(self.obj + off, val, "f" if isinstance(val, float) else "I")
        self.raw = bytearray(struct.pack("<I", 105))
        self.written = [(0x701470, 0xD91730)]
        self.start(0x7014F2, 0x702234)
        return bytes(self.raw)

    def readheader(self, raw):
        self.reset()
        self.em.mem_write(self.doc + 0x800000, bytes(0x6000))
        self.header_only = True
        self.raw = raw
        self.pos = 4
        self.consumed = [(0x4CEDE7, 0xD91730)]
        self.set(self.bp - 0x5AC, self.doc)
        self.start(0x4CEE2E, 0x4CEECE)
        tech = struct.unpack_from("<I", raw, 28)[0]
        self.set(self.doc + 0x800868, tech)
        self.start(0x4CF095, 0x4CFE2D)
        self.header_only = False
        return self.pos

    def preferences(self, raw):
        self.reset()
        self.raw = raw
        self.consumed = []
        self.pos = 0
        self.set(self.bp - 0x40038, self.doc)
        self.start(0x4A4349, 0x4A47B2)
        assert self.pos == 520

        def enabled(address):
            return bool(struct.unpack("<I", self.em.mem_read(address, 4))[0])

        return dict(
            currentSign="cathodic" if enabled(0xD9176C) else "anodic",
            positiveLeft=enabled(0xD91770),
            positiveUp=enabled(0xD91774),
            warnOverride=enabled(0xE17878),
            retrieve=enabled(0xE17880),
            text=enabled(0xE17884),
            autoSave=enabled(0xE1787C),
        )

    def readrows(self, raw):
        self.readheader(raw)
        stride = 48000
        self.set(0xD91544, stride)
        self.set(self.doc + 0x805C90, self.x)
        self.set(self.doc + 0x805C98, self.y)
        for dst in (self.x, self.y):
            self.em.mem_write(dst, bytes(4 * stride * 2))
        self.start(0x4CFE2D, 0x4D1DEF)
        n = struct.unpack("<I", self.em.mem_read(self.doc + 0x8008D0, 4))[0]

        def arr(ad):
            return np.frombuffer(self.em.mem_read(ad, 4 * stride), "<f4").copy()

        return arr(self.x), arr(self.y), n


def cases(folder):
    from voltlab.formats import chi_archive
    from voltlab.formats import dataio

    for file in sorted(folder.glob("*.bin")):
        bin_ = chi_archive.unpack(file.read_bytes())
        name = bin_.key
        flds = {
            off: float(p)
            for off, p in zip(
                (0x15CC, 0x15D0, 0x15DC, 0x15E0, 0x15E8, 0x15EC, 0x15F0, 0x15F4, 0x15FC, 0x1604),
                bin_.p[:10],
            )
        }
        if name == "DPA":
            flds[0x1018] = 1
        traces = dataio.bundle(file)
        extra = b""
        if name == "SSF":
            extra = np.diff(np.r_[0, bin_.p[10:22]]).astype("<u4").tobytes()
        if name in chi_archive.Z:
            arr = bin_.data[:, [0, 2, 3]]
        else:
            x = np.concatenate([d[1] for n, d in traces]) if name == "SSF" else traces[0][1][1]
            arr = np.column_stack([x, bin_.data])
        yield name, flds, extra, arr, file.name, None
    rng = np.random.default_rng(6739)
    for name in sorted(chi_archive.TRIAL | {"CV", "LSV", "CA", "SCV", "DPV", "NPV", "SWV", "i-t", "CP"}):
        dual = name in {"CV", "LSV", "CA", "SCV", "DPV", "NPV", "SWV", "i-t", "CP"}
        width = 7 if name == "SWV" else 3 if dual else 2
        arr = rng.normal(0, 1e-5, (109, width))
        arr[:, 0] = np.arange(109) * 0.01
        if name == "SWV":
            arr[:, 1] = arr[:, 2] - arr[:, 3]
            arr[:, 4] = arr[:, 5] - arr[:, 6]
        flds = {0x15E8: 0.1, 0x15FC: 0.001, 0x15F4: 2.0}
        if dual:
            flds[{"i-t": 0x101C, "CP": 0x19B4}.get(name, 0x1018)] = 1
        yield name, flds, b"", arr, "constructed", "I" if name == "ECN" else None


def compare(folder, dest):
    from voltlab.formats import recovery
    from voltlab.formats.chi_archive import NUMBER

    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    ref = Retrieval(folder / "chi660e.exe")
    results = []
    for name, values, extra, arr, source, noise in cases(folder):
        raw = ref.write(NUMBER[name], values)
        assert len(raw) == 676
        arr = arr.astype("<f4")
        raw += extra + arr.tobytes()
        x, y, n = ref.readrows(raw)
        rec = recovery.unpack(raw, noise)
        assert len(rec.data) == n == len(arr), (name, n, len(arr))
        assert rec.metadata["实验时间"] == "2026-04-25 18:19:20"
        assert rec.key == name
        if name in ("CV", "LSV", "TAFEL"):
            assert np.isclose(ref.read(ref.doc - ref.obj + 0x800B04, "f"), rec.rate / 1000.0)
        assert np.array_equal(x[:n], rec.data[:, 0])
        assert np.array_equal(arr, rec.data)
        assert recovery.traces(rec)
        for col in range(1, arr.shape[1]):
            assert np.array_equal(y[(col - 1) * n : col * n], rec.data[:, col]), (name, col, n)
        for cut in range(1, arr.shape[1] * 4 + 1):
            tmp = recovery.unpack(raw[:-cut], noise)
            assert len(tmp.data) == n - 1 and np.array_equal(tmp.data, arr[:-1])
        results.append([name, source, n, arr.shape[1], n * arr.shape[1], arr.shape[1] * 4, "OK"])
    with dest.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "method",
                "data_used_for_synthetic_tmp",
                "rows",
                "columns",
                "values_checked",
                "truncated_tails",
                "comparison",
            ]
        )
        writer.writerows(results)
    print(
        len(results),
        "synthetic files from",
        len(set(r[0] for r in results)),
        "methods,",
        sum(r[4] for r in results),
        "values,",
        sum(r[5] for r in results),
        "tails",
    )
    cfg = (folder / "chi660e.cfg").read_bytes()
    assert ref.preferences(cfg) == recovery.read_preferences(cfg)
    print("supplied CFG", recovery.read_preferences(cfg))
    for j in [23, 24, 25, 26, 27, 28, 129]:
        changed = bytearray(cfg)
        changed[4 * j] ^= 1
        assert ref.preferences(changed) == recovery.read_preferences(changed)


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
