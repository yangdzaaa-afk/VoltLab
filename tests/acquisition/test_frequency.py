"""Fixed-range frequency sweeps, including the analog crossover."""

from dataclasses import asdict

import numpy as np
import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab import __version__
from voltlab.acquisition import chi660, dummy
from voltlab.acquisition.checks import frequency as fr
from voltlab.acquisition.checks import lockin
from voltlab.acquisition.checks import spectral as sp
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.fft_adc import target

from .test_remote_stream import PORT, receive
from .test_spectral import FW, RATIO

CAL = [
    dict(
        channel=i // 2 + 1,
        span=(2.5 if i % 2 else 10.0),
        zero=single(0.002 + 0.001 * i),
        gain=single(0.988 + 0.005 * i),
    )
    for i in range(4)
]
TEST = (32768 * 50000).to_bytes(4, "little")


def settings(band):
    return dict(method="IMP", low=band[0], high=band[1], density=band[2])


def waveform(spec, i, angle=0.01):
    tone = spec.tone(i)
    if tone.integrated:

        def quarters(a, b, zero, gain):
            parts = (a + b, a - b, -a - b, -a + b)
            total = tone.divider * tone.cycles * tone.n // 4
            return b"".join(
                round((32768 + (val * gain + zero) * 32768 / 10) * total).to_bytes(6, "little")
                for val in parts
            )

        return (
            quarters(-0.05 * np.cos(angle), 0.05 * np.sin(angle), spec.adc_zero, spec.adc_gain)
            + quarters(0.5, 0, spec.second_zero, spec.second_gain)
            + bytes([129, 127])
        )
    window = spec.window(i)
    f, dt, div, s, a = window.settings[0]
    n = window.n
    c = target("IMP", n, f, dt)[0]
    phase = 2 * np.pi * c * np.arange(n) / n

    def block(x, z, g):
        v = (x * g + z) * 32768 / window.full_scale
        counts = np.rint((32768 + v) * div).astype("<u4")
        return counts.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    current = block(-0.005 / 1000 / s * np.sin(phase - angle), window.adc_zero, window.adc_gain)
    voltage = block(0.005 * a * np.sin(phase), window.second_zero, window.second_gain)
    if n == 1024:
        return b"".join(current[j : j + 3] + voltage[j : j + 3] for j in range(0, len(current), 3))
    return current + voltage


def simulate(monkeypatch, p, trace, received, stop=None, fail=None):
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    spec = p.from_adc(CAL)
    tx = [
        (k, TEST if k == dummy.CHECK else b"\xd4\0" if k == lockin.WAVE_QUERY else b"")
        for k, _ in p.setup(RATIO)
    ]
    for i, x in enumerate(p.positions()):
        if stop and i >= stop:
            break
        raw = waveform(spec, i + 1)
        if fail == "short":
            raw = raw[:-2]
        elif fail == "invalid":
            raw = b"\xff" * 3 + raw[3:]
        elif fail == "current":
            raw = b"\x00" * 3 + raw[3:]
        for cmd, _ in p.steps(i, x, RATIO):
            tx.append((cmd, raw if cmd[:2] in (b"c\0", b"d\0", b"5\0") else b""))
        if fail:
            break
    tx.extend((k, b"") for k, _ in p.finish(stop if stop else 1 if fail else p.count))
    peer = Replies([(b"\x55\xaa" + cmd, reply) for cmd, reply in tx])
    sp.execute(
        chi660.Link(peer, trace),
        p,
        RATIO,
        CAL,
        lambda s: None,
        lambda raw, t: received.append(raw),
        lambda: len(received) == stop,
        preflight=dummy.preflight,
        check=dummy.CHECK,
    )
    assert not peer.steps


