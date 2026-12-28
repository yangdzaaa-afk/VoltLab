"""Offline CHI 21.02 method dispatch and isolated send-site cross-checks.

Stop before entering each acquisition routine. Enumerate literal send sites by
linear disassembly and exercise ONLY push, load this, call with artificial state.
Neither reachability nor ordering of those sites is inferred from enumeration.
"""

import argparse
import csv
import re
import struct
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_32, Cs
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EIP

from tools.verify.acquisition.transport import OBJ, SEND, STACK, NativeTransport
from voltlab.acquisition.requests import SITES, check_method_slot, inspect_request
from voltlab.formats.chi_archive import NUMBER


class Routes(NativeTransport):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x7075D9, 0x7084C7)
        self.load(0x708CF0, 0x708DA4)
        self.load(0x70D2D0, 0x70D315)
        self.load(0xC08398, 0xC083A8)
        self.cs = Cs(CS_ARCH_X86, CS_MODE_32)
        self.sites = {}
        for x, _, op, operand in self.instructions(0x7075E6, 0x708300):
            if op == "call" and operand.startswith("0x7") and not operand.startswith("0x70"):
                self.sites[x] = int(operand, 16)
                self.em.hook_add(UC_HOOK_CODE, self.arrive, begin=x, end=x)

    def instructions(self, start, end):
        return self.cs.disasm_lite(
            self.pe.get_data(start - self.pe.OPTIONAL_HEADER.ImageBase, end - start), start
        )

    def arrive(self, em, address, *_):
        self.site = address
        em.reg_write(UC_X86_REG_EIP, 0x7084C7)

    def dispatch(self, method, fields):
        self.reset()
        self.site = None
        bp = STACK - 0x2000
        self.em.mem_write(bp - 0x500, bytes(0x520))
        self.put(bp - 0x27C, OBJ)
        self.put(bp - 0x3D0, NUMBER[method])
        self.put(OBJ + 0x12F0, NUMBER[method])
        self.em.mem_write(OBJ + 0x1890, struct.pack("<f", 0.0001))
        self.em.mem_write(OBJ + 0x15F0, struct.pack("<f", 2.0))
        for offset, value in fields.items():
            self.put(OBJ + offset, value)
        self.run(0x7075D9, end=0x7084C7)
        assert self.site and not self.tx
        return self.sites[self.site]

    def sites_in(self, entry):
        prev = []
        for addr, length, op, operand in self.instructions(entry, entry + 0x18000):
            if op == "ret":
                return
            if op == "call" and operand == hex(SEND):
                first, second = prev
                match = re.fullmatch(r"ecx, dword ptr \[ebp - (0x[0-9a-f]+)\]", second[2])
                assert first[1] == "push" and second[1] == "mov" and match
                yield first[0], addr, addr + length, int(match[1], 16), int(first[2], 0)
            prev = prev[-1:] + [(addr, op, operand)]
        raise AssertionError("预期的主机程序出口未找到")

    def exercise(self, method, site):
        start, addr, end, local, slot = site
        self.load(start, end)
        for branch in (0, 1):
            self.reset(b"\x55\xaa")
            self.put(STACK - 0x2000 - local, OBJ)
            self.put(OBJ + 0x12F0, NUMBER[method])
            self.put(OBJ + 0xF14, branch)
            self.put(OBJ + 0xF88, branch)
            for offset in range(0x19DC, 0x1D00, 4):
                self.put(OBJ + offset, (offset * 193 + branch) & 0xFFFF)
            self.run(start, end=end)
            request = inspect_request(bytes(self.tx), self.rx)
            assert self.cursor == 2 and slot == request.slot and self.get(OBJ + 0x19A4) == 1
            check_method_slot(method, request)
        return len(request.words)


variants = (
    {},
    {0x1018: 1},
    {0x1024: 1},
    {0x1028: 1},
    {0x101C: 1},
    {0x19B4: 1},
    {0x1008: 1},
    {0x1368: 1},
    {0x1368: 1, 0x1398: 99},
    {0x1368: 2},
    {0x1304: 2},
    {0x1050: 1, 0x1018: 1},
)


def verify(native):
    assert set(SITES) == set(NUMBER)
    routes = []
    sites = []
    for method, number in NUMBER.items():
        entries = {}
        for variant, fields in enumerate(variants):
            entry = native.dispatch(method, fields)
            routes.append(
                (
                    method,
                    number,
                    variant,
                    " ".join(f"{k:X}={v}" for k, v in fields.items()),
                    hex(native.site),
                    hex(entry),
                )
            )
            entries[entry] = None
        if method == "BE":
            assert list(entries) == [0x759E00]
            # Both BE branches call the same secondary routine.
            for addr in (0x75A109, 0x75A790):
                assert next(native.instructions(addr, addr + 5))[2:] == ("call", "0x75a7a0")
            entries[0x75A7A0] = 0x759E00
        slots = set()
        for entry, parent in entries.items():
            for site in native.sites_in(entry):
                size = native.exercise(method, site)
                slots.add(site[-1])
                sites.append((method, hex(parent or entry), hex(entry), hex(site[1]), site[-1], size))
        assert slots == set(SITES[method]), (method, slots)
    return routes, sites


def main():
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="核对方法分派及隔离的主机调用位置，不访问仪器")
    parser.add_argument("exe", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    routes, sites = verify(Routes(args.exe))
    args.folder.mkdir(parents=True, exist_ok=True)
    for name, header, rows in (
        ("routes", "method method_id variant overrides_hex dispatch_va entry_va", routes),
        ("sites", "method entry_va routine_va isolated_call_va slot words", sites),
    ):
        with (args.folder / (name + ".csv")).open("x", encoding="utf-8-sig", newline="") as fp:
            csv.writer(fp).writerows([header.split(), *rows])
    print(
        f"方法 {len(NUMBER)}，分派 {len(routes)} 组，入口 {len(set(r[-1] for r in routes))} 处，独立调用位置 {len(set(r[3] for r in sites))} 处，按方法和两组对象字段核查 {len(sites) * 2} 次。"
    )


if __name__ == "__main__":
    main()
