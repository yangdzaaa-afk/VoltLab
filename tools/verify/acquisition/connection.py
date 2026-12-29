"""Trace CHI 21.02 Run Status settings into synthetic USB transcripts.

Only the first 53 configuration words are read. Files and devices are never
written. The measurement settings in the application are not affected.
"""

import argparse
import struct
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP

from voltlab.acquisition import dummy

from .dummy import ECHO, FRAME, OBJ, SOURCE, VIEW, InternalHost, X, Y

SETTING = 0xE178B0
FLAG = 0xF98
PREFIX = 212


class Control(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x4E70C6, 0x4E70D2),
            (0x4A4349, 0x4A46B7),
            (0x4A51C5, 0x4A54F7),
            (0xD91724, 0xD9172C),
            (0x4ED7F0, 0x4ED7F8),
            (0x4ED91D, 0x4ED925),
            (0x7D0193, 0x7D01A8),
            (0x132C948, 0x132D300),
        ):
            self.load(lo, hi)
        self.map_pages(VIEW + 0x800000, VIEW + 0x801000)
        for offset in (0x40038, 0x80038):
            self.map_pages(FRAME - offset, FRAME - offset + 4)
            self.put(FRAME - offset, VIEW)
        self.stub(0xAD7E1F, 2, self.input_word)
        self.stub(0xAD7E61, 2, self.output_word)
        self.stub(0xAAB201, 3, self.checkbox)

    def input_word(self, em, *_):
        sp = em.reg_read(UC_X86_REG_ESP)
        dest = self.get(sp + 4)
        assert self.get(sp + 8) == 4 and self.cursor_cfg < PREFIX
        em.mem_write(dest, self.prefix[self.cursor_cfg : self.cursor_cfg + 4])
        self.cursor_cfg += 4
        em.reg_write(UC_X86_REG_EAX, 4)

    def output_word(self, em, *_):
        sp = em.reg_read(UC_X86_REG_ESP)
        assert self.get(sp + 8) == 4
        self.echo_cfg.extend(em.mem_read(self.get(sp + 4), 4))

    def checkbox(self, em, *_):
        sp = em.reg_read(UC_X86_REG_ESP)
        assert self.get(sp + 8) == 0x1FA
        assert self.get(sp + 12) == FRAME - 0x78
        self.box_value = self.get(FRAME - 0x78)

    def config(self, prefix):
        if len(prefix) != PREFIX or prefix[:8] != self.em.mem_read(0xD91724, 8):
            raise ValueError("配置头部或版本不匹配")
        self.prefix = prefix
        self.cursor_cfg = 0
        self.echo_cfg = bytearray()
        self.run(0x4A4349, end=0x4A46B7)
        assert self.cursor_cfg == PREFIX
        value = self.get(SETTING)
        if value not in (0, 1):
            raise ValueError("连接检查选项值未知")
        self.run(0x4A51C5, end=0x4A54F7)
        assert self.echo_cfg == prefix
        caption = (
            struct.pack("<HH", 0x1FA, 65535)
            + b"\x80\x00"
            + "Chec&k Connection Before Run".encode("utf-16le")
        )
        assert caption in self.em.mem_read(0x132C948, 0x900)
        self.run(0x4ED7F0, end=0x4ED7F8)
        self.put(FRAME - 4, FRAME - 0xEC)
        self.box_value = None
        self.run(0x7D0193, end=0x7D01A8)
        assert value == self.box_value
        self.put(SETTING, 1 - value)
        self.run(0x4ED91D, end=0x4ED925)
        assert self.get(SETTING) == value
        return value

    def settings_boundary(self):
        super().settings_boundary()
        self.put(SETTING, self.switch)
        self.run(0x4E70C6, end=0x4E70D2)
        assert self.get(SOURCE + FLAG) == self.switch
        self.put(OBJ + FLAG, self.get(SOURCE + FLAG))
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)

    def compare(self, plan):
        count = 0
        for internal in (True, False):
            self.switch = 1
            assert self.verify(plan, internal=internal) == plan.count
            expect = [(tx, echo) for tx, echo in self.records if tx != ECHO + dummy.CHECK]
            assert len(expect) == len(self.records) - 1
            assert [slot for slot, _ in self.frames].count(2) == int(not internal)
            raw = self.raw
            original = [self.series(z, plan.count) for z in (X, Y)]
            check_idx = next(i for i, (tx, _) in enumerate(self.records, 1) if tx == ECHO + dummy.CHECK)
            waits = [(i - int(i > check_idx), t) for i, t in self.waits]
            self.switch = 0
            self.replay(plan, raw=raw, internal=internal)
            assert self.waits == waits and self.records == expect
            assert self.get(OBJ + 0x1340) == plan.count and self.cursor == len(self.rx)
            assert [self.series(z, plan.count) for z in (X, Y)] == original
            count += 2
        return count


def verify(exe, path):
    host = Control(exe)
    header = bytes(host.em.mem_read(0xD91724, 8)) + bytes(PREFIX - 12)
    for value in (1, 0):
        assert host.config(header + struct.pack("<I", value)) == value
    with path.open("rb") as f:
        chosen = host.config(f.read(PREFIX))
    cases = [
        dummy.amperometry(0, 0.1, 6),
        dummy.multistep.build([5, -5, 0], [1000, 1500, 500], 50, 2),
        *(dummy.sweep_check(m, 20, 20, True) for m in dummy.SWEEPS),
        *(dummy.step_check(m, 15, 1000, 2, True) for m in dummy.STEPS),
        *(dummy.pulses.pulse_check(m, 10, 200, True) for m in dummy.pulses.PERIODS),
        *(dummy.amperometric.cycle_check(m, 10, 100, 10, True) for m in dummy.amperometric.MEASURED),
    ]
    return chosen, len(cases), sum(host.compare(plan) for plan in cases)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("cfg", type=Path)
    args = parser.parse_args()
    print(
        "配置中连接检查为 %d。%d 种方法，合计 %d 组设置已核对。未连接仪器。" % verify(args.exe, args.cfg)
    )
