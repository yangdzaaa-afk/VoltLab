"""Finite, calibrated quarter-cycle accumulations and the two-table handshake."""

import pytest

from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660
from voltlab.acquisition.checks import frequency as fr
from voltlab.acquisition.checks import lockin as li

from .test_frequency import CAL, waveform


class TableUpload(Replies):
    write_timeout = 0.11

    def __init__(self, mode):
        self.mode = mode
        self.buffers = []
        steps = [(li.WAVE_QUERY, b"\xd4\0" if mode == "cached" else b"\0\0")]
        if mode != "cached":
            for header, table in li.tables():
                self.buffers.append(table)
                steps.append((header, b""))
            steps.append((li.WAVE_QUERY, b"\0\0" if mode == "stale" else b"\xd4\0"))
        self.body = False
        super().__init__([(b"\x55\xaa" + k, v) for k, v in steps])

    def write(self, value):
        if self.body:
            assert self.write_timeout > len(value) / 11520 and value == self.buffers.pop(0)
            self.body = False
            if self.mode == "short":
                return len(value) - 1
            if self.mode != "missing":
                self.rx += b"\0"
            return len(value)
        self.body = value.startswith(b"\x17\0")
        return super().write(value)


@pytest.mark.parametrize("mode", ["cached", "send", "short", "missing", "stale"])
def test_upload(mode):
    peer = TableUpload(mode)
    trace = {}
    link = chi660.Link(peer, trace)
    if mode in ("cached", "send"):
        li.prepare(link)
        assert not peer.steps and not peer.buffers and link.aligned
        if mode == "send":
            assert trace["wave"]["verified"] == 212
            assert [t["table_bytes"] for t in trace["steps"] if t["slot"] == 23] == [8392, 122880]
    else:
        with pytest.raises(IOError):
            li.prepare(link)
        assert link.aligned == (mode == "stale")
        assert sum(s["slot"] == 23 for s in trace["steps"]) == (2 if mode == "stale" else 1)
    assert peer.write_timeout == 0.11


@pytest.mark.parametrize("band", [(10, 100, 10), (1, 10, 10), (0.1, 1, 5), (0.1, 80000, 10)])
def test_phase_limits(band):
    p = fr.Sweep(*band)
    spec = p.from_adc(CAL)
    i = p.count
    raw = waveform(spec, i)
    assert len(raw) == 50 and spec.validate(raw, i) == ()
    for bad in [
        raw[1:],
        raw + b"1",
        b"\xff" * 6 + raw[6:],
        raw[:-2] + b"\x7f\x81",
        raw[:-2] + b"\xff\0",
        b"\0" * 6 + raw[6:],
    ]:
        with pytest.raises((ValueError, IOError)):
            spec.sample(bad, i)
    for j in (True, 1.0, -1, i + 1):
        with pytest.raises(ValueError):
            spec.validate(raw, j)


def test_units():
    p = fr.Sweep(0.1, 80000, 10)
    assert p.count == 60 and [t.size for t in p.tones] == [12288] * 20 + [6144] * 10 + [50] * 30
    assert p.tones[-1].timeout > 10
    spec = p.from_adc(CAL)
    assert spec.frame_size(31) == 50
    for i in (31, 36, 41, 51, 55, 60):
        reading = spec.sample(waveform(spec, i, angle=-0.3), i)[0]
        assert reading.auxiliary[13] == pytest.approx(-17.188734, abs=0.01)
        assert reading.auxiliary[14] == pytest.approx(1000, abs=0.1)


@pytest.mark.parametrize("mode", ["fragment", "none", "short", "late", "tail", "empty"])
def test_integration_receive_does_not_reconfigure_or_repeat(monkeypatch, mode):
    clock = [0.0]
    monkeypatch.setattr(chi660, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(chi660, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    tone = fr.Sweep(1, 10, 5).tones[-1]
    request = tone.request()
    raw = bytes(range(50))

    class Phase(Replies):
        def __setattr__(self, name, val):
            if name == "timeout" and hasattr(self, "timeout"):
                pytest.fail("DCB changed")
            super().__setattr__(name, val)

        @property
        def in_waiting(self):
            if not self.steps and self.schedule and clock[0] >= self.schedule[0][0]:
                self.rx += self.schedule.pop(0)[1]
            return super().in_waiting

        def read(self, n):
            if not self.steps and mode == "empty":
                return b""
            return super().read(n)

    port = Phase([(b"\x55\xaa" + request, b"")])
    port.schedule = [] if mode == "none" else [(1, raw[:5]), (1.002, raw[5:18])]
    if mode not in ("short", "none"):
        port.schedule.append(
            (tone.timeout + 1 if mode == "late" else 1.011, raw[18:] + b"x" * (mode == "tail"))
        )
    trace = {}
    link = chi660.Link(port, trace)
    if mode == "fragment":
        assert link.request(request, size=50, timeout=tone.timeout) == raw
        assert trace["steps"][0]["chunks"] == 3 and link.aligned
        assert 1000 <= trace["steps"][0]["first_ms"] <= 1003
    else:
        with pytest.raises(IOError):
            link.request(request, size=50, timeout=tone.timeout)
        assert not link.aligned
        with pytest.raises(IOError, match="边界"):
            link.request(request, size=50, timeout=tone.timeout)
        assert trace["steps"][0]["bytes"] == {"short": 18, "late": 18, "tail": 50}.get(mode, 0)
    assert port.sent == [b"\x55", b"\xaa", request]


@pytest.mark.parametrize(
    "fault", ["silence", "wrong", "aa", "late", "twice", "write", "payload", "other"]
)
def test_internal_imp_handshake_boundary(monkeypatch, fault):
    cmd = li._packet(117, 3)
    sent = []
    waits = []

    class Silent(Replies):
        def write(self, data):
            sent.append(data)
            if fault == "write":
                raise IOError("write")
            if (len(sent) == 1 and fault in ("other", "silence", "late")) or fault == "twice":
                return 1
            if fault == "aa" and data == b"\xaa":
                return 1
            if data == cmd and fault == "payload":
                return 2
            if fault == "wrong":
                self.rx += b"!"
                return 1
            return super().write(data)

    peer = Silent([(b"\x55\xaa" + cmd, b"")])

    def pause(seconds):
        waits.append(seconds)
        if fault == "late":
            peer.rx += b"\x55"

    monkeypatch.setattr(chi660, "sleep", pause)
    method = "OCPT" if fault == "other" else "IMP"
    link = chi660.Link(peer, {"series": {"spec": {"method": method}, "internal": True, "isolated": True}})
    if fault == "silence":
        link.request(cmd)
        assert link.aligned and not peer.steps
        assert [it["rx"] for it in link.steps[0]["first_echo"]] == ["", "55", "AA"]
    else:
        with pytest.raises(IOError):
            link.request(cmd)
        assert not link.aligned
    assert waits == ([0.2] if fault in ("late", "twice", "silence") else [])
    assert sent.count(b"\x55") == (2 if fault in ("twice", "silence") else 1)
    assert sent.count(cmd) == int(fault in ("payload", "silence"))
