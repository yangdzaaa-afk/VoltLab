"""Offline CHI660E 21.02 transport reference. No serial or OS API is called.

The Windows byte, queue and clock calls in the isolated native code are
replaced with functions over bytearrays and an instruction-bounded fake clock.
This captures what the host would do, not how a device interprets a command.
"""

import argparse
import csv
import hashlib
import struct
from pathlib import Path
from random import Random

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_32, Uc, UcError
from unicorn.x86_const import (
    UC_X86_REG_EAX,
    UC_X86_REG_EBP,
    UC_X86_REG_ECX,
    UC_X86_REG_EIP,
    UC_X86_REG_ESP,
    UC_X86_REG_FPCW,
)

from tools.inspect_chi import EXPECTED
from voltlab.acquisition.decoders.adc import word
from voltlab.acquisition.requests import WORDS, inspect_request, open_circuit_fields

OBJ = 0x2000000
STACK = 0x2100000
TRAP = 0x2200000
RETURN = TRAP + 0xF00
POLL, WAIT = 0x431600, 0x431670
READERS = (0x7C99F0, 0x7C9A80, 0x7C9B30, 0x7C9BE0, 0x7C9D00, 0x7C9E40)
STOP = 0xE175C0
STATUS = 0x19A8
SEND, WORD, HANDSHAKE = 0x7CA290, 0x7CC770, 0x431D90
WIN_API = {
    0xBF82C0: (b"ReadFile", 5),
    0xBF82C4: (b"ClearCommError", 3),
    0xBF82C8: (b"Sleep", 1),
    0xBF83F8: (b"WriteFile", 5),
    0xBF841C: (b"GetTickCount", 0),
}