@pytest.mark.parametrize("band", fr.BANDS)
@pytest.mark.parametrize("stop", [None, 2])
def test_numeric_sweep(monkeypatch, band, stop):
    p = dummy.resolve(settings(band))
    trace, pts = {}, []
    simulate(monkeypatch, p, trace, pts, stop)
    assert trace["exit_sequence"] == "sent" and not any(row["slot"] == 2 for row in trace["steps"])
    assert len(pts) == (stop or p.count)
    assert sum(row["slot"] in (99, 100, 53) for row in trace["steps"]) == len(pts)
    assert trace["series"]["state"] == ("cancelled" if stop else "complete")
    assert trace["dac"] == p.verification(RATIO)
    spec = fr.Input(**trace["series"]["spec"])
    assert spec == p.from_adc(CAL)
    assert np.all(np.diff(list(p.positions())) < 0)
    for i, raw in enumerate(pts, 1):
        pkt, pilot = spec.sample(raw, i)
        assert not pilot and pkt.auxiliary[0] == p.tones[i - 1].frequency
        assert spec.calibration(i)[0] == (2.5 if pkt.auxiliary[0] > 10000 else 10)
        tone = p.tones[i - 1]
        assert (
            spec.frame_size(i)
            == len(raw)
            == (50 if tone.integrated else 6144 if tone.interleaved else 12288)
        )
        if tone.integrated:
            assert len(pkt.counts) == 8
            assert pkt.auxiliary[5:8] == (0, 0, 0)
            with pytest.raises(ValueError, match="没有 FFT 窗"):
                spec.window(i)
        assert pkt.values == pytest.approx(
            (1000 * np.cos(0.01), 1000 * np.sin(0.01)),
            abs=0.08 if tone.interleaved or tone.integrated else 0.01,
        )


@pytest.mark.parametrize("fault", ["invalid", "short", "current"])
def test_no_retry(monkeypatch, fault):
    trace, pts = {}, []
    with pytest.raises((ValueError, OSError)):
        simulate(monkeypatch, fr.Sweep(100, 80000, 10), trace, pts, fail=fault)
    assert not pts and trace["series"]["state"] == "interrupted"
    assert trace["exit_sequence"] == ("pending" if fault == "short" else "sent")
    assert sum(s["slot"] == 99 for s in trace["steps"]) == 1


@pytest.mark.parametrize(
    "band",
    [
        fr.BANDS[3],
        (100, 1000, 10),
        (100, 5000, 5),
        (100, 80000, 10),
        (0.1, 1, 5),
        (1, 1000, 5),
        (0.1, 80000, 10),
    ],
)
def test_remote_crossing(band):
    req = settings(band)
    p = dummy.resolve(req)
    spec = p.from_adc(CAL)
    if band == fr.BANDS[3]:
        assert [spec.calibration(i)[0] for i in (1, 2, 3)] == [2.5, 2.5, 10]
        assert [t.frequency for t in p.tones] == [12597.6279296875, 10009.6689453125, 7944.181640625]
    elif p.low < 100:
        assert p.tones[-1].integrated
    else:
        assert p.tones[-1].frequency == 97.65625 and p.tones[-1].prescale == 10
        assert p.tones[-1].synthesized == 5242 * 50_000_000 / (10 * (1 << 28))
    check = dummy.preflight(TEST, CAL[0], 0)
    args = dict(internal=req, dt=p.interval, count=p.count)
    rows = [
        dict(event="hello", version=__version__, port=PORT, interval=1.0, points=p.count, internal=req),
        dict(event="ready", firmware=FW, spec=asdict(spec), dac=p.verification(RATIO)),
        *(
            dict(event="point", raw=waveform(spec, i + 1).hex(), index=i, elapsed=(i + 1) * 2.2)
            for i in range(p.count)
        ),
        dict(
            event="done",
            state="complete",
            exit_sequence="sent",
            count=p.count,
            closed=True,
            connection_check=check,
            wave=dict(selected=212, previous=212, replies=[]) if p.low < 100 else None,
        ),
    ]
    t, pts, specs, _ = receive(rows, **args)
    assert t["closed"] and len(pts) == p.count and specs == [spec]
    if p.low < 100:
        for bad in (
            None,
            {},
            dict(previous=3, selected=212, replies=[87], verified=212),
            dict(previous=950, selected=212, verified=950, replies=[87, 87]),
        ):
            rows[-1]["wave"] = bad
            with pytest.raises(ValueError, match="正弦表"):
                receive(rows, **args)
        rows[-1]["wave"] = dict(previous=950, selected=212, verified=212, replies=[87, 87])
        slots = [i for i, tone in enumerate(p.tones, 1) if tone.integrated]
        timing = dict(echoes=[[38, 117, 120, 2, 2.3]], phase=[[60 + k, 990.0, 1, 1010.0] for k in slots])
        rows[-1]["communication"] = timing
        assert receive(rows, **args)[0]["communication"] == timing
        timing["phase"].pop()
        with pytest.raises(ValueError, match="计时"):
            receive(rows, **args)
        del rows[-1]["communication"]
    if "prescale" in rows[1]["dac"]:
        j = next(i for i, tone in enumerate(p.tones) if tone.prescale == 10)
        rows[1]["dac"]["prescale"][j] = 1
        with pytest.raises(ValueError, match="时钟"):
            receive(rows, **args)
        rows[1]["dac"] = p.verification(RATIO)
        data = rows[-2]["raw"]
        rows[-2]["raw"] = data + data
        with pytest.raises(ValueError, match="长度异常"):
            receive(rows, **args)
        rows[-2]["raw"] = data
    if "integrations" in rows[1]["dac"]:
        rows[1]["dac"]["integrations"][-1][1] += 1
        with pytest.raises(ValueError, match="时钟"):
            receive(rows, **args)
        rows[1]["dac"] = p.verification(RATIO)
    rows[1]["dac"]["clocks"][0][1] += 1
    with pytest.raises(ValueError, match="时钟"):
        receive(rows, **args)
    rows[1]["dac"] = p.verification(RATIO)
    rows[1]["spec"]["narrow_i_gain"] = 0.83
    with pytest.raises(ValueError):
        receive(rows, **args)


