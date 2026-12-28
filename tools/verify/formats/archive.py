"""Check CHI v21.02 numeric file reads without opening an instrument or OS handle.

python -m tools.verify.formats.archive <CHI sample directory> <report CSV>
Only the supplied 21.02 hash is eligible. The file backend is an in-memory
buffer. Integer offsets checked here are local to this revision.
"""

import csv
import hashlib
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW

from tools.inspect_chi import EXPECTED
from voltlab.formats.chi_archive import MAGIC, NUMBER, TRIAL, Z, accumulated, unpack
from voltlab.formats.dataio import channels


def prefix(raw):
    pos = 4

    def take():
        nonlocal pos
        n = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        return n

    for j in range(17):
        n = take()
        if j == 0:
            key = raw[pos : pos + n].decode("ascii")
        pos += n
    for _ in range(2):
        count = take()
        assert count < 1000
        for j in range(count):
            n = take()
            pos += n
    return key, pos


class Archive:
    obj = 0x2000000
    x = obj + 0x10000
    y = obj + 0xD0000
    bp = obj + 0x1F0000

    def __init__(self, exe):
        source = exe.read_bytes()
        if hashlib.sha256(source).hexdigest() != EXPECTED:
            raise ValueError("仅可使用原版 CHI660E 21.02")
        pe = pefile.PE(data=source, fast_load=True)
        image = pe.get_memory_mapped_image()
        base = pe.OPTIONAL_HEADER.ImageBase
        em = self.em = Uc(UC_ARCH_X86, UC_MODE_32)
        em.mem_map(self.obj, 0x200000)
        for addr, size in [(0x467000, 0x9000), (0xBF9000, 0x27000), (0xBA3000, 0x1000)]:
            em.mem_map(addr, size)
            em.mem_write(addr, image[addr - base : addr - base + size])
        for addr in [0x466000, 0x41D000, 0x1095000, 0xD91000]:
            em.mem_map(addr, 4096)
        em.mem_write(0x1095C70, struct.pack("<I", 1))
        em.mem_write(0xD91544, struct.pack("<I", 256000))
        em.mem_write(0x41D500, bytes.fromhex("d9442404d9e1c3"))
        em.mem_write(0x466D30, bytes.fromhex("c20800"))
        em.hook_add(UC_HOOK_CODE, self.copy, None, 0x466D30, 0x466D30)

    def copy(self, em, addr, size, unused):
        esp = em.reg_read(UC_X86_REG_ESP)
        ret, dst, n = struct.unpack("<III", em.mem_read(esp, 12))
        assert 0 <= n < 1000 and self.obj <= dst < self.obj + 0x200000 - n
        if self.pos + n > len(self.raw):
            raise ValueError("Reference asks for more data than available")
        self.trace.append((self.pos, dst - self.obj, n, ret - 5))
        em.mem_write(dst, self.raw[self.pos : self.pos + n])
        self.pos += n

    def set(self, address, v, fmt="I"):
        self.em.mem_write(address, struct.pack("<" + fmt, v))

    def start(self, entry, end):
        self.em.reg_write(UC_X86_REG_ESP, self.bp - 0x2600)
        self.em.reg_write(UC_X86_REG_EBP, self.bp)
        self.em.reg_write(UC_X86_REG_FPCW, 0x37F)
        self.em.emu_start(entry, end, timeout=5000000, count=5000000)
        assert self.em.reg_read(UC_X86_REG_EIP) == end

    def reset(self):
        self.em.mem_write(self.obj, bytes(0x6000))
        self.em.mem_write(self.bp - 0x4000, bytes(0x4000))
        self.set(self.bp - 0x1728, self.obj)
        for offset, v in [(8, 1), (0x1D4, 28), (0x308, 4), (0x30C, 4), (0x5A4, self.x), (0x5A8, self.y)]:
            self.set(self.obj + offset, v)

    def header(self, raw):
        self.reset()
        self.key, start = prefix(raw)
        self.raw = raw[start:]
        self.pos = 0
        self.trace = []
        self.start(0x4676FD, 0x46A828)
        if len(self.trace) != 335 or self.pos != 1340 or not 1 < self.read(0x258) < 32768:
            raise ValueError("Outside short sample limits")
        return self.trace

    def read(self, offset, fmt="I"):
        return struct.unpack("<" + fmt, self.em.mem_read(self.obj + offset, 4))[0]

    def columns(self):
        self.set(self.obj + 0x5AC, self.obj + 0x160000)
        n = self.read(0x258)
        self.start(0x46AEA2, 0x46DDEF)

        def matrix(address):
            return np.frombuffer(self.em.mem_read(address, 4 * n * 4), "<f4").reshape(4, n).T

        return (self.pos - 1340) // (4 * n), matrix(self.x), matrix(self.y)

    def coordinates(self):
        self.start(0x46E113, 0x46F14A)
        return np.frombuffer(self.em.mem_read(self.x, 4 * self.read(0x258)), "<f4").astype(float)


