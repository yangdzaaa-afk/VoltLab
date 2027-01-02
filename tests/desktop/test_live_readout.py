"""Live status follows committed acquisition data and never controls the instrument."""

import json
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from tests.desktop import test_capture, test_instrument, test_we1_live
from tests.desktop.test_capture import call, setup_file, wait
from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import we1_check
from voltlab.data import TraceName
from voltlab.workflow.live_readout import LiveReadout

desk = test_capture.desk
bench = test_instrument.bench
we1_api = test_we1_live.api


def test_it_readout_uses_latest_committed_raw_current_not_density_or_analysis(
    desk, tmp_path, monkeypatch
):
    path, remainder, start = setup_file(desk, tmp_path, monkeypatch, 65)
    info = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session
    name, (_, x, y, _) = run.items[0]
    assert info["capture"]["method"] == "i-t"
    assert info["readout"]["elapsed"]["value"] == x[-1]
    assert info["readout"]["current"]["value"] == y[-1]
    assert info["readout"]["charge"]["value"] == name.source["接收累积电量 / C"][-1]
    assert info["readout"]["charge"]["kind"] == "receiver"
    assert "不是固件" in info["readout"]["charge"]["source"]
    assert "potential" not in info["readout"]
    current = info["readout"]
    # The current readout remains absolute raw A when the displayed curve is
    # changed to another area, current sign, and analysis mode.
    payload = dict(
        ids=start["ids"], o=dict(start["options"], area=0.8, mode="autopeak", currentSign="anodic")
    )
    change = call(desk, "configureLive", payload)
    info = wait(desk, lambda s: s["revision"] == change["revision"] and s["saved"] == 0)
    assert info["readout"] == current and run.counts == [28]
    # No frame needs to be regenerated for the same published sample count.
    same = call(desk, "poll", {"points": info["points"], "revision": info["revision"]})
    assert "frame" not in same and same["readout"] == current
    with path.open("ab") as fp:
        fp.write(remainder)
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000


def test_simulated_usb_ocpt_shows_only_raw_potential_and_sample_time(bench):
    api, gates = bench
    call(api, "instrumentStart", test_instrument.PAYLOAD)
    assert gates["ready"].wait(2)
    info = call(api, "poll")
    name, (_, x, y, _) = api._session.items[0]
    rd = info["readout"]
    assert info["points"] == 4 and name.technique == "OCPT"
    assert rd["elapsed"]["value"] == x[3] and rd["potential"]["value"] == y[3]
    assert "current" not in rd and "charge" not in rd
    assert "未换算 RHE" in rd["potential"]["source"]
    assert api._session.thread.is_alive() and not api._session.stop.is_set()
    gates["release"].set()
    assert wait(api, lambda s: s["state"] == "complete")["points"] == 12


def test_we1_psa_deposition_charge_uses_original_host_model_not_firmware_count(we1_api, monkeypatch):
    trace = synthetic(simulate(monkeypatch), "PSA")
    waiting, proceed = threading.Event(), threading.Event()
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace, waiting=waiting, proceed=proceed))
    call(we1_api, "instrumentWe1Start", dict(test_we1_live.PAYLOAD, method="PSA"))
    try:
        assert waiting.wait(3)
        live = test_we1_live.wait_for_frame(we1_api)
        assert live["capture"]["counts"][0] == 0
        n = live["capture"]["counts"][1]
        monitor, (_, x, y, _) = we1_api._session.items[1]
        rd = live["readout"]
        assert rd["phase"] == "沉积监测电流"
        assert 0 < n <= len(x)
        # The background capture can already be ahead of the returned frame.
        assert rd["elapsed"]["value"] == x[n - 1] and rd["current"]["value"] == y[n - 1]
        assert rd["charge"]["value"] == monitor.source["原厂监测电量 / C"][n - 1]
        assert rd["charge"]["kind"] == "native_model" and "不是固件" in rd["charge"]["source"]
        assert "potential" not in rd
        proceed.set()
        assert wait(we1_api, lambda s: s["state"] == "complete")["capture"]["exitSent"]
    finally:
        proceed.set()


def named(method, kind, x, y, *, label="", columns=None, **metadata):
    name = TraceName(label or method)
    name.technique = method
    name.metadata = dict(通道=label, **metadata)
    name.source = {k: np.asarray(v, dtype=float) for k, v in (columns or {}).items()}
    return name, (kind, np.asarray(x, dtype=float), np.asarray(y, dtype=float), None)


