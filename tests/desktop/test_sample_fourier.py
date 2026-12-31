"""FTACV: synthetic USB through the sample queue, including Fourier reanalysis."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_sine_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_sequence import sample as sample
from tests.desktop.test_sample_sine import review
from voltlab.experiments import sample_route
from voltlab.workflow import fourier, sample_bytes, sequence_receipt, worklist
from voltlab.workflow.live_readout import LiveReadout


@pytest.mark.parametrize("segments,freq,points", [("1", "50", "128"), ("2", "12.5", "32")])
def test_ft_complete(api, sample, segments, freq, points):
    row = experiment("ftacv", segments=segments, freq=freq, points=points, qt=".08")
    native, program, audit = sample_route.resolve(row)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p), timeout=20)
    assert out["done"] == 1 and not out["error"], (out, api._session.error)
    (wire,) = sample[0]
    assert wire.connected and wire.at == len(wire.events) and wire.monitored
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, o, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and o["conditionsFrom"] == row
    ((name, (axis, x, y, _)),) = items
    assert axis == "E" and len(x) == 8192
    assert all(x[i] == native.grid.potential(i) for i in (0, 1, 4095, 4096, 4097, 8191))
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
    assert sample_bytes._words(name, len(x), 2).tobytes() == b"".join(wire.words)
    assert np.array_equal(name.source["采样分量 1 电流 / A"], y)
    trace = name.metadata["样品采集核查"]
    assert trace["series"]["conversions"] == 8192
    assert trace["wave"]["band"] == 4 and trace["wave"]["selected"] == trace["wave"]["verified"]
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    assert not trace["stop"]["excess_bytes"] and trace["stop"]["sent"] == 2
    assert y[1] < 0 and y[int(points) * 3 // 4] > 0
    values = LiveReadout(None).values(items, dict(method="FTACV"))
    assert values["current"]["value"] == y[-1] and values["potential"]["rhe"] == x[-1] + 0.3
    info = {}
    fourier.update_bench(info, items[0])
    assert info["cycles"] == 8192 // int(points) and info["tail"] == 0 and 74 < info["fundamental"] < 79
    assert fourier.available(items[0])["bands"] == 6


@pytest.mark.parametrize("sample,prefix", [("stop", 0), ("prefix", 1)], indirect=["sample"])
def test_ft_stop_keeps_partial_cycle_not_partial_word(api, sample, prefix):
    g, p = review(api, sample, experiment("ftacv"))
    started = next_(api, p)
    limit = monotonic() + 6
    while not sample[0] and monotonic() < limit:
        sleep(0.004)
    (wire,) = sample[0]
    assert wire.pause.wait(6)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert out["state"] == "stopped" and not out["error"] and out["done"] == 0, out
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending" and wire.at == len(wire.events)
    items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "stopped" and len(items[0][1][1]) == 127
    name = items[0][0]
    assert sample_bytes._words(name, 127, 2).tobytes() == b"".join(wire.words[:127])
    t = name.metadata["样品采集核查"]
    assert t["stop"].get("partial_bytes", 0) == prefix and t["closed"] and t["exit_sequence"] == "sent"
    info = {}
    fourier.update_bench(info, items[0])
    assert info["cycles"] == 3 and info["tail"] == 31


@pytest.mark.parametrize(
    "sample,connected,kept",
    [
        ("id", False, 0),
        ("calibration", False, 0),
        ("profile", True, 0),
        ("current", True, 31),
        ("extra", True, 8192),
    ],
    indirect=["sample"],
)
def test_ft_fault_blocks_next(api, sample, connected, kept):
    from voltlab.workflow import sessions

    g, p = review(api, sample, experiment("ftacv"))
    _, out = finished(api, p, next_(api, p), timeout=20)
    run = api._session
    (wire,) = sample[0]
    assert not out["done"] and out["error"] and not api.call("deviceQueueAdvance", p)["ok"]
    assert run.count == kept and wire.connected == connected, (run.error, run.count)
    assert run.trace["closed"] and worklist.load(g["key"])["steps"][1]["state"] == "pending"
    if not kept:
        assert not getattr(wire, "started", False)
        return
    items, _, state = sessions.load(run.path, raw_sample_channels=True)
    assert state == "incomplete" and len(items) == 1 and len(items[0][1][1]) == kept
    if kept == 31:
        assert run.trace["series"]["rejected"]["index"] == 32
    else:
        assert run.trace["stop"]["excess_bytes"] == 2
        assert run.trace["exit_sequence"] == "pending"


@pytest.mark.parametrize("sample", ["ft-tail"], indirect=True)
@pytest.mark.parametrize("legs", ["1", "2"])
def test_extended_stop_requires_independent_idle_and_unambiguous_count(api, sample, legs):
    from copy import deepcopy

    from voltlab.workflow import sessions

    g, p = review(api, sample, experiment("ftacv", segments=legs))
    _, out = finished(api, p, next_(api, p), timeout=20)
    run = api._session
    (wire,) = sample[0]
    t = run.trace
    assert t["closed"] and t["exit_sequence"] == "sent", (run.error, t.get("stop"))
    assert t["stop"]["trailing_bytes"] == 16 + 2 * int(legs)
    assert wire.at == len(wire.events)
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending"
    if legs == "2":
        assert out["error"] and not out["done"] and "转折位置" in run.error
        items, _, state = sessions.load(run.path, raw_sample_channels=True)
        assert state == "incomplete" and len(items[0][1][1]) == 8192
        assert sample_bytes._words(items[0][0], 8192, 2).tobytes() == b"".join(wire.words)
        return
    assert not out["error"] and out["done"] == 1, run.error
    items, options, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "complete" and len(items[0][1][1]) == 8192
    from voltlab.acquisition import trailer
    from voltlab.acquisition.checks import ft_scan

    native = sample_route.resolve(options["conditionsFrom"])[0]
    assert ft_scan.idle_confirmed(native, t)
    for key, value in (
        ("before_esc", 1),
        ("after_esc", [0, 0]),
        ("quiet_ms", 200),
        ("tail_hex", "00" * 18),
    ):
        corrupt = deepcopy(t)
        corrupt["stop"][key] = value
        assert not ft_scan.extended_boundary(native, corrupt, trailer.inspect(corrupt["stop"]))
    corrupt = deepcopy(t)
    corrupt["steps"][-1]["echo"][1]["rx"] = "55"
    assert not ft_scan.idle_confirmed(native, corrupt)


def test_ft_wire_limits_and_native_rounding():
    from voltlab.acquisition.checks import ft_scan
    from voltlab.experiments.native_program import describe

    with pytest.raises(ValueError, match="单精度"):
        sample_route.resolve(experiment("ftacv", ei=".30", ef=".31"))
    with pytest.raises(ValueError, match="空隙"):
        sample_route.resolve(experiment("ftacv", amp="44.5"))
    for fields in (
        dict(total="65536", points="256", sens="1e-12", freq=".1"),
        dict(total="32768", points="4", sens="1e-1", freq="50"),
    ):
        row = experiment("ftacv", ei=".3", ef=".310001", **fields)
        native, pr, audit = sample_route.resolve(row)
        assert pr["points"] == int(fields["total"])
        assert pr["periodPoints"] == int(fields["points"])
        assert pr["clockHz"] == pytest.approx(float(fields["freq"]), rel=0.001)
        info = describe(row, coeff=dict(ratio=1.0, waveFactor=1.0))
        assert info["bodySha256"] == pr["requestSha256"]
        assert info["waveformSha256"] == ft_scan.waveform(native, 1.0).digest
        with pytest.raises(ValueError, match="第一通道"):
            sample_route.channel(native, audit, dict(span=10, channel=2, zero=0.0, gain=1.0))