class NativeTransport:
    """A single bounded offline replay. reset() clears simulated device state."""

    def __init__(self, exe):
        raw = Path(exe).read_bytes()
        if hashlib.sha256(raw).hexdigest() != EXPECTED:
            raise ValueError("只支持已核对的 CHI660E 21.02")
        pe = pefile.PE(data=raw, fast_load=True)
        pe.parse_data_directories(directories=[1])
        imports = {i.address: i.name for dll in pe.DIRECTORY_ENTRY_IMPORT for i in dll.imports}
        self.em = em = Uc(UC_ARCH_X86, UC_MODE_32)
        base = pe.OPTIONAL_HEADER.ImageBase
        self.pages = set()
        self.pe = pe
        for start, end in (
            (POLL, 0x4316CD),
            (0x431770, 0x4317A5),
            (0x431D30, 0x431E01),
            (0x433002, 0x433014),
            (0x433B06, 0x433B54),
            (READERS[0], 0x7C9FA0),
            (SEND, 0x7CC762),  # includes the two dispatch tables
            (WORD, 0x7CC7B7),
            (0xBA3850, 0xBA386C),
            (0xC09000, 0xC0C000),
        ):
            self.load(start, end)
        for start, size in (
            (OBJ, 0x10000),
            (STACK - 0x8000, 0x9000),
            (TRAP, 4096),
            (0xE17000, 4096),
            (0xBF8000, 4096),
            (0x1095000, 4096),
        ):
            self.map_pages(start, start + size)
        self.put(0x1095C70, 1)
        # Store the native x87 return value after a complete multi-byte read.
        em.mem_write(RETURN, b"\xd9\x1d" + struct.pack("<I", RETURN + 16))
        self.api = {}
        for index, (slot, (name, argc)) in enumerate(WIN_API.items()):
            if imports[slot] != name:
                raise ValueError(f"导入地址不匹配 {slot:X}")
            entry = TRAP + index * 16
            self.put(slot, entry)
            self.api[entry] = name
            self.stub(entry, argc, self._windows)
        self.stub(0x7C9770, 1)  # no UI or status pumping
        self.stub(0x70CE00, 0)
        self.stub(0x709D00, 1, self._delay)
        self.stub(0x709D30, 1)
        self.route = tuple(self.get(0x7CC598 + 4 * k) for k in pe.get_data(0x7CC6D0 - base, 0x92))
        self.reset()

    def map_pages(self, start, end):
        for page in range(start & ~4095, end, 4096):
            if page not in self.pages:
                self.em.mem_map(page, 4096)
                self.pages.add(page)

    def load(self, start, end):
        self.map_pages(start, end)
        raw = self.pe.get_data(start - self.pe.OPTIONAL_HEADER.ImageBase, end - start)
        if len(raw) != end - start:
            raise ValueError("缺少核对片段")
        self.em.mem_write(start, raw)

    def stub(self, entry, argc, callback=None):
        self.map_pages(entry, entry + 3)
        self.em.mem_write(entry, struct.pack("<BH", 0xC2, argc * 4))
        if callback is not None:
            self.em.hook_add(UC_HOOK_CODE, callback, begin=entry, end=entry)

    def put(self, address, value):
        self.em.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def get(self, address):
        return struct.unpack("<I", self.em.mem_read(address, 4))[0]

    def reset(self, rx=b"", *, cancel_at=None, error_at=None):
        self.em.mem_write(OBJ, bytes(0x10000))
        self.em.mem_write(0xE17000, bytes(4096))
        self.put(OBJ + 16, 660)
        self.rx = bytes(rx)
        self.cancel_at = cancel_at
        self.error_at = error_at
        self.cursor = 0
        self.tx = bytearray()
        self.delays = []
        self.empty = 0
        self.ticks = 0
        self.halted = ""
        self.failed_reads = 0
        self.put(STOP, int(cancel_at == 0))

    def _delay(self, em, address, size, data):
        ms = self.get(em.reg_read(UC_X86_REG_ESP) + 4)
        self.delays.append(ms)
        self.ticks += ms

    def _windows(self, em, address, size, data):
        api = self.api[address]
        sp = em.reg_read(UC_X86_REG_ESP)
        result = 1
        if api == b"GetTickCount":
            self.ticks += 1
            result = self.ticks
        elif api == b"Sleep":
            self.ticks += self.get(sp + 4)
        elif api == b"ClearCommError":
            self.put(self.get(sp + 8), 0)
            available = len(self.rx) - self.cursor
            self.put(self.get(sp + 12) + 4, available)
            if not available:
                self.empty += 1
                if self.empty > 16 and self.cancel_at is not None:
                    self.halted = "queue-poll-limit"
                    em.emu_stop()
        else:
            pointer, count, done = (self.get(sp + i) for i in (8, 12, 16))
            if count != 1 or self.get(sp + 20):
                raise RuntimeError("意外的字节访问")
            if api == b"WriteFile":
                self.tx.extend(em.mem_read(pointer, 1))
            elif self.error_at == self.cursor:
                self.failed_reads += 1
                result = 0
                if self.failed_reads > 16:
                    self.halted = "read-error-limit"
                    em.emu_stop()
            elif self.cursor < len(self.rx):
                em.mem_write(pointer, self.rx[self.cursor : self.cursor + 1])
                self.cursor += 1
                if self.cursor == self.cancel_at:
                    self.put(STOP, 1)
            else:
                raise RuntimeError("未等到输入便读取")
            self.put(done, result)
        em.reg_write(UC_X86_REG_EAX, result)

    def run(self, entry, *args, obj=OBJ, end=RETURN, limit=100_000):
        if self.halted:
            raise RuntimeError("上次模拟已中断，需先重置")
        em = self.em
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        em.reg_write(UC_X86_REG_ESP, STACK)
        em.reg_write(UC_X86_REG_EBP, STACK - 0x2000)
        em.reg_write(UC_X86_REG_ECX, obj)
        self.put(STACK, RETURN)
        for index, arg in enumerate(args, start=1):
            self.put(STACK + index * 4, arg)
        try:
            em.emu_start(entry, end, count=limit)
        except UcError as exc:
            raise RuntimeError(f"模拟在 {em.reg_read(UC_X86_REG_EIP):X} 中断") from exc
        if em.reg_read(UC_X86_REG_EIP) != end and not self.halted:
            raise RuntimeError("模拟超过指令预算")
        return em.reg_read(UC_X86_REG_EAX)

    def read_value(self, width):
        if width not in range(1, 7):
            raise ValueError("需要 1 至 6 字节")
        result = self.run(READERS[width - 1], 0, end=RETURN + (6 if width > 1 else 0))
        if self.halted or self.get(OBJ + STATUS):
            return None
        return result if width == 1 else struct.unpack("<f", self.em.mem_read(RETURN + 16, 4))[0]


