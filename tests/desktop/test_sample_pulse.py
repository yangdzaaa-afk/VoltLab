"""Ordinary sample pulse scans via the desktop API and USB byte transcript."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sessions, worklist


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="Pulse", samples=rows))
    assert g["steps"][0]["plan"]["program"]["control"] == "pulse-scan"
    assert not calls
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    ("method", "fields"),
    [
        ("swv", {}),
        ("dpv", {}),
        ("dnpv", {}),
        ("npv", {}),
        ("dnpv", {"open1": "on"}),
        ("dnpv", dict(period="50", width1="10", width2="9", sample="0.5", open1="on")),
    ],
)
def test_complete(api, sample, method, fields):
    row = experiment(method, qt="0.06", **fields)
    g, p = prepare(api, sample, row)
    reviewed = g["steps"][0]["plan"]["program"]
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, out
    wire = sample[0][0]
    assert wire.at == len(wire.events) and wire.monitored
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, o, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "complete" and o["conditionsFrom"] == row
    name, (axis, x, y, _) = items[0]
    assert step["kind"] == axis == "E" and len(x) == 20
    assert name.metadata["样品采集核查"]["stop"]["sent"] == (2 if method == "dnpv" else 0)
    if fields.get("sample") == "0.5":
        assert reviewed["mode"] == 5 and reviewed["frameBytes"] == len(wire.words[0]) == 10
    expected = [1] if fields.get("open1") == "on" else []
    assert reviewed.get("openPhases", []) == expected
    assert name.metadata.get("每周期开路段序号", []) == expected
    assert len(items) == (3 if method == "swv" else 1)
    for nm, (_, xx, yy, _) in items:
        assert np.array_equal(xx, x)
        assert np.array_equal(nm.source["方案折算电位 / V vs. RHE"], x + 0.3)
        assert np.array_equal(nm.source["方案折算电流密度 / (mA/cm²)"], yy * 4000)
        assert sample_bytes._words(nm, len(x), len(wire.words[0])).tobytes() == b"".join(wire.words)
    if method == "swv":
        assert [n.metadata["通道"] for n, _ in items] == ["差值", "正向", "反向"]
        assert np.array_equal(y, (items[1][1][2] - items[2][1][2]).astype("f"))
        assert np.array_equal(items[1][1][2], name.source["采样分量 1 电流 / A"])
        from voltlab.workflow import sample_receipt

        # A corrupted secondary channel must not be masked by the
        # primary raw digest or by equal differences.
        src = items[-1][0].source
        src["原码字节 5–8 / LE"] = src["原码字节 5–8 / LE"].copy()
        src["原码字节 5–8 / LE"][1] += 1
        with pytest.raises(ValueError, match="脉冲原码重算"):
            sample_receipt.inspect(
                g, step, items, o, state, sessions.describe(worklist.record_path(step))
            )


@pytest.mark.parametrize("sample", ["stop", "part_stop"], indirect=True)
def test_partial(api, sample):
    g, p = prepare(api, sample, experiment("swv"))
    first = next_(api, p)
    until = monotonic() + 5
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    assert sample[0][0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, first, stop=True)
    assert out["state"] == "stopped" and not out["error"] and len(sample[0]) == 1, out
    step = worklist.load(g["key"])["steps"][0]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "stopped" and [len(d[1]) for _, d in items] == [4, 4, 4]
    assert items[0][0].metadata["样品采集核查"]["stop"]["sent"] == 2
    assert not api.call("deviceQueueAdvance", p)["ok"]
    if hasattr(sample[0][0], "fragment"):
        from voltlab.workflow import sample_receipt

        trace = items[0][0].metadata["样品采集核查"]
        assert trace["series"]["partial_hex"] == trace["stop"]["partial_hex"] == "34815d10"
        group = worklist.load(g["key"])
        assert group["steps"][1]["state"] == "pending"
        path = worklist.record_path(step)
        settings = sessions.load(path, raw_sample_channels=True)[1]
        for key, value in (("partial_hex", "34815d11"), ("partial_bytes", 3)):
            previous = trace["series"][key]
            trace["series"][key] = value
            with pytest.raises(ValueError):
                sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))
            trace["series"][key] = previous
        for key, value in (("quiet_ms", 33), ("replies", ["unexpected", "aa"]), ("sent", 1)):
            previous = trace["stop"][key]
            trace["stop"][key] = value
            with pytest.raises(ValueError):
                sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))
            trace["stop"][key] = previous
        for phase in ("stop", "series"):
            trace[phase].update(partial_hex="34815d10" * 2, partial_bytes=8)
        with pytest.raises(ValueError, match="采样片段"):
            sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))


@pytest.mark.parametrize("sample", ["overcurrent", "bad_half", "exit"], indirect=True)
def test_bad_channel_or_exit(api, sample):
    g, p = prepare(api, sample, experiment("dpv"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    step, pending = worklist.load(g["key"])["steps"]
    assert pending["state"] == "pending"
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    name, (_, x, _, _) = items[0]
    assert state == "incomplete"
    if len(x) < 20:
        assert (
            len(x) == 4
            and name.metadata["样品采集核查"]["series"]["rejected"]["raw_hex"]
            == sample[0][0].words[4].hex()
        )


@pytest.mark.parametrize("sample", ["part_trip"], indirect=True)
def test_long_window_rejects_first_conversion_before_second_arrives(api, sample):
    row = experiment("dnpv", width1=".95", width2=".8", period="2.1", sample=".3")
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    step, pending = worklist.load(g["key"])["steps"]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    name, (_, x, _, _) = items[0]
    series = name.metadata["样品采集核查"]["series"]
    assert state == "incomplete" and pending["state"] == "pending"
    assert len(x) == 4 and series["rejected"]["component"] == 1
    assert bytes.fromhex(series["rejected"]["raw_hex"]) == (41000 * 150000).to_bytes(5, "little")


@pytest.mark.parametrize(
    ("us", "mode", "count"),
    [(131070, 4, 65535), (131071, 5, 65535), (131072, 5, 65536), (500000, 5, 250000)],
)
def test_double_pulse_window_and_divisor_are_independent(us, mode, count):
    row = experiment("dnpv", width1="1.210007", width2="1.5", period="4.556321", sample=str(us / 1e6))
    native, pr, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    assert native.request[14:16] == mode.to_bytes(2, "little")
    assert native.request[52:56] == count.to_bytes(4, "little")
    assert pr["mode"] == mode and spec.widths == (mode, mode) and spec.divider == count
    row["fields"]["sample"] = "0.500001"
    with pytest.raises(ValueError, match="采样窗"):
        sample_route.resolve(row)


def test_double_pulse_fractional_ms_at_exact_half_of_both_pulses():
    fields = dict(period=".05", width1=".016002", width2=".016002", sample=".008001")
    native, _, _ = sample_route.resolve(experiment("dnpv", **fields))
    assert native.timing.low == 4000
    with pytest.raises(ValueError, match="最短脉宽"):
        sample_route.resolve(experiment("dnpv", **dict(fields, sample=".008002")))


def test_pulse_excursion(api, sample):
    row = experiment("swv", ei="1.00", ef="1.10", amp="50", si="5")
    assert not api.call("deviceQueueReview", dict(title="limit", samples=[row]))["ok"]
    assert not sample[0]


@pytest.mark.parametrize("method", ["dpv", "swv", "npv", "dnpv"])
def test_large_physical_program_not_fixture_size(method):
    row = experiment(method, ei="-2.2", ef="2.8", si="1")
    _, p, _ = sample_route.resolve(row)
    assert p["points"] == 5000 and p["conversions"] == (1 if method == "npv" else 2)


@pytest.mark.parametrize(
    "freq,mode,divisor",
    [
        ("1", 5, 125000),
        ("1.9073486328125", 5, 65536),
        ("83.3525", 4, 1499),
        ("500.5", 3, 249),
        ("1200", 3, 104),
    ],
)
def test_square_window_storage_and_timer(api, sample, freq, mode, divisor):
    from voltlab.experiments import sample_route

    row = experiment("swv", freq=freq)
    native, program, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    assert spec.mode == mode and spec.divider == divisor
    assert program["automatic"] is False and spec.widths == (mode, mode)
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, out
    stored = worklist.load(g["key"])
    step = stored["steps"][0]
    items, settings, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "complete" and len(items) == 3 and settings["conditionsFrom"] == row
    for name, (_, x, y, _) in items:
        assert len(x) == len(y) == 20
        assert name.metadata["输入频率 / Hz"] == float(freq)
        assert (
            name.metadata["定时器折算频率 / Hz"]
            == program["clockHz"]
            == pytest.approx(float(freq), rel=3e-5)
        )
        assert sample_bytes._words(name, len(x), spec.size).tobytes() == b"".join(sample[0][0].words)
    assert np.array_equal(items[0][1][2], (items[1][1][2] - items[2][1][2]).astype("f"))


@pytest.mark.parametrize("freq,mode", [("1200.0063", 1), ("10000", 1), ("10001", 0), ("100000", 0)])
def test_square_buffered_compile_but_no_live_preflight(api, sample, freq, mode):
    from voltlab.experiments.native_program import describe

    row = experiment("swv", freq=freq)
    d = describe(row)
    assert d["primarySlots"] == [22] and d["mode"] == mode and d["readout"] == "buffered"
    result = api.call("deviceQueueReview", dict(title="Buffered", samples=[row]))
    assert not result["ok"] and "快速缓存" in str(result)
    assert not sample[0]


@pytest.mark.parametrize(
    "freq,code,relay",
    [(99.9, 8, 8), (100, 8, 7), (999, 7, 7), (1000, 7, 6), (10000, 6, 5), (100000, 5, 4)],
)
def test_square_sensitivity_is_decoupled_from_relay(freq, code, relay):
    from voltlab.experiments import sample_pulse

    row = experiment("swv", freq=str(freq), sens=f"1e-{code}")
    native = sample_pulse.compile_adc(row, code, ratio=1.0)
    assert int.from_bytes(native.request[18:20], "little") == relay
    assert int.from_bytes(native.setup[2][0][4:6], "little") == relay
    assert int.from_bytes(native.setup[3][0][-2:], "little") == int(code != relay)
    spec = sample_pulse.channel(native, row, dict(zero=0.0, gain=1.0))
    assert spec.sensitivity == pytest.approx(10**-code)


@pytest.mark.parametrize(
    "method,width,period,window,mode,ticks",
    [
        ("dpv", 1000, 10000, 100, 3, 50),
        ("npv", 1001, 10001, 500, 3, 250),
        ("dpv", 1020, 10000, 510, 4, 255),
        ("npv", 3510, 12345, 510, 4, 255),
        ("dpv", 1022, 12300, 511, 4, 255),
        ("npv", 500000, 1100000, 131072, 5, 65536),
        ("dpv", 10000000, 50000000, 5000000, 5, 2500000),
    ],
)
def test_pulse_integration_window(api, sample, method, width, period, window, mode, ticks):
    from voltlab.experiments import sample_route

    row = experiment(method, width=str(width / 1e6), period=str(period / 1e6), sample=str(window / 1e6))
    native, program, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    assert spec.mode == mode and spec.divider == ticks
    assert int.from_bytes(native.request[46:50], "little") == ticks
    assert bool(program.get("correctedWindowUS")) == (window == 510)
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and out["done"] == 1 and not out["error"], out
    first = worklist.load(g["key"])["steps"][0]
    items, settings, state = sessions.load(worklist.record_path(first), raw_sample_channels=True)
    assert state == "complete" and settings["conditionsFrom"] == row
    name, (_, x, y, _) = items[0]
    assert len(x) == len(y) == 20
    assert name.metadata["输入采样窗 / µs"] == window
    assert name.metadata["实际积分窗 / µs"] == program["integrationUS"] == ticks * 2
    assert ("采样窗修正" in name.metadata) == (window == 510)
    assert sample_bytes._words(name, len(x), spec.size).tobytes() == b"".join(sample[0][0].words)


@pytest.mark.parametrize("sample", ["part_trip"], indirect=True)
@pytest.mark.parametrize("freq,width", [("1", 5), ("500.5", 3)])
def test_variable_swv_detects_trip_on_first_half(api, sample, freq, width):
    g, p = prepare(api, sample, experiment("swv", freq=freq))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    first, second = worklist.load(g["key"])["steps"]
    assert second["state"] == "pending"
    items, _, state = sessions.load(worklist.record_path(first), raw_sample_channels=True)
    assert state == "incomplete" and len(items) == 3
    rejected = items[0][0].metadata["样品采集核查"]["series"]["rejected"]
    assert rejected["component"] == 1 and rejected["index"] == 5
    assert len(bytes.fromhex(rejected["raw_hex"])) == width
