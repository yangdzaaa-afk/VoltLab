"""Exercise the actual Link state machine with an in-memory FT peer only."""

import struct

import numpy as np
import pytest

from voltlab.acquisition import chi660, ocpt_run
from voltlab.acquisition import sample_multisine as driver
from voltlab.acquisition.calibration import DAC_REFERENCES, converter_fields
from voltlab.acquisition.trailer import MARKER


def calibration():
    z = 32768 * 50000
    values = [z] * 4 + [round(z * (1 + x)) for x in (0.9, 0.96, 0.9, 0.96)] + [40960, 24576]
    for ref in DAC_REFERENCES:
        values.extend((z, round(z * (1 + ref / 10))))
    raw = struct.pack("<18I", *values)
    return converter_fields(raw[:4], raw)


class Peer:
    timeout = 0.11
    write_timeout = 1

    def __init__(self, plan):
        self.plan = plan
        self.rx = bytearray()
        self.slots = []
        self.esc = 0
        self.key = 0
        self.table = 0
        self.blocks = []
        self.fault = None
        self.fragment = 257

    @property
    def in_waiting(self):
        return len(self.rx)

    def read(self, n):
        if self.fault == "timeout" and self.slots[-1:] == [56] and not self.esc:
            return b""
        n = min(n, self.fragment)
        data = bytes(self.rx[:n])
        del self.rx[:n]
        return data

    def write(self, p):
        if p == b"\x1b":
            self.esc += 1
            if self.esc == 2:
                self.rx.clear()
                if self.fault == "residue":
                    self.rx += b"x"
                if self.fault != "marker":
                    self.rx += MARKER
            return 1
        if p in (b"\x55", b"\xaa"):
            if self.fault == "echo" and self.esc:
                self.rx += b"\x00"
            else:
                self.rx += p
            return 1
        if self.table:
            assert len(p) == self.table
            self.table = 0
            self.rx += b"\x01" if self.fault == "table" else b"\0"
            return len(p)
        slot, n = struct.unpack_from("<HH", p)
        assert len(p) == 4 + 2 * n
        self.slots.append(slot)
        if p == chi660.RATIO_QUERY:
            self.rx += struct.pack("<I", 1 << 31)
        elif p in (chi660.ADC_PREFIX_QUERY, chi660.ADC_RECORD_QUERY):
            raw = struct.pack("<18I", *calibration()["words"])
            self.rx += raw[:4] if p == chi660.ADC_PREFIX_QUERY else raw
        elif slot == 12:
            code = round((32768 - (0.6 if self.fault == "startup" else 0.02) * 32768 / 10) * 50000)
            self.rx += struct.pack("<I", code)
        elif slot == 67:
            self.rx += struct.pack("<H", self.key + int(self.fault == "id"))
        elif slot == 23:
            count, _, self.key = struct.unpack_from("<HHH", p, 4)
            self.table = 2 * count
        elif slot == 55:
            self.rx += b"".join((x * 32000).to_bytes(5, "little") for x in (33008, 33010, 32526, 32528))
            self.rx += struct.pack("<HH", 65535 if self.fault == "pilot" else 33010, 32526)
        elif slot == 63:
            self.rx += bytes([int(self.fault == "profile")])
        elif slot == 56:
            i = len(self.blocks)
            band = self.plan.bands[i // 2]
            div = band.divisors[i % 2]
            v = np.random.default_rng(i).integers(32600, 32900, band.n)
            if self.fault == "span":
                v[0], v[101] = 36000, 29500
            elif self.fault == "trip":
                v[0] = 60000
            elif self.fault == "adc":
                v[0] = 65536
            elif self.fault == "voltage" and i % 2:
                v[0] = 54000
            data = (v * div).astype("<u4").tobytes()
            self.blocks.append(data)
            if self.fault != "timeout":
                self.rx += data
            if self.fault == "extra":
                self.rx += b"x"
        elif slot == 145 and self.fault == "exit" and self.blocks:
            return 0
        return len(p)


@pytest.fixture
def run(monkeypatch):
    clock = [0.0]

    def tick():
        clock[0] += 0.001
        return clock[0]

    for mod in (chi660, ocpt_run, driver):
        monkeypatch.setattr(mod, "sleep", lambda s: None)
        monkeypatch.setattr(mod, "perf_counter", tick)
    plan = driver.Plan(100, 80000, 5, 4, 5, 20, "multisine")
    peer = Peer(plan)
    env = dict(minPotentialV=-0.2, maxPotentialV=0.2, maxCurrentA=0.00015, startupToleranceV=0.01)
    record = calibration()
    trace = dict(
        calibration=record,
        ratio=1.0,
        firmware=dict(version="22.02", revision="2022-10-11"),
        opened=True,
        closed=False,
        envelope=env,
    )
    link = chi660.Link(peer, trace)
    ratio, rows = link.read_calibration()
    assert rows == record["rows"] and ratio == 1.0 and link.profile() == 0
    peer.slots.clear()
    got = []

    def execute(cancel=lambda: False):
        driver.execute(
            link,
            plan,
            env,
            record["rows"],
            1.0,
            lambda bands: None,
            lambda raw, points, t: got.append((raw, points, t)),
            cancel,
        )

    return execute, peer, trace, got


def test_full_stream(run):
    execute, peer, trace, got = run
    peer.fragment = 113
    execute()
    assert trace["exit_sequence"] == "sent" and trace["series"]["state"] == "complete"
    assert trace["series"]["received"] == 36
    assert peer.slots.count(55) == 1 and 52 not in peer.slots and peer.slots.count(56) == 6
    assert peer.slots.index(55) < peer.slots.index(2) < peer.slots.index(63) < peer.slots.index(56)
    assert peer.slots.count(23) == 4 and peer.slots.count(67) == 2
    assert len(got) == 3 and b"".join(x[0] for x in got) == b"".join(peer.blocks)
    for (raw, points, _), band in zip(got, peer.plan.bands, strict=True):
        assert band.decode(raw, 1.0) == points
    assert not peer.esc and not peer.rx
    with pytest.raises(ValueError):
        execute()


@pytest.mark.parametrize("fault", ["startup", "pilot", "profile", "table", "id"])
def test_preflight_never_sweeps(run, fault):
    execute, peer, trace, got = run
    peer.fault = fault
    with pytest.raises(IOError):
        execute()
    assert not got and 56 not in peer.slots
    if fault != "profile":
        assert 2 not in peer.slots
    assert trace["exit_sequence"] == "sent" and trace["series"]["state"] == "interrupted"


@pytest.mark.parametrize("fault", ["trip", "span", "adc", "voltage", "extra", "timeout"])
def test_stream_fault(run, fault):
    execute, peer, trace, got = run
    peer.fault = fault
    with pytest.raises((IOError, ValueError)):
        execute()
    assert not got and peer.slots.count(56) == (2 if fault == "voltage" else 1)
    assert trace["series"]["state"] == "interrupted"
    assert trace["series"]["rejected"]["expected_bytes"] == 2048
    assert peer.esc == 2 and trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("fault", [None, "marker", "echo", "residue"])
def test_abort_in_voltage(run, fault):
    execute, peer, trace, got = run
    peer.fault = fault

    def cancel():
        return len(peer.blocks) == 4 and 0 < len(peer.rx) < len(peer.blocks[-1])

    if fault:
        with pytest.raises((ValueError, IOError)):
            execute(cancel)
        assert trace["exit_sequence"] == "pending" and trace["series"]["state"] == "interrupted"
    else:
        execute(cancel)
        assert trace["exit_sequence"] == "sent" and trace["series"]["state"] == "cancelled"
        assert trace["stop"]["replies"] == ["55", "aa"]
        assert peer.slots[-16:-14] == [1, 11]
    assert peer.esc == 2 and len(got) == 1 and trace["series"]["received"] == 12
    assert trace["series"]["pending_hex"] == peer.blocks[2].hex()
    assert trace["series"]["rejected"]["raw"] == peer.blocks[3][:256].hex()


def test_exit_fault(run):
    execute, peer, trace, got = run
    peer.fault = "exit"
    with pytest.raises(IOError):
        execute()
    assert len(got) == 3 and trace["exit_sequence"] == "pending"
    assert trace["series"]["state"] == "interrupted"


def test_limits_before_io(run):
    execute, peer, trace, _ = run
    trace["envelope"]["maxPotentialV"] = 0.025
    with pytest.raises(ValueError):
        execute()
    assert not peer.slots
    with pytest.raises(ValueError):
        driver.Plan(100, 1000, 5, 4, 5, 20, "multisine", automatic=True)


def test_waiting_cancel(run):
    execute, peer, trace, got = run
    peer.fault = "timeout"
    execute(lambda: bool(peer.blocks))
    assert not got and trace["series"]["state"] == "cancelled"
    assert peer.esc == 2 and trace["series"]["rejected"]["raw"] == ""
    assert trace["exit_sequence"] == "sent"


def test_cancel_between_channels(run):
    execute, peer, trace, got = run
    execute(lambda: peer.slots[-1:] == [48] and bool(peer.blocks))
    assert not got and peer.slots.count(56) == 1 and not peer.esc
    assert trace["series"]["pending_hex"] == peer.blocks[0].hex()
    assert trace["exit_sequence"] == "sent"


def test_cancel_before_any_command(run):
    execute, peer, trace, got = run
    execute(lambda: True)
    assert not peer.slots and not got and trace["series"]["state"] == "cancelled"


def test_auto_pilot_decode(run):
    _, peer, trace, _ = run
    segment = peer.plan.bands[0]
    row = trace["calibration"]["rows"][0]
    limits = driver.Limits(0.00015, 0.18)
    hi, lo = driver.probe_extrema(struct.pack("<HH", 32868, 32668), segment, row, limits)
    assert hi == -lo and hi > 0
    with pytest.raises(IOError):
        driver.probe_extrema(struct.pack("<HH", 40000, 20000), segment, row, limits)
    for bad in (b"", struct.pack("<HH", 32000, 33000)):
        with pytest.raises(ValueError):
            driver.probe_extrema(bad, segment, row, limits)