@pytest.mark.parametrize("method", ["CP", "CPCR", "ISTEP", "OCPT", "PSA"])
def test_electrode_potential_readout_is_independent_of_auxiliary_voltage(method):
    from voltlab.acquisition.decoders.paired_adc import VOLTAGE

    columns = {"方案折算电位 / V vs. RHE": [0.58, 0.64]}
    if method == "CP":
        columns[VOLTAGE] = [-0.12, 0.08]
    electrode = named(method, "V", [0.5, 1.0], [0.18, 0.24], columns=columns)
    result = LiveReadout("test").values([electrode], {"method": method})
    assert result["potential"]["value"] == 0.24
    assert result["potential"]["rhe"] == 0.64
    assert not result["potential"]["setpoint"]
    if method == "CP":
        assert result["auxiliaryVoltage"]["value"] == 0.08
    else:
        assert "auxiliaryVoltage" not in result


def test_current_charge_view_and_phase_selection_cannot_change_measurement_identity():
    readout = LiveReadout("live.vlt")
    time_trace = named("BE", "t", [1, 2], [-0.01, -0.02], columns={"接收累积电量 / C": [-0.01, -0.03]})
    charge_trace = named("BE", "C", [1, 2], [1.5, 2.5])
    # Charge plot is selected, but its Y coordinate is not live current.
    a = readout.values([time_trace, charge_trace], {"method": "BE", "channel": 1})
    b = readout.values([time_trace, charge_trace], {"method": "BE", "channel": 0})
    assert a == b and a["current"]["value"] == -0.02 and a["charge"]["value"] == -0.03
    partial = named(
        "PSA", "t", [1, 2], [0.001, 0.002], label="沉积监测电流", columns={"原厂监测电量 / C": [0, 0.002]}
    )
    stripping = named("PSA", "V", [0.1, 0.2], [0.2, 0.3], label="溶出电位")
    capture = dict(
        method="PSA", channel=1, independent=True, counts=[2, 2], labels=["溶出电位", "沉积监测电流"]
    )
    current = readout.values([stripping, partial], capture)
    assert current["phase"] == "溶出电位" and current["potential"]["value"] == 0.3
    assert "current" not in current and "charge" not in current
    capture["counts"][0] = 1
    assert readout.values([partial], capture) == {}  # newer singleton cannot masquerade as old deposition
    pre = named(
        "BE",
        "t",
        [1, 2],
        [-0.01, -0.02],
        label="预电解",
        columns={"接收序号": [1, 2], "累计时间 / s": [1, 2], "接收累积电量 / C": [-0.01, -0.03]},
    )
    post = named(
        "BE",
        "t",
        [1, 2],
        [-0.04, -0.05],
        label="正式电解",
        columns={"接收序号": [3, 4], "累计时间 / s": [3, 4], "接收累积电量 / C": [-0.04, -0.09]},
    )
    last = readout.values([pre, post], dict(method="BE", channel=0, phased=True, counts=[2, 2]))
    assert last["phase"] == "正式电解" and last["elapsed"]["value"] == 4
    assert last["current"]["value"] == -0.05 and last["charge"]["value"] == -0.09


def test_missing_charge_uses_incremental_integral_not_guessed_firmware_or_zero_origin():
    readout = LiveReadout("live.vlt")
    row = named("i-t", "t", [1, 2, 4], [-0.01, -0.02, -0.03])
    result = readout.values([row], {"method": "i-t"})
    assert result["charge"]["kind"] == "integral"
    assert result["charge"]["value"] == pytest.approx(-0.065)
    expanded = named("i-t", "t", [1, 2, 4, 5], [-0.01, -0.02, -0.03, 0.01])
    result = readout.values([expanded], {"method": "i-t"})
    assert result["charge"]["value"] == pytest.approx(-0.075)
    assert readout.values([expanded], {"method": "i-t"}) == result
    broken = named("i-t", "t", [1, 2, 4, 5, 5], [-0.01, -0.02, -0.03, 0.01, 0.02])
    assert "charge" not in readout.values([broken], {"method": "i-t"})
    assert "charge" not in LiveReadout("other").values(
        [named("i-t", "t", [1], [-0.01])], {"method": "i-t"}
    )

    cp = named("CP", "V", [1, 2], [0.1, 0.2], columns={"设定电流 / mA": [1, 2]})
    result = readout.values([cp], {"method": "CP"})
    assert "current" not in result and "charge" not in result
    assert result["potential"]["value"] == 0.2 and not result["potential"]["setpoint"]
    cv = named("CV", "E", [-0.1, -0.2], [0.01, 0.02], **{"采样间隔 / s": 0.1})
    result = readout.values([cv], {"method": "CV"})
    assert result["potential"]["setpoint"] and result["potential"]["value"] == -0.2
    assert result["elapsed"]["value"] == pytest.approx(0.2) and "按记录" in result["elapsed"]["source"]
    assert "charge" not in result


