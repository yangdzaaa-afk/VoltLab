"""Check the 21.02 Run entry before acquisition, for the menu and macro.

Only the first method/dummy condition is exercised. Reaching the next
condition does not establish instrument routing or authorization to run.
Neither the device nor a live application is used.
"""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

from voltlab.formats.chi_archive import NUMBER

from .dummy import FRAME, VIEW, InternalHost
from .transport import RETURN


class RunGate(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        self.load(0x4F710A, 0x4F7115)
        self.load(0x4E57F0, 0x4E5958)
        self.load(0x4C82BD, 0x4C8754)
        self.load(0xC26158, 0xC261A8)
        self.stub(0x51C380, 0, self.clear)
        self.stub(0x4C8210, 1, self.warning)
        self.stub(0x41D610, 1, self.assign)
        self.em.hook_add(UC_HOOK_CODE, self.advance, begin=0x4E583C, end=0x4E583C)

    def clear(self, em, *_):
        self.cleared.append(em.reg_read(UC_X86_REG_ECX) - VIEW)

    def warning(self, em, *_):
        assert em.reg_read(UC_X86_REG_ECX) == VIEW
        self.warnings.append(self.get(em.reg_read(UC_X86_REG_ESP) + 4))

    def assign(self, em, *_):
        self.text = self.get(em.reg_read(UC_X86_REG_ESP) + 4)

    def advance(self, em, *_):
        self.next_check = True
        em.reg_write(UC_X86_REG_EIP, 0x4E5954)

    def inspect(self, method, *, internal, macro):
        self.reset()
        self.cleared, self.warnings, self.next_check = [], [], False
        self.selector(int(internal))
        self.put(VIEW + 0x800868, NUMBER[method])
        self.put(FRAME - 0x1AAC, VIEW)
        self.run(
            0x4F710A if macro else 0x4E57F0,
            obj=VIEW if not macro else 0,
            end=0x4F7115 if macro else RETURN,
            limit=100,
        )
        assert self.cleared == [0x812B4C, 0x812B60] and not self.tx
        if self.next_check:
            assert not self.warnings
            return None
        (code,) = self.warnings
        # Dispatch the actual warning number through the message switch.
        self.text = None
        self.put(FRAME + 8, code)
        self.run(0x4C82BD, end=0x4C864C, limit=40)
        assert self.text == 0xC26158
        words = bytes(self.em.mem_read(self.text, 80)).split(b"\0")[0].lower()
        assert all(part in words for part in (b"cp ", b"internal dummy", b"external dummy"))
        assert not self.tx
        return code


def verify(exe):
    probe = RunGate(exe)
    cases, blocked = 0, 0
    for method in NUMBER:
        for macro in (False, True):
            for internal in (False, True):
                code = probe.inspect(method, internal=internal, macro=macro)
                assert code == (40 if method == "CP" and internal else None)
                cases += 1
                blocked += code is not None
    return cases, blocked


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print("运行前方法和内置选择 %d 组，CP 内置拒绝 %d 组。" % verify(parser.parse_args().exe))