def test_custom_mid_honors_synthesized_floor_and_original_tail():
    from voltlab.acquisition import external_impedance

    cfg = settings((250, 850, 7))
    with pytest.raises(ValueError):
        dummy.resolve(cfg)
    plan = external_impedance.resolve(dict(cfg, amplitude_mv=2))
    assert list(plan.positions()) == [717.7734375, 517.578125, 371.09375, 268.5546875]
    native = fr.Sweep(100, 850, 7)
    assert plan.tones == native.tones[:4]
    assert plan.finish() == native.finish(4)
    assert native.tones[4].synthesized < plan.low
    assert all(t.interleaved and t.size == 6144 for t in plan.tones)
    # Bin 128 is plotted at 625 Hz but the synthesizer is slightly below that.
    edge = fr.Sweep(100, 1000, 69).tones[14]
    assert edge.frequency == 625 and edge.synthesized < 625
    assert fr.Sweep(625, 1000, 69).count == 14
    for density, bins in fr.MID_BINS.items():
        assert list(fr.Sweep(100, 1000, density).positions()) == [k * 5000 / 1024 for k in bins]
    dense = list(fr.Sweep(100, 230, 100).positions())
    assert len(dense) == 37 > len(set(dense))
    assert external_impedance.resolve(dict(cfg, automatic=True)).tones == plan.tones
    for patch in (dict(low=700), dict(automatic=1), dict(low=250.0), dict(density=101)):
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(cfg, **patch))


def test_custom_split_preserves_native_endpoint_and_internal_scope():
    from voltlab.acquisition import external_impedance

    cfg = settings((4200, 9800, 15))
    with pytest.raises(ValueError):
        dummy.resolve(cfg)
    plan = external_impedance.resolve(dict(cfg, amplitude_mv=2))
    assert plan.count == 6 and plan.tones[0].frequency == 9994.9541015625
    assert plan.tones[-1].frequency == 4643.38818359375
    assert all(t.frequency > 1000 and not t.high for t in plan.tones)
    assert all(t.high for t in external_impedance.resolve(settings((68000, 73000, 100))).tones)
    for b in (
        (4200, 4201, 2),
        (4200, 9800, 101),
        (4200, 9800, 7.0),
        (500, 7500, 7),
        (4200, 13000, 15),
        (4200, True, 8),
        (10001, 81000, 7),
    ):
        with pytest.raises(ValueError):
            external_impedance.resolve(settings(b))
    for patch in (dict(automatic=True), dict(amplitude_mv=3), dict(surprise=True)):
        with pytest.raises(ValueError):
            external_impedance.resolve(dict(cfg, **patch))
    with pytest.raises(ValueError):
        external_impedance.resolve(cfg, points=5)


