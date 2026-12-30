"""Finite dual-channel measurements with a synthetic instrument and a real pipe parser."""

import struct
from dataclasses import asdict

import numpy as np
import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab import __version__
from voltlab.acquisition import chi660, dummy
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.fft_adc import target

from .test_remote_stream import PORT, receive

RATIO = single(1.00016)
COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0)
SECOND = dict(channel=2, span=10.0, zero=0.0, gain=1.0)
DEFAULT = dict(method="IMPE", frequency=2000, up=False, step_mv=5)
TIMED = dict(method="IMPT", frequency=5000, windows=5)
FW = dict(version="22.02", revision="2022-10-11")


def point(plan, angle=0.0, bad=0, *, external=False):
    spec = plan.channel(COEFF, SECOND, external=external)
    f, dt, div, s, a = spec.window().settings[0]
    c = target(plan.method, sp.N, f, dt)[0] + bad
    phase = 2 * np.pi * c * np.arange(sp.N) / sp.N

    def block(v):
        counts = np.rint((32768 + v * 32768 / 10) * div).astype("<u4")
        return counts.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    return (
        struct.pack("<HHI", 32943, 32593, 32768 * sp.N)
        + block(-0.005 / 1000 / s * np.sin(phase - angle))
        + block(0.005 * a * np.sin(phase))
    )


class Peer(Replies):
    def __init__(self, plan, raw, n=None, fail=None):
        data = []
        for cmd, _ in plan.setup(RATIO):
            check = (32768 * 50000).to_bytes(4, "little") if cmd == dummy.CHECK else b""
            data.append((cmd, check))
        for i, x in enumerate(plan.positions()):
            if n is not None and i >= n:
                break
            for cmd, _ in plan.steps(i, x, RATIO):
                if cmd[:2] != b"c\0":
                    data.append((cmd, b""))
                elif cmd[28:30] == b"\0\0":
                    data.append((cmd, raw[:8]))
                    if fail == "pilot":
                        break
                else:
                    data.append((cmd, raw[8:]))
        data.extend((cmd, b"") for cmd, _ in plan.finish())
        super().__init__([(b"\x55\xaa" + cmd, reply) for cmd, reply in data])


def execute(monkeypatch, peer, plan, trace, points, stop=None):
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    sp.execute(
        chi660.Link(peer, trace),
        plan,
        RATIO,
        [COEFF, None, SECOND],
        lambda s: None,
        lambda data, t: points.append(data),
        lambda: len(points) == stop,
        preflight=dummy.preflight,
        check=dummy.CHECK,
    )


def test_overload_stops_the_we1_pilot_before_native_downshift():
    assert sp.pilot_code(4, 2.25, -2.25) == 3
    assert sp.pilot_code(4, 0.001, -0.001) == 4
    p = sp.Check("IMPE", 2361, 5, 5, True, amplitude_mv=2, automatic=True)
    coeff = dict(zero=0.0, gain=1.0)
    spec = p.channel(coeff, coeff, external=True)
    with pytest.raises(IOError, match="超过"):
        spec.pilot(struct.pack("<HHI", 32768 + 7373, 32768 - 7373, 32768 * sp.N))
    with pytest.raises(ValueError, match="信号缺失"):
        spec.pilot(struct.pack("<HHI", 32768, 32768, 32768 * sp.N))


