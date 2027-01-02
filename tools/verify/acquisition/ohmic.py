"""Replay online iR through the profile 0 menu, 660E host and simulated USB only."""

import argparse
import struct
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import ohmic
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.requests import packet
from voltlab.experiments.methods import CODES, METHODS
from voltlab.experiments.ohmic import MENU_DISABLED
from voltlab.formats.chi_archive import NUMBER

from .daily_native import forbid_serial
from .dummy import FRAME, OBJ, SOURCE, VIEW, InternalHost


class Host(InternalHost):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x4FA219, 0x4FA7B2),
            (0x4E6C15, 0x4E6D42),
            (0x4E82B4, 0x4E82D3),
            (0x586730, 0x586830),
            (0x54C830, 0x54D9A0),
            (0x50FC27, 0x50FCFE),
        ):
            self.load(lo, hi)
        self.capacitor = self.comp_capacitor = self.hold = False
        self.enabled = True
        self.cancel = False

    def menu(self):
        # 0x50fc27..65 is the method switch for menu 8021. A branch that
        # isn't greyed out isn't evidence that acquisition supports it.
        for tech in METHODS:
            method = CODES.get(tech, tech.upper())
            number = NUMBER[method]
            target = 0x50FCBD
            if 3 <= number <= 43:
                which = self.em.mem_read(0x50FCD0 + number - 3, 1)[0]
                target = self.get(0x50FCC4 + 4 * which)
            expected = 0x50FC65 if tech in MENU_DISABLED else 0x50FCBD
            assert target == (0x50FC53 if method == "TAFEL" else expected)

    def observe(self, em, addr, *args):
        super().observe(em, addr, *args)
        if self.cancel and addr == 0x7CC592 and self.frames[-1][0] in (13, 16, 26, 82):
            # Offer exactly two synthetic windows before the simulated user
            # stop. The host must exit on its own, with the reset acknowledged.
            self.cancel_at = self.cursor + 2 * (len(self.raw) // self.plan.count)
            self.rx = self.rx[: self.cancel_at]

    def transfer(self, *, test=False, previous=0):
        self.put(FRAME - 0x6630, VIEW)
        self.put(VIEW + 0x8025A8, int(test))
        self.put(FRAME - 0x98, previous)
        self.run(0x4E6C15, end=0x4E6D42)
        for key in (0x17E8, 0x1334):
            self.put(OBJ + key, self.get(SOURCE + key))
        return self.f(0x17E8), self.get(OBJ + 0x1334)

    def settings_boundary(self):
        super().settings_boundary()
        self.put(FRAME - 0x52A8, VIEW)
        for k, value in (
            (0x800868, NUMBER[self.plan.method]),
            (0x80087C, self.plan.range_code - 1),
            (0x802748, 0),
            (0x8025A8, 0),
            (0x8025A0, int(self.enabled)),
        ):
            self.put(VIEW + k, value)
        # Execute the range calculator before judging the feedback limit.
        self.em.mem_write(VIEW + 0x80295C, struct.pack("<f", self.requested))
        self.em.mem_write(VIEW + 0x800B04, struct.pack("<f", 0.02))
        self.run(0x4FA219, end=0x4FA567)
        self.run(0x4FA6CC, end=0x4FA782)
        self.limit = struct.unpack("<f", self.em.mem_read(FRAME - 0x4ED4, 4))[0]
        self.actual, self.band = self.transfer()
        self.put(OBJ + 0xF8C, int(self.capacitor))
        self.put(OBJ + 0xF90, int(self.comp_capacitor))
        self.put(OBJ + 0xF68, int(self.hold))
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)


def plans():
    for m in ("CV", "LSV"):
        yield dummy.sweep_check(m, 10, 20, True)
    for m in ("CA", "CC"):
        yield dummy.step_check(m, 20, 500, 2, True)
    yield dummy.multistep.build([5, -5], [100, 150], 10, 1)
    yield dummy.amperometry(0, 0.1, 10)


