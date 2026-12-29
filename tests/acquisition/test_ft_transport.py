"""FTACV worker to controller over an in-memory USB and JSON transport."""

from contextlib import contextmanager
from copy import deepcopy
from itertools import count
from unittest.mock import Mock

import pytest

from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream, chi660, dummy, ocpt_run, remote_stream
from voltlab.acquisition.checks import ft_resistor as ft
from voltlab.acquisition.checks import offsets
from voltlab.acquisition.link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY, firmware_fields

from .test_calibration import full_record
from .test_dummy import Peer
from .test_ft_boundary import boundary, sweep
from .test_ft_resistor import settings, words
from .test_offsets import FW, word
from .test_remote_stream import PORT, receive
from .test_sensitivity import steps

ECHO = b"\x55\xaa"


class Wire(Peer):
    write_timeout = 0.4

    def __init__(self, p, n, control, fail):
        self.tables = [data for _, data in p.native.tables]
        self.control = control
        self.n = n
        self.sent_samples = 0
        self.fail = fail
        d = full_record()
        self.blob = b"".join((32768 + (i % 255) - 127).to_bytes(2, "little") for i in range(n))
        if fail == "over":
            self.blob = self.blob[:-2] + b"\x00\x00"
        extra = b""
        if fail in ("turn", "bad_turn"):
            raw = sweep(p.native.points)
            self.blob = b"".join(w.to_bytes(2, "little") for w in raw[:-1])
            extra = (raw[-1] if fail == "turn" else 0).to_bytes(2, "little") + boundary.MARKER
        super().__init__(p, self.blob + extra)
        prefix = [
            (ECHO + chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little")),
            (ECHO + ADC_PREFIX_QUERY, d[:4]),
            (ECHO + ADC_RECORD_QUERY, d),
            (ECHO + chi660.PROFILE_QUERY, b"\0"),
            *steps(-8.1, -0.1),
        ]
        for i, (cmd, b) in enumerate(self.steps):
            if cmd == ECHO + dummy.CHECK:
                self.steps[i] = (ECHO + offsets.CURRENT, word(0))
            if cmd == ECHO + chi660.PROFILE_QUERY:
                self.steps[i] = (cmd, bytes([int(fail == "profile")]))
        wave = ECHO + ft.WAVE_QUERY
        start = self.steps.index((wave, b""))
        stop = start + 1
        self.steps[start:stop] = [
            (wave, b"d\0"),
            *((ECHO + cmd, b"\0") for cmd, _ in p.native.tables),
            (wave, b"\0\0" if fail == "wave" else b"d\0"),
        ]
        if fail in ("wave", "profile"):
            at = (
                start + 4
                if fail == "wave"
                else self.steps.index((ECHO + chi660.PROFILE_QUERY, b"\x01")) + 1
            )
            self.steps = self.steps[:at] + self.steps[-len(p.finish) :]
        self.steps = prefix + self.steps

    def write(self, value):
        if self.tables and value == self.tables[0]:
            self.tables.pop(0)
            return len(value)
        return super().write(value)

    def read(self, n):
        value = super().read(n)
        if n == 2 and self.sent and self.sent[-1][:2] == b"\x15\0":
            self.sent_samples += 1
            if self.sent_samples == self.n and self.n < ft.TOTAL and not self.fail:
                self.control.consume(b"S")
        return value


def capture(monkeypatch, n=ft.TOTAL, fail=None):
    control = bench_stream.Control()
    p = ft.calibrated(ft.resolve(settings()), 1.0, words())
    port = Wire(p, n, control, fail)
    rows = []

    @contextmanager
    def isolated(name, *, confirmed, trace):
        assert name == PORT and confirmed is True
        trace["firmware"] = firmware_fields(FW)
        try:
            yield chi660.Link(port, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(dummy, "isolated", isolated)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda _: None)
    ticks = count()
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(ticks) * 0.001)

    def emit(kind, **fields):
        rows.append(dict(event=kind, **fields))
        control.consume({"hello": b"B", "ready": b"A", "load": b"L"}.get(kind, b"H"))

    result = bench_stream.serve(PORT, p.interval, p.count, control, emit, internal=p.settings())
    assert result == int(bool(fail and fail != "turn")), rows[-1].get("error")
    assert (
        not port.steps and not port.tables and rows[-1]["closed"] and rows[-1]["exit_sequence"] == "sent"
    )
    return p, rows, port


def take(p, rows, stop=None):
    return receive(rows, internal=p.settings(), dt=p.interval, count=p.count, stop=stop)


