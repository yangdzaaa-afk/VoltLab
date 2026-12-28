"""Cross-check the saved COM and speed fields of the CHI660E 21.02 CFG prefix.

The three isolated x86 fragments use memory-backed file operations. No native
executable is launched, and no code that opens or configures a device is mapped.
"""

import argparse
import hashlib
import struct
from pathlib import Path

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.inspect_chi import EXPECTED
from voltlab.formats.serial_settings import PORT, PREFIX, SPEED, fields

PORT_VAR, SPEED_VAR = 0xD918B8, 0xE17CC0
CELL_VAR, CELL = 0xE178B8, 0xD8
LOAD = (0x4A4349, 0x4A4A06)
SAVE = (0x4A51C5, 0x4A5813)
SELECT_SPEED = (0x434A41, 0x434A5D)
READ, WRITE = 0xAD7E1F, 0xAD7E61


def verify(exe, prefix):
    port, flag = fields(prefix)
    raw = Path(exe).read_bytes()
    if hashlib.sha256(raw).hexdigest() != EXPECTED:
        raise ValueError("仅支持核对过的 CHI660E 21.02 文件")
    pe = pefile.PE(data=raw, fast_load=True)
    base = pe.OPTIONAL_HEADER.ImageBase
    cpu = Uc(UC_ARCH_X86, UC_MODE_32)
    for page in (0x434000, 0x4A4000, 0x4A5000, 0xAD7000, 0xD91000, 0xE17000):
        cpu.mem_map(page, 4096)
    for start, end in (LOAD, SAVE, SELECT_SPEED):
        cpu.mem_write(start, pe.get_data(start - base, end - start))
    cpu.mem_write(0xD91724, pe.get_data(0xD91724 - base, 8))
    frame, obj = 0x2100000, 0x3000000
    cpu.mem_map(frame - 0x100000, 0x101000)
    cpu.mem_map(obj + 0x800000, 4096)
    source = memoryview(prefix)[:PREFIX]
    saved = bytearray()
    positions = {READ: {}, WRITE: {}}
    pos = 0

    def transfer(em, address, size, data):
        nonlocal pos
        sp = em.reg_read(UC_X86_REG_ESP)
        _, dest, length = struct.unpack("<III", em.mem_read(sp, 12))
        if length != 4 or pos + length > PREFIX:
            raise RuntimeError("配置读写边界不匹配")
        if dest in (PORT_VAR, SPEED_VAR, CELL_VAR):
            positions[address][dest] = pos
        if address == READ:
            em.mem_write(dest, bytes(source[pos : pos + length]))
        else:
            saved.extend(em.mem_read(dest, length))
        pos += length

    for address in (READ, WRITE):
        cpu.mem_write(address, b"\xc2\x08\x00")  # return, popping the two file arguments
        cpu.hook_add(UC_HOOK_CODE, transfer, begin=address, end=address)

    for start, end in (LOAD, SAVE, SELECT_SPEED):
        pos = 0
        cpu.reg_write(UC_X86_REG_EBP, frame)
        cpu.reg_write(UC_X86_REG_ESP, frame - 0x90000)
        cpu.mem_write(frame - 0x40038, struct.pack("<I", obj))
        cpu.mem_write(frame - 0x80038, struct.pack("<I", obj))
        cpu.emu_start(start, end, count=10000)
        if cpu.reg_read(UC_X86_REG_EIP) != end or pos != (0 if start == SELECT_SPEED[0] else PREFIX):
            raise RuntimeError("配置片段未按预期完成")
    if any(m != {PORT_VAR: PORT, SPEED_VAR: SPEED, CELL_VAR: CELL} for m in positions.values()):
        raise RuntimeError("原厂读写位置不一致")
    if saved[CELL : CELL + 4] != source[CELL : CELL + 4]:
        raise RuntimeError("实验间连接标志读写不一致")
    baud = cpu.reg_read(UC_X86_REG_ECX)
    if fields(saved) != (port, flag) or baud != (19200, 115200)[flag]:
        raise RuntimeError("保存值或速率分支不一致")
    return port, baud


def main():
    parser = argparse.ArgumentParser(description="离线核对保存的端口与速率，不打开串口")
    parser.add_argument("exe", type=Path)
    parser.add_argument("cfg", type=Path)
    args = parser.parse_args()
    with args.cfg.open("rb") as f:
        port, baud = verify(args.exe, f.read(PREFIX))
    print(f"原厂配置读写与速率分支一致，保存值 COM{port}，{baud} baud。未测试设备通信。")


if __name__ == "__main__":
    main()