def synthetic(key, p, n, mode=0, explicit=False, stored=True, channels_count=1):
    def string(s):
        b = s.encode("ascii")
        return struct.pack("<I", len(b)) + b

    label = MAGIC + string(key) + string("simulated") + bytes(17 * 4)
    ud = np.zeros(335, dtype="<u4")
    ud[[73, 91, 96, 98, 164]] = int(stored), NUMBER[key], n, n, mode
    ud[17] = int(explicit)
    ud[99:105] = [2025, 1, 1, 8, 20, 52]
    a = ud.view("<f4")
    a[185 : 185 + len(p)] = p
    a[246], a[291] = 0.04, n
    width = {"ECN": 1 + int(mode == 2), "FTACV": 2 + int(stored)}.get(key, channels_count) * (
        1 + int(explicit)
    )
    y = np.arange(n * width, dtype="<f4").reshape(n, width)
    if explicit:
        y[:, :channels_count] = np.arange(n).reshape(-1, 1) * 0.05
    return label + a.tobytes() + y.tobytes()


def check(t, title, raw, sample):
    record = unpack(raw)
    k = record.key
    tr = t.header(raw)
    p = record.p
    n = len(record.data)
    assert int(t.read(0x1C0)) == NUMBER[k] and n == t.read(0x258)
    offsets = [0x310, 0x31C, 0x320, 0x324, 0x32C, 0x330, 0x334, 0x338, 0x340, 0x348]
    assert [tr[i][1] for i in range(185, 195)] == offsets
    cols, x, y = t.columns()
    tail = len(t.raw) - t.pos
    assert tail == record.metadata.get("未参与计算的尾部 / 字节", 0)
    r = record.data
    if k in Z:
        np.testing.assert_array_equal(np.column_stack((x[:, :2], y[:, :2])), r)
    else:
        np.testing.assert_array_equal(y[:, : r.shape[1]], r)
    parts = channels(raw)
    if k not in Z:
        expected = t.coordinates() if record.axis is None else x[:, 0]
        actual = parts[0][1][1] if k != "SSF" else np.concatenate([d[1] for _, d in parts])
        delta = float(max(abs(actual - expected)))
        # The CHI coordinate buffer accumulates in float32. The exported
        # time/pulse table has decimal nominal steps instead. Report both.
        memory = actual
        if record.axis is None:
            if k == "SSF":
                memory = np.concatenate(
                    [d[1] if d[0] == "E" else accumulated(0, p[-1], len(d[1])) for _, d in parts]
                )
            elif parts[0][1][0] in ("t", "V", "C", "U"):
                memory = accumulated(0, p[8], n)
            elif k in ("SWV", "ACV", "SHACV", "DPV", "NPV", "DNPV"):
                memory = accumulated(p[0], np.sign(p[1] - p[0]) * abs(p[5]), n)
        np.testing.assert_allclose(memory, expected, atol=1e-7, rtol=1e-7, err_msg=title)
        assert delta <= max(1e-6, float(max(abs(actual))) * n * 1.2e-7), (title, delta)
    else:
        delta = 0.0
    return [
        title,
        k,
        "原文件" if sample else "构造记录",
        n,
        cols,
        tail,
        0,
        delta,
        record.metadata["坐标来源"],
    ]


def trials():
    for start, direction in [(0.5, 0), (-0.1, 1), (0.2, 0), (0.2, 1)]:
        for dv in [0.001, 0.002, 0.004, 0.005, 0.01]:
            p = [start, 0, 0.5, -0.1, 0.05, 0.004, direction, 2, dv]
            n = round(((0.5 - start if direction else start + 0.1) + 0.6) / dv)
            yield f"CV {start:+g} {direction} {dv}", synthetic("CV", p, n)
    for key in sorted(TRIAL):
        for mode in range(3) if key == "ECN" else [0]:
            for direction in [-1, 1]:
                p = [0.04, 0.04 + 0.04 * direction, 0.08, 0, 0.05, 0.004, int(direction > 0), 1, 0.004]
                if key == "FTACV":
                    p[8] *= direction
                yield f"{key} {mode} {direction}", synthetic(key, p, 10, mode)
                if key == "TPA":
                    p[5] = 0
                    yield "TPA time", synthetic(key, p, 10)
                if key == "FTACV":
                    p[7] = 2
                    yield f"FTACV return {direction}", synthetic(key, p, 20, stored=False)
                if key not in ("TPA", "FTACV"):
                    yield (
                        f"{key} explicit {mode} {direction}",
                        synthetic(key, p, 10, mode, explicit=True, channels_count=1 + int(mode == 2)),
                    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    source = Path(sys.argv[1])
    t = Archive(source / "chi660e.exe")
    rows = [check(t, f.name, f.read_bytes(), True) for f in sorted(source.glob("*.bin"))]
    print(
        len(rows), "原文件", len({r[1] for r in rows}), "方法", sum(r[3] * r[4] for r in rows), "点字段"
    )
    rows.extend(check(t, label, raw, False) for label, raw in trials())
    print(len(rows), "记录", len({r[1] for r in rows}), "方法")
    with Path(sys.argv[2]).open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "样例",
                "方法",
                "来源",
                "点数",
                "每点读取字段",
                "尾部字节",
                "数据列不符数",
                "坐标与原厂内存最大差",
                "横坐标",
            ]
        )
        w.writerows(rows)
