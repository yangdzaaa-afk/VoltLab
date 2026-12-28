"""Reproducible, read-only inventory for the supplied CHI660E 21.02 x86 binary.
Usage: python -m tools.inspect_chi path-to-exe output-directory
Requires pefile and capstone. Does not load or invoke the target."""

import csv
import hashlib
import re
import struct
import sys
from pathlib import Path

import capstone
import pefile

EXPECTED = "c128f682777ce316b3fa6038d0e9f0d9e0781107d0a988235e11a2c6084b81d4"


def inspect(file, dest):
    if hashlib.sha256(file.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError("版本不匹配，拒绝套用固定地址")
    pe = pefile.PE(str(file), fast_load=True)
    pe.parse_data_directories(directories=[1, 2])
    a = pe.get_memory_mapped_image()
    b = pe.OPTIONAL_HEADER.ImageBase

    def u32(va):
        return struct.unpack_from("<I", a, va - b)[0]

    def wide(va):
        return a[va - b : va - b + 120].decode("utf-16le", "replace").split("\0")[0]

    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)

    def instructions(x, y):
        return cs.disasm_lite(a[x - b : y - b], x)

    def export(name, header, rows):
        with (dest / name).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)
        print(name, len(rows))

    cmd = {}
    for group in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if group.id != 6:
            continue
        for block in group.directory.entries:
            q = block.directory.entries[0].data.struct.OffsetToData
            for i in range(16):
                n = struct.unpack_from("<H", a, q)[0]
                q += 2
                if n:
                    cmd[(block.id - 1) * 16 + i] = a[q : q + 2 * n].decode("utf-16le", "replace")
                q += n * 2
    rows = []
    for match in re.finditer(re.escape(struct.pack("<II", 0x111, 0)), a):
        q = match.start()
        if q + 24 > len(a):
            continue
        _, _, id1, id2, sig, handler = struct.unpack_from("<6I", a, q)
        if id1 >= 0x8000 and id1 == id2 and sig == 0x39 and b + 4096 <= handler < 0xBF0000:
            label = cmd.get(id1, "").split("\n")
            rows.append([hex(id1), label[-1], label[0], hex(handler), hex(q + b)])
    assert any(r[0] == "0x8019" and r[3] == "0x4e57f0" for r in rows)
    export("commands.csv", ["命令 ID", "名称", "说明", "处理入口 VA", "消息表位置 VA"], rows)
    # 0x8047 routes through a byte-index table followed by a jump table.
    # Each destination pushes a help topic. Leave generic cases visible.
    from voltlab.formats.chi_archive import NUMBER

    topics = []
    for method, number in sorted(NUMBER.items(), key=lambda item: item[1]):
        index = a[0x54556C - b + number]
        destination = u32(0x545528 + 4 * index)
        _, _, opcode, literal = next(instructions(destination, destination + 5))
        if opcode != "push" or not literal.startswith("0x"):
            raise ValueError("无法识别方程帮助入口")
        target = int(literal, 16)
        topics.append(
            (method, number, hex(destination), hex(target), "总目录" if target == 0x18047 else "专题")
        )
    export("equation_topics.csv", ["方法", "方法编号", "分支 VA", "帮助主题 ID", "范围"], topics)

    methods = {}
    for addr, sz, ins, op in instructions(0x82BD90, 0x82C70E):
        if ins == "push" and op.startswith("0xc"):
            name = wide(int(op, 16))
        if ins == "mov" and "+ 8]," in op:
            code = int(op.split(", ")[1], 0)
            methods.setdefault(code, []).append(name)
    labels = {}
    for addr, sz, ins, op in instructions(0x470524, 0x470F9F):
        if ins == "push" and op.startswith("0xc"):
            title = wide(int(op, 16))
        if ins == "mov" and "+ 0x1c0]," in op:
            labels.setdefault(int(op.split(", ")[1], 0), []).append(title)
    table = [
        [i, " / ".join(methods.get(i, [])), hex(u32(0x708CF0 + i * 4)), " / ".join(labels.get(i, []))]
        for i in range(45)
    ]
    assert table[0][1] == "cv" and table[1][1].startswith("lsv")
    export(
        "methods.csv",
        ["内部编号", "宏词及别名（不代表硬件支持）", "分派分支 VA", "文件方法名匹配"],
        table,
    )
    ranges = [
        (0x4EF4D0, 0x4F9DFE),
        (0x4E5960, 0x4E95A0),
        (0x701140, 0x7084C7),
        (0x713C90, 0x717488),
        (0x733830, 0x7354C0),
        (0x4CB390, 0x4CD1E0),
    ]
    calls = []
    for start, end in ranges:
        for va, size, ins, op in instructions(start, end):
            if ins == "call" and op.startswith("0x"):
                calls.append([hex(start), hex(va), op])
    assert ["0x4e5960", "0x4e781d", "0x701140"] in calls
    export("calls.csv", ["线性扫描起点", "直接调用位置 VA", "目标 VA（未判定可达性）"], calls)
    rows = []
    for i in range(63):
        j = a[0x7174AC - b + i]
        if j == 8:
            continue
        rows.append([i, hex(u32(0x717488 + 4 * j)), hex(u32(0x7174EC + 4 * a[0x7174F4 - b + i]))])
    export("sampling.csv", ["采样模式（非方法号）", "读取分支 VA", "换算分支 VA"], rows)


if __name__ == "__main__":
    inspect(Path(sys.argv[1]), Path(sys.argv[2]))