def test_reject_extra_parameters(monkeypatch):
    p = fr.Sweep(*fr.BANDS[0])
    with pytest.raises(ValueError):
        p.from_adc(CAL[::-1])
    args = settings(fr.BANDS[0])
    for bad in [
        dict(low=100),
        dict(density=10.0),
        dict(high=999999),
        dict(direction="down"),
        dict(amplitude=10),
    ]:
        with pytest.raises(ValueError):
            dummy.resolve(dict(args, **bad))
    monkeypatch.setattr(dummy, "acquire", lambda *args, **kw: pytest.fail("no device access"))
    for extra in [
        [],
        ["--band", "2000", "80000", "5"],
        ["--band", "2000", "5000", "10", "--direction", "up"],
    ]:
        with pytest.raises(SystemExit):
            main(["--internal", "IMP", "--port", PORT, "--baud", "115200", "--isolated", *extra])


@pytest.mark.parametrize("invalid", [None, -10, float("nan"), float("inf"), True, "1000", 90001, 1250.0])
def test_first_byte_time_is_bounded(invalid):
    plan = fr.Sweep(1, 10, 10)
    timing = fr.communication(
        [
            dict(slot=53, first_ms=invalid, chunks=2, ms=1175.5, complete=True),
            dict(slot=53, complete=False),
        ]
    )
    with pytest.raises(ValueError, match="计时"):
        fr.validate_communication(timing, 1, plan)


@pytest.mark.parametrize("band", [(1, 10, 10), (0.1, 80000, 10), (12000, 80000, 10)])
def test_first_switch_settling(monkeypatch, band):
    plan = fr.Sweep(*band)
    calls, zero_waits = [], []
    request = chi660.Link.request

    def capture(link, packet, **kw):
        if packet[:2] == b"\x78\0":
            calls.append(kw["wait_ms"])
        if packet == sp.ZERO:
            zero_waits.append(kw["wait_ms"])
        return request(link, packet, **kw)

    monkeypatch.setattr(chi660.Link, "request", capture)
    trace = {}
    simulate(monkeypatch, plan, trace, [])
    expected = [5] * (plan.count + 1)
    for i, tone in enumerate(plan.tones):
        if not tone.high:
            expected[i + 1] = 15
            break
    assert calls == expected
    assert zero_waits[0] == 42 and all(ms == 2 for ms in zero_waits[1:])
    assert len(
        fr.validate_communication(fr.communication(trace["steps"]), plan.count, plan)["phase"]
    ) == sum(t.integrated for t in plan.tones)


@pytest.mark.parametrize("valid", [True, False])
def test_exit_before_a_sweep(monkeypatch, valid):
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    p = fr.Sweep(1, 100, 10)
    prefix = p.setup(RATIO)[:13]
    assert all(fr.Sweep(*band).setup(RATIO)[:13] == prefix for band in fr.BANDS)
    assert prefix[-1][0] == dummy.CHECK
    raw = TEST if valid else bytes(4)
    tx = [(k, raw if k == dummy.CHECK else b"") for k, _ in (*prefix, *p.finish(0))]
    assert not any(int.from_bytes(k[:2], "little") in (2, 23, 53, 67, 99, 100) for k, _ in tx)
    peer = Replies([(b"\x55\xaa" + cmd, reply) for cmd, reply in tx])
    trace = {}

    def check():
        sp.connection_test(
            chi660.Link(peer, trace), p, RATIO, CAL, preflight=dummy.preflight, check=dummy.CHECK
        )

    if valid:
        check()
    else:
        with pytest.raises(IOError, match="启动前"):
            check()
    assert not peer.steps and trace["exit_sequence"] == "sent"
    assert trace["connection_check"]["passed"] == valid and "series" not in trace


@pytest.mark.parametrize(
    "other",
    [
        [],
        ["--isolated"],
        ["--isolated", "--baud", "9600"],
        ["--isolated", "--baud", "115200", "--ocpt"],
        ["--isolated", "--baud", "115200", "--points", "2"],
    ],
)
def test_check_only_rejects_mixed_modes(monkeypatch, other):
    monkeypatch.setattr(dummy, "isolated", lambda *a, **kw: pytest.fail("no serial access"))
    with pytest.raises(SystemExit):
        main(["--imp-check", "--port", PORT, *other])


def test_json_empty_gain_table_keeps_scalar_sweep_identity():
    original = dummy.resolve(settings(fr.BANDS[3])).from_adc(CAL)
    fields = asdict(original)
    fields["manual_codes"] = []
    assert fr.Input(**fields) == original
    for invalid in (None, False, 0, "", {}, [4] * 11):
        fields["manual_codes"] = invalid
        with pytest.raises(ValueError, match="分频段灵敏度"):
            fr.Input(**fields)