def test_native_dds_clock_uses_synthesized_float32_and_legacy_words():
    for hz, (lo, hi, ticks) in sp.CLOCKS.items():
        word, _, t = sp.fft_clock.fixed(hz)
        assert (word % 16384, word // 16384, t) == (lo, hi, ticks)
    for hz, expected, ticks in ((2007, 10775, 146), (2361, 12675, 238), (6577, 35310, 245)):
        word, _, t = sp.fft_clock.fixed(hz)
        assert (word, t) == (expected, ticks)
    for invalid in (1000, 10000, True, 2361.0, 2361.5):
        with pytest.raises(ValueError):
            sp.fft_clock.fixed(invalid)


@pytest.mark.parametrize("f", sp.CLOCKS)
@pytest.mark.parametrize("settings", [DEFAULT, dict(DEFAULT, step_mv=2, up=True), TIMED])
@pytest.mark.parametrize("stop", [None, 2])
def test_complete_and_stop(monkeypatch, settings, f, stop):
    plan = dummy.resolve(dict(settings, frequency=f))
    raw = point(plan, 0.1)
    trace, pts = {}, []
    peer = Peer(plan, raw, n=stop)
    execute(monkeypatch, peer, plan, trace, pts, stop)
    assert not peer.steps and trace["exit_sequence"] == "sent"
    assert trace["series"]["state"] == ("cancelled" if stop else "complete")
    assert pts == [raw] * (stop or plan.count) and trace["dac"] == plan.verification(RATIO)
    assert all(x["slot"] != 2 for x in trace["steps"])
    s = sp.Input(**trace["series"]["spec"])
    pkt, pilot = s.sample(raw, 1)
    assert pkt.values == pytest.approx((1000 * np.cos(0.1), 1000 * np.sin(0.1)), abs=0.004)
    assert pilot[0] > 0 > pilot[1] and not pilot[2]


@pytest.mark.parametrize("fail", ["pilot", "corrupt", "over", "short"])
def test_no_retry_at_malformed_data(monkeypatch, fail):
    plan = dummy.resolve(DEFAULT)
    raw = point(plan)
    if fail == "pilot":
        raw = b"\xff\xff" + raw[2:]
    if fail == "corrupt":
        raw = raw[:-3] + b"\xff" * 3
    if fail == "over":
        raw = raw[:8] + b"\0" * 3 + raw[11:]
    if fail == "short":
        raw = raw[:-3]
    peer = Peer(plan, raw, n=1, fail=fail)
    trace, pts = {}, []
    with pytest.raises((ValueError, OSError)):
        execute(monkeypatch, peer, plan, trace, pts)
    assert not pts and trace["series"]["state"] == "interrupted"
    assert trace["exit_sequence"] == ("pending" if fail == "short" else "sent")
    assert sum(a["slot"] == 99 for a in trace["steps"]) == (1 if fail == "pilot" else 2)


def test_no_out_of_scope_impedance_parameters():
    for fields in (
        dict(frequency=1000),
        dict(frequency=True),
        dict(up=1),
        dict(step_mv=0.5),
        dict(width=1),
        dict(method="IMP"),
    ):
        with pytest.raises(ValueError):
            dummy.resolve(dict(DEFAULT, **fields))
    with pytest.raises(ValueError):
        dummy.resolve(dict(TIMED, windows=999))
    p = dummy.resolve(DEFAULT)
    with pytest.raises(ValueError):
        p.channel(COEFF, dict(SECOND, gain=1.2))
    with pytest.raises(OSError):
        p.channel(COEFF, SECOND).sample(point(p, bad=1), 1)


@pytest.mark.parametrize("request_settings", [DEFAULT, TIMED])
def test_large_remote_record_exactly_one_event_per_window(request_settings):
    plan = dummy.resolve(request_settings)
    spec = plan.channel(COEFF, SECOND)
    raw = point(plan)
    chk = dummy.preflight((32768 * 50000).to_bytes(4, "little"), COEFF, plan.mv)
    args = dict(internal=request_settings, dt=plan.interval, count=plan.count)
    rows = [
        dict(
            event="hello",
            version=__version__,
            port=PORT,
            interval=plan.interval,
            points=plan.count,
            internal=request_settings,
        ),
        dict(event="ready", firmware=FW, spec=asdict(spec), dac=plan.verification(RATIO)),
        *(dict(event="point", raw=raw.hex(), index=i, elapsed=1.4 * (i + 1)) for i in range(plan.count)),
        dict(
            event="done",
            state="complete",
            exit_sequence="sent",
            count=plan.count,
            closed=True,
            connection_check=chk,
        ),
    ]
    trace, pts, specs, _ = receive(rows, **args)
    assert trace["closed"] and specs == [spec] and len(pts) == plan.count and pts[0][0] == raw
    rows[1]["dac"]["dc"][0][0] += 1
    with pytest.raises(ValueError, match="系数"):
        receive(rows, **args)
    rows[1]["dac"] = plan.verification(RATIO)
    rows[1]["spec"]["second_gain"] = 0.1
    with pytest.raises(ValueError):
        receive(rows, **args)


def test_cli_rejects_inconsistent_spectral_choices(monkeypatch):
    monkeypatch.setattr(dummy, "acquire", lambda *a, **kw: pytest.fail("no device access"))
    for argv in (
        ["IMPE", "--direction", "up"],
        ["IMPE", "--step-mv", "5"],
        ["IMPT"],
        ["IMPT", "--points", "5", "--direction", "down"],
        ["IMPT", "--points", "3"],
    ):
        with pytest.raises(SystemExit):
            main(
                [
                    "--port",
                    PORT,
                    "--isolated",
                    "--baud",
                    "115200",
                    "--frequency",
                    "5000",
                    "--internal",
                    *argv,
                ]
            )


def test_gain_is_applied_to_voltage_input_only():
    plan = dummy.resolve(TIMED)
    initial = [packet for packet, _ in plan.setup(RATIO)]
    assert sp._packet(123, 0, 1, 1) in initial
    assert sp._packet(8, 0, 0, 1) not in initial
    assert all(cmd[:2] not in (b"\x02\0", b"\x08\0") for cmd, _ in plan.steps(0, 0, RATIO))
    s = plan.channel(COEFF, SECOND)
    assert s.window().settings[0][-1] == 100
    # The wrong routing can pass the absolute current test but not this span.
    with pytest.raises(IOError, match="峰峰"):
        s.pilot(struct.pack("<HHI", 35120, 30410, sp.N * 32768))