def verify_slots(native):
    """Use independent object values to exercise both conditional branches."""
    rng = Random(660)
    if len(native.route) != len(WORDS):
        raise AssertionError("分派表长度改变")
    for slot, entry in enumerate(native.route):
        for switch in (0, 1):
            native.reset(b"\x55\xaa")
            for offset in range(0x1900, 0x1D00, 4):
                native.put(OBJ + offset, rng.getrandbits(32))
            native.put(OBJ + 0xF14, switch)
            native.put(OBJ + 0xF88, switch)
            native.em.mem_write(OBJ + 0x15F0, struct.pack("<ff", 19.5, 7.9995))
            native.run(SEND, slot)
            tx = bytes(native.tx)
            assert native.cursor == 2 and native.get(OBJ + 0x19A4) == 1
            assert tx[:4] == struct.pack("<BBH", 0x55, 0xAA, slot)
            if entry == 0x7CC592:
                assert len(tx) == 4 and WORDS[slot] == -1
            else:
                request = inspect_request(tx, native.rx)
                assert request.slot == slot and len(request.words) == WORDS[slot]
        yield slot, hex(entry), WORDS[slot], len(tx)


def verify_open_circuit(native):
    for count in (1, 0xFFFF, 0x10000, 0x12345678):
        for mode in (0, 1, 2, 4, 5):
            native.reset(b"\x55\xaa")
            native.put(OBJ + 0x1B88, count)
            native.put(OBJ + 0x1B94, mode)
            native.run(SEND, 26)
            info = open_circuit_fields(inspect_request(bytes(native.tx), native.rx), method="OCPT")
            assert (info.count_field, info.mode) == (count, mode)
            yield info


def verify_partial(native):
    for width in range(1, 7):
        for cut in range(width):
            data = bytes(range(1, width + 1))
            # A cancellation flag is set immediately after N bytes. Compare a
            # silent line against a queue which still reports data but fails reads.
            for fault in ("silent", "error"):
                error = cut if fault == "error" else None
                native.reset(data if error is not None else data[:cut], cancel_at=cut, error_at=error)
                assert native.read_value(width) is None
                assert native.cursor == cut
                blocked = width in (2, 3) and cut > 0
                if blocked:
                    assert native.halted == ("read-error-limit" if error else "queue-poll-limit")
                    assert not native.tx and not native.get(OBJ + STATUS)
                else:
                    assert native.get(OBJ + STATUS) == 1 and not native.halted
                    assert native.tx == b"\x1b\x1b" and native.delays == [100, 100]
                yield width, cut, fault, native.halted or "stop-branch"


def verify_reference(native):
    rng = Random(660)
    for width in range(1, 7):
        for _ in range(100):
            sample = rng.randbytes(width)
            native.reset(sample)
            assert native.read_value(width) == word(sample)
            assert native.cursor == width and not native.tx
    for rx, expected in [(b"", b"\x55"), (b"\x55", b"\x55\xaa"), (b"\x55\xaa", b"\x55\xaa")]:
        native.reset(rx)
        result = native.run(HANDSHAKE, obj=OBJ + 8)
        assert result == int(len(rx) == 2) and native.tx == expected
    # A delayed AA after a repeated 55 differs from a missing AA.
    for rx, ok in ((b"\x55\x55", 0), (b"\x55\x55\xaa", 1)):
        native.reset(rx)
        assert native.run(HANDSHAKE, obj=OBJ + 8) == ok
        assert native.cursor == len(rx) and native.tx == b"\x55\xaa"
    # The older program retries an unanswered handshake. Never do this live.
    native.reset()
    native.run(SEND, 26)
    assert native.tx == b"\x55" * 11 and native.delays == [200] * 10
    assert native.get(OBJ + 0x19A4) == 0


def main():
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="离线核对原厂分派与接收中断，不打开串口")
    parser.add_argument("exe", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    native = NativeTransport(args.exe)
    verify_reference(native)
    slots = list(verify_slots(native))
    ocpt = list(verify_open_circuit(native))
    cases = list(verify_partial(native))
    args.folder.mkdir(parents=True, exist_ok=True)
    for filename, header, rows in (
        ("slots.csv", ["slot", "entry", "words_or_minus_one", "host_bytes_with_echo_request"], slots),
        ("stops.csv", ["width", "bytes_before_stop", "fault", "host_path"], cases),
    ):
        with (args.folder / filename).open("x", encoding="utf-8-sig", newline="") as fp:
            csv.writer(fp).writerows([header, *rows])
    active = sum(row[2] >= 0 for row in slots)
    blocked = sum(row[-1] != "stop-branch" for row in cases)
    print(f"离线检查 {len(slots)} 个槽位，{active} 个带长度，OCPT {len(ocpt)} 组，完整读数 600 组")
    print(f"停止注入 {len(cases)} 组，{blocked} 组达到模拟等待上限。没有访问仪器。")


if __name__ == "__main__":
    main()