def test_optional_readout_failure_does_not_end_recording(desk, tmp_path, monkeypatch):
    path, remainder, _ = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session

    def fail(*args):
        raise RuntimeError("模拟状态栏显示异常")

    monkeypatch.setattr(LiveReadout, "values", fail)
    live = call(desk, "poll")
    assert live["readoutIssue"] and live["state"] == "running"
    assert not run.stop.is_set() and run.thread.is_alive()
    with path.open("ab") as fp:
        fp.write(remainder)
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000


def test_real_footer_format_keeps_voltage_in_v_and_charge_in_c():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for real measurement status formatter")
    path = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/stream.js"
    readings = [
        {
            "elapsed": {"value": 2, "source": "原始采样时间坐标"},
            "current": {"value": -0.05, "source": "原始电流", "sign": "氧化为正", "overload": False},
            "charge": {"value": -0.1, "kind": "receiver", "source": "不是固件独立库仑计数"},
        },
        {"potential": {"value": 0.6, "source": "原始电位", "setpoint": False}},
        {"charge": {"value": 3e-6, "kind": "native_model", "source": "原厂主机算法"}},
        {"charge": {"value": 4e-6, "kind": "integral", "source": "首末采样点之间"}},
        {"charge": {"value": -0.58, "intervalIntegral": -0.59, "kind": "receiver", "source": "接收端"}},
        {
            "charge": {
                "value": -0.58,
                "intervalIntegral": -0.59,
                "cutoffActive": True,
                "kind": "receiver",
                "source": "接收端",
            }
        },
    ]
    subprocess.run(
        [
            node,
            "-e",
            """
        const assert = require('node:assert/strict')
        const fs = require('node:fs')
        const vm = require('node:vm')
        const rows = JSON.parse(fs.readFileSync(0, 'utf8'))
        const ctx = vm.createContext({rows})
        vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
        const formatted = vm.runInContext('rows.map(liveMeasurementText)', ctx)
        assert.match(formatted[0].text, /t已记录 2 s.*I原始 -50 mA.*Q接收累计 -0.1 C/)
        assert.doesNotMatch(formatted[0].text, /E原始|E设定/)
        assert.match(formatted[0].detail, /不是固件/)
        assert.equal(formatted[1].text, 'E原始 0.6 V')
        assert.match(formatted[2].text, /Q原厂算法复算.* C/)
        assert.match(formatted[3].text, /Q首末积分.* C/)
        assert.equal(formatted[4].text, 'Q按设定间隔积分 -0.59 C')
        assert.match(formatted[4].detail, /Q原厂累计 -0.58 C/)
        assert.match(formatted[5].text, /Q按设定间隔积分 -0.59 C.*Q截止累计 -0.58 C/)
        """,
            str(path),
        ],
        input=json.dumps(readings, ensure_ascii=False),
        text=True,
        check=True,
        timeout=15,
    )


def test_cp_holds_follow_receive_order_while_viewing_either_plot():
    def signal(kind, indices, values):
        name = TraceName("CP")
        name.metadata = {"通道": "保持段电流" if kind == "t" else "恒流段电位"}
        name.source = {"接收序号": np.array(indices), "仪器采样时间 / s": np.array(indices) * 0.01}
        if kind == "t":
            name.source["保持设定电位 / V vs. Ref."] = np.full(len(indices), -0.05)
        return name, (kind, np.arange(1, len(indices) + 1) * 0.01, np.array(values), None)

    capture = dict(method="CP", independent=True, channel=0, counts=[3, 1])
    monitor = LiveReadout("cp")
    v = signal("V", [1, 2, 3], [-0.02, -0.03, -0.04])
    assert monitor.values([v], capture) == {}
    i = signal("t", [4, 5], [-42e-6, -45e-6])
    capture["counts"] = [3, 2]
    now = monitor.values([v, i], capture)
    assert now["phase"] == "保持段电流" and now["elapsed"]["value"] == 0.05
    assert now["current"]["value"] == -45e-6
    assert now["potential"]["setpoint"] and now["potential"]["value"] == -0.05
    assert "charge" not in now
    capture.update(channel=1, counts=[4, 2])
    v = signal("V", [1, 2, 3, 6], [-0.02, -0.03, -0.04, 0.03])
    now = monitor.values([v, i], capture)
    assert now["phase"] == "恒流段电位" and now["elapsed"]["value"] == 0.06
    assert not now["potential"]["setpoint"] and now["potential"]["value"] == 0.03
    assert "current" not in now
