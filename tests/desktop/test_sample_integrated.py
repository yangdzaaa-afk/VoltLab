"""IPAD ordinary sample programs, protection and stored charge semantics."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_chrono_pulse import prepare
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments import sample_route
from voltlab.reporting.live_current import snapshot
from voltlab.workflow import sample_bytes, sequence_receipt, worklist
from voltlab.workflow.live_readout import LiveReadout


@pytest.mark.parametrize(
    "start,qt,scales", [(".31512", ".08", "1"), (".22", "0", "1"), (".31512", ".08", "3")]
)
def test_ipad(api, sample, start, qt, scales):
    row = experiment("ipad", ei=start, qt=qt, scales=scales)
    native, program, audit = sample_route.resolve(row)
    assert program["connectedV"] == (0.0151 if start == ".31512" else -0.08)
    assert program["requestedLevelsV"][1:] == [0.15, -0.1181, -0.065, 0.18357, -0.11746]
    assert native.request[4 + 280] == int(start == ".22")
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], (out, api._session.error)
    (wire,) = sample[0]
    assert wire.at == len(wire.events) and bool(wire.monitored) == (qt != "0")
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    ((name, (axis, x, y, _)),) = items
    trace = name.metadata["样品采集核查"]
    assert axis == "t" and list(x) == [single((j + 1) * native.timing.interval) for j in range(10)]
    assert trace["series"]["conversions"] == 30 and trace["stop"]["sent"] == 2
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    assert sample_bytes._words(name, 10, 8).tobytes() == b"".join(wire.words)
    src = name.source
    assert np.array_equal(src["积分平均电流 / A"], y)
    assert np.array_equal(src["方案折算电流密度 / (mA/cm²)"], y * 4000)
    assert np.all(src["上限检测电流 / A"] > y) and np.all(src["下限检测电流 / A"] < y)
    assert np.array_equal(src["各窗累计电量 / C"], np.cumsum(y * program["integrationS"]))
    assert not np.array_equal(src["整周期折算电量 / C"], src["各窗累计电量 / C"])
    values = LiveReadout(None).values(items, dict(method="IPAD"))
    assert values["current"]["windowMean"] and values["current"]["value"] == y[-1]
    assert values["charge"]["kind"] == "window_sum"
    assert values["charge"]["value"] == src["各窗累计电量 / C"][-1]
    if scales == "3":
        view = snapshot(program, items[0], 0)
        assert view["fractions"] == [0.01, 0.1, 1] and view["fullScale"] == 0.01
        assert view["last"] == [x[-1], y[-1]]
    else:
        assert "currentScales" not in program


def test_ipad_scales_legacy_and_unchanged_adc():
    row = experiment("ipad")
    row["fields"].pop("scales")
    old, legacy, _ = sample_route.resolve(row)
    assert "currentScales" not in legacy
    for scales in ("1", "2", "3"):
        row["fields"]["scales"] = scales
        native, program, _ = sample_route.resolve(row)
        assert native == old
        assert program.get("currentScales", 1) == int(scales)
        assert {
            k: v for k, v in program.items() if k not in ("currentScales", "nominalFullScaleA")
        } == legacy
    row["fields"]["scales"] = "4"
    with pytest.raises(ValueError):
        sample_route.resolve(row)


@pytest.mark.parametrize(
    "sample", ["overcurrent", "ipad_low", "ipad_mean", "part_trip", "bad_half", "exit"], indirect=True
)
def test_ipad_protection(api, sample, request):
    g, p = prepare(api, sample, experiment("ipad"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    s = api._session.trace["series"]
    assert api._session.trace["closed"]
    fault = request.node.callspec.params["sample"]
    if fault != "exit":
        assert s["received"] == 4 and s["rejected"]["index"] == 5
        if fault == "part_trip":
            assert len(s["rejected"]["raw_hex"]) == 4 and s["rejected"]["component"] == 1
        assert api._session.trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("sample", ["part_stop"], indirect=True)
def test_ipad_cancel(api, sample):
    g, p = prepare(api, sample, experiment("ipad"))
    first = next_(api, p)
    until = monotonic() + 5
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    (wire,) = sample[0]
    assert wire.ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, first, stop=True)
    assert out["state"] == "stopped" and not out["error"], out
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, _, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "stopped" and len(items[0][1][1]) == 4
    assert items[0][0].metadata["样品采集核查"]["series"]["partial_hex"] == wire.fragment.hex()
    assert g["steps"][1]["state"] == "pending"


def test_ipad_request_and_limits():
    from voltlab.experiments.native_program import compile_requests

    for code in range(1, 13):
        row = experiment("ipad", forward=".15", backward=".83", repeat="65535", sens=f"1e-{code}")
        n, p, a = sample_route.resolve(row)
        assert n.timing.low == 65534 and p["points"] == 65535 and n.request[248] == min(code, 9)
        assert n.request[250] == int(code == 12)
        assert compile_requests(a)["primarySlots"] == [85]
    with pytest.raises(ValueError, match="16 位"):
        sample_route.resolve(experiment("ipad", forward=".151", backward=".83"))


def test_mismatched_quiet_phase_never_advances(api, sample, monkeypatch):
    from voltlab.workflow import sample_receipt

    original = sample_receipt.inspect

    def alter(group, step, items, opts, state, summary):
        trace = items[0][0].metadata["样品采集核查"]
        # Replace the first connected DAC word with the earlier startup word.
        words = [s for s in trace["steps"] if s["slot"] == 3]
        assert words[0]["request_hex"] != words[1]["request_hex"]
        words[1]["request_hex"] = words[0]["request_hex"]
        return original(group, step, items, opts, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", alter)
    g, p = prepare(api, sample, experiment("ipad", qt=".07"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