def compare(h, p, resistance, enabled, capacitor, comp_capacitor):
    h.requested, h.enabled, h.capacitor, h.comp_capacitor = resistance, enabled, capacitor, comp_capacitor
    feedback = ohmic.manual(p.range_code, resistance if enabled else 0)
    expected = ohmic.settings(
        p.method, p.setup, p.finish, feedback, capacitor=comp_capacitor if enabled else capacitor
    )
    settings = list(p.setup)
    for entry in expected:
        if entry["stage"] == "setup":
            settings[entry["order"] - 1] = (bytes.fromhex(entry["packetHex"]), entry["delayMS"])
    n = h.verify(replace(p, setup=tuple(settings)), internal=False)
    assert (h.actual, h.band, h.limit) == (feedback.resistance, feedback.band, feedback.sense)
    return n


def verify_stops(h):
    hold_end = [
        packet(39),
        packet(47),
        packet(9, 1, 1),
        packet(145, 0),
    ]
    h.requested, h.enabled = 3000, True
    for p in plans():
        for h.cancel, h.hold in ((True, False), (False, True), (True, True)):
            h.replay(p, internal=False)
            assert not h.halted and h.cursor == len(h.rx)
            assert h.get(OBJ + 0x1340) == (2 if h.cancel else p.count)
            assert h.get(OBJ + 0x19A8) == int(h.cancel)
            n = len(p.setup) + 2  # external selection and primary request
            expected = [p.setup[9][0], p.setup[10][0], *hold_end] if h.hold else [q for q, _ in p.finish]
            assert [tx[2:] for tx, _ in h.records[n:]] == expected
            assert all(tx[:2] == echo == b"\x55\xaa" for tx, echo in h.records)

    # A failed initial-potential check returns to the caller before the DAC
    # and feedback-band writes. Do not imply anything about terminal state.
    h.hold = h.cancel = False
    for p in plans():
        mismatch = round((32768 - 1.5 * 32768 / 10) * 50000).to_bytes(4, "little")
        h.replay(p, internal=False, check=mismatch)
        assert h.halted == "connection" and len(h.records) == 13 and h.records[-1][0][2] == 12


def verify_relays(h):
    h.enabled = True
    base = dummy.amperometry(0, 0.1, 10)
    for k in ohmic.RELAYS:
        p = SimpleNamespace(**dict(vars(base), range_code=k, sensitivity=single(10**-k), pulse=False))
        for fraction in (0.005, 0.099999, 0.1, 0.100001, 0.46, 0.999):
            h.requested = 10**k * fraction
            h.replay(p, internal=False)
            assert not h.halted and h.cursor == len(h.rx)
            feedback = ohmic.manual(k, h.requested)
            assert (h.actual, h.band, h.limit) == (feedback.resistance, feedback.band, feedback.sense)
            assert [tx[2:] for tx, _ in h.records[13:15]] == [
                packet(57, feedback.word),
                packet(46, feedback.band),
            ]
    # Original automatic results survive only while the sensing relay
    # remains unchanged. Only transfer host state, never simulate stability.
    h.put(VIEW + 0x802744, 1)
    h.em.mem_write(VIEW + 0x800BCC, struct.pack("<f", 60))
    h.em.mem_write(VIEW + 0x802960, struct.pack("<f", 80))
    assert h.transfer(test=True, previous=8) == (60, 1)
    assert h.transfer(test=True, previous=7) == (0, 0)
    assert h.get(VIEW + 0x8025A0) == 0
    for always in (0, 1):
        h.put(VIEW + 0x8025A4, always)
        h.put(VIEW + 0x8025A0, 1)
        h.run(0x4E82B4, end=0x4E82D3)
        assert h.get(VIEW + 0x8025A0) == always

    # The dialog reads a missing table entry for 1 nA/V. Do not use a
    # nominal 1 GΩ to disguise this non-finite original result.
    p = SimpleNamespace(**dict(vars(base), range_code=9, sensitivity=single(1e-9), pulse=False))
    h.requested = 50
    h.replay(p, internal=False)
    assert h.limit == float("inf")


def verify(exe):
    forbid_serial()
    h = Host(exe)
    h.menu()
    count = 0
    for p in plans():
        for r, enabled, cap, comp in (
            (50, True, False, False),
            (1000, True, False, True),
            (1000.25, True, True, False),
            (10000, True, True, True),
            (50, False, True, False),
            (50, False, False, True),
        ):
            count += compare(h, p, r, enabled, cap, comp)
    verify_relays(h)
    verify_stops(h)
    return count


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("exe", type=Path)
    print("iR settings and reset matched. Complete-run samples:", verify(cli.parse_args().exe))