@pytest.mark.parametrize("n", [1, 29, 32, 35, 64, 8191, 8192])
def test_all_complete_points_survive_the_last_block(monkeypatch, n):
    p, rows, port = capture(monkeypatch, n)
    assert port.stops == 2
    trace, data, specs, keys = take(p, rows, stop=n if n < p.count else None)
    assert keys[:3] == [b"B", b"A", b"L"]
    assert b"".join(a for a, t in data) == port.blob
    assert trace["series"]["received"] == n and trace["closed"] and trace["stop"]["excess_bytes"] == 0
    assert trace["dac"] == ft.verification(p) and trace["wave"]["verified"] == 100
    assert len(rows) == 4 + (n + ft.BATCH - 1) // ft.BATCH
    assert len(rows[-2]["elapsed"]) == (n - 1) % ft.BATCH + 1
    assert trace["series"]["state"] == ("complete" if n == ft.TOTAL else "cancelled")


@pytest.mark.parametrize("case", ["wave", "profile", "over"])
def test_failure_and_recovery(monkeypatch, case):
    p, rows, port = capture(monkeypatch, 35, case)
    assert rows[-1]["error"]
    if case == "over":
        assert rows[-1]["count"] == 35 and rows[-2]["raw"].endswith("0000")
    else:
        assert rows[-1]["count"] == 0 and port.stops == 0
    with pytest.raises(IOError):
        take(p, rows)


def test_bad_block_never_reaches_receiver(monkeypatch):
    p, rows, port = capture(monkeypatch, 67)
    for j, edit in [
        (1, lambda m: m["dac"].update(calibration=1.3)),
        (2, lambda m: m["connection_check"]["words"].pop()),
        (3, lambda m: m.update(index=True)),
        (3, lambda m: m.update(raw=m["raw"][:-2])),
        (3, lambda m: m["elapsed"].__setitem__(-1, False)),
        (3, lambda m: m["elapsed"].reverse()),
        (4, lambda m: m.update(index=31)),
        (4, lambda m: m.update(event="point")),
        (-1, lambda m: m["wave"].update(verified=0)),
    ]:
        bad = deepcopy(rows)
        edit(bad[j])
        with pytest.raises(ValueError):
            take(p, bad, 67)
    for size in (0, 1, 33):
        m = dict(index=0, raw="abcd" * size, elapsed=[1.0] * size)
        if size == 1:
            with pytest.raises(ValueError):
                remote_stream._block(dict(m, index=1), 1, 1, p.count)
        else:
            with pytest.raises(ValueError):
                remote_stream._block(m, 0, 0, p.count)


def test_cli_only_accepts_canonical_streams(monkeypatch):
    stream = Mock(return_value=0)
    monkeypatch.setattr(bench_stream, "stream", stream)
    start = "--port COM8 --baud 115200 --isolated --internal FTACV".split()
    flags = "--ft 5 128 2 12".split()
    for args in [
        flags,
        ["--stream"],
        ["--stream", *flags, "--width", "12"],
        ["--stream", *flags, "--points", "30"],
        ["--stream", *flags, "--stop-after", "50"],
        ["--stream", "--ft", "2", "128", "2", "12"],
    ]:
        with pytest.raises(SystemExit):
            main(start + args)
    stream.assert_not_called()
    assert main(start + ["--stream", *flags]) == 0
    stream.assert_called_once_with("COM8", 1 / 640, 8192, internal=settings())


def test_both_ends_recognise_the_same_turn_without_changing_any_adc_row(monkeypatch):
    p, rows, port = capture(monkeypatch, fail="turn")
    trace, data, *_ = take(p, rows)
    assert b"".join(raw for raw, _ in data) == port.blob
    assert trace["series"]["state"] == "complete"
    stop = trace["stop"]
    assert stop["ft_turn"]["repeat_at"] == 4097 and stop["excess_bytes"] == 2
    assert stop["trailing_bytes"] == 13 and stop["marker_bytes"] == 11
    wrong = deepcopy(rows)
    wrong[-1]["stop"]["ft_turn"]["repeated"] += 1
    with pytest.raises(ValueError, match="两端"):
        take(p, wrong)
    missing = deepcopy(rows)
    del missing[-1]["stop"]["ft_turn"]
    with pytest.raises(ValueError, match="两端"):
        take(p, missing)


def test_extra_overloaded_word_is_not_a_turn(monkeypatch):
    p, rows, port = capture(monkeypatch, fail="bad_turn")
    assert rows[-1]["state"] == "review" and "FTACV 末端原码" in rows[-1]["error"]
    assert "ft_turn" not in rows[-1]["stop"]
    assert rows[-1]["stop"]["excess_bytes"] == 2
    assert port.stops == 2 and rows[-1]["closed"] and rows[-1]["exit_sequence"] == "sent"
