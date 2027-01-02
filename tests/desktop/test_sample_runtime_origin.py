"""Synthetic i-t only. No real ports or files."""

from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, ok
from tests.desktop.test_sample_operator_stop import _paused
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import runtime_origin as origin
from voltlab.workflow import sequence_receipt, worklist


def test_menu_and_repeated_reference_points():
    spec = SimpleNamespace(method="i-t", mode=2, interval=0.0019998)
    assert not origin.available(spec)
    spec.interval = 0.002
    assert origin.available(spec)
    spec.method = "CA"
    assert not origin.available(spec)
    origins = origin.Origins()
    x, y = np.arange(1.0, 7.0), np.array([4.0, -2.0, 6.0, -1.0, 8.0, 3.0])
    for i, (axis, n) in enumerate([("current", 2), ("time", 2), ("current", 4), ("time", 5)]):
        origins.change(i, axis, n, x[n - 1], y[n - 1])
    assert len(origins.record(3)["events"]) == 2
    name = SimpleNamespace(technique="i-t", metadata={origin.FIELD: origins.record(6)})
    item = name, ("t", x, y, None)
    t, a = origin.replay(item)
    np.testing.assert_array_equal(t, [1, 2, 1, 2, 3, 1])
    np.testing.assert_array_equal(a, [4, -2, 8, 1, 9, 4])
    assert y[4] == 8 and x[-1] == 6
    name.metadata[origin.FIELD]["events"][1]["after"] = 1
    with pytest.raises(ValueError):
        origin.replay(item)


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize("paired", [False, True])
def test_relative_readout_keeps_absolute_cutoff_and_archive(api, sample, paired):
    if paired:
        sample[1][0]["fields"]["aux"] = "on"
    g, permit, start, wire = _paused(api, sample)
    cmd = dict(record=start["record"], revision=0, axis="current")
    try:
        for patch in (dict(record="stale"), dict(axis="voltage"), dict(revision=False)):
            assert not api.call("runtimeOrigin", dict(cmd, **patch))["ok"]
        current = ok(api, "runtimeOrigin", cmd)
        assert current["current_A"] == 0 and current["point"] == 4
        assert not api.call("runtimeOrigin", cmd)["ok"]
        clock = ok(api, "runtimeOrigin", dict(cmd, revision=1, axis="time"))
        assert clock["time_s"] == clock["current_A"] == 0
        ok(api, "operatorStop", dict(record=start["record"], revision=0, mode="above", value=1e-5))
    finally:
        wire.release.set()
    info, result = finished(api, permit, start)
    assert result["state"] == "stopped" and not result["error"]
    assert wire.at == len(wire.events)
    assert not api.call("runtimeOrigin", dict(cmd, revision=2))["ok"]
    record = worklist.load(g["key"])
    step = record["steps"][0]
    items, _, _ = sequence_receipt.inspect(record, step, worklist.record_path(step))
    name, (_, x, y, _) = items[0]
    assert len(x) == 5 and info["capture"]["operatorStop"]["hit"]["current_A"] == y[-1]
    t, a = origin.replay(items[0])
    assert a[-1] < 1e-5 < y[-1]
    if paired:
        width = len(wire.words[0]) // 2
        for i, frame in enumerate(wire.words[:5]):
            assert name.source[f"原码字节 1–{width} / LE"][i] == int.from_bytes(frame[:width], "little")
            assert name.source[f"原码字节 {width + 1}–{2 * width} / LE"][i] == int.from_bytes(
                frame[width:], "little"
            )
        assert name.source["同步辅助电压 / V"][-1] != 0
    assert t[-1] == pytest.approx(0.1) and a[-1] == y[-1] - y[3]
    assert info["capture"]["runtimeOrigin"]["current_A"] == a[-1]
    name.metadata[origin.FIELD]["events"][0]["current_A"] += 1
    with pytest.raises(ValueError):
        origin.replay(items[0])
