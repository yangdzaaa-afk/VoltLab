"""Memory transport only. Reuse the ordinary sample queue and its VLT reader."""

import numpy as np
import pytest

from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok, review
from tests.desktop.test_sample_route import design
from tests.desktop.test_sample_scan import scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.desktop import dialogs
from voltlab.formats import vendor_direct, vendor_usb
from voltlab.formats.dataio import bundle
from voltlab.workflow import sessions, worklist


def test_sample_exchange(api, sample, tmp_path, monkeypatch):
    calls, rows = sample
    aux = design()
    aux["fields"]["aux"] = "on"
    rows[:] = [design(), scan("cv"), scan("lsv"), aux, scan("lsv", True)]
    rows[0]["fields"]["qt"] = "0.11"
    group = review(api, [("sample", row) for row in rows])
    permit = confirmed(api, group)
    for row in rows:
        _, receipt = finished(api, permit, next_(api, permit))
        assert receipt["state"] in ("running", "complete"), receipt
    assert len(calls) == len(rows)
    monkeypatch.setattr(dialogs, "open_file", lambda *_: pytest.fail("Unexpected template"))
    for i, step in enumerate(worklist.load(group["key"])["steps"]):
        items, _, state = sessions.load(worklist.record_path(step))
        assert state == "complete"
        api._items = items
        name, (kind, x, y, _) = items[0]
        method = name.technique
        meta = name.metadata
        cmd = {"ids": [0]}

        def preview():
            return api._dispatch("chiExportPreview", cmd)

        target = tmp_path / f"synthetic-{method}-{i}.txt"
        monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
        result = preview()
        assert result["usb"] and result["direct"] and "生成时间" in result["warning"]
        cmd.update(token=result["token"], o={"area": "77", "recipe": [{"op": "multiply", "value": -3}]})
        api._dispatch("chiExport", cmd)
        data = target.read_bytes()
        assert b" (TXT export only)\r\n" in data
        assert b"Data Source:  VoltLab USB" in data and b"Header: VoltLab USB" in data
        assert not any(
            k in data for k in (b"Experiment", b"Instrument Model", b"COM3", b"sim-only", b"Peak")
        )
        assert data.split(b"\r\n\r\n")[1] == result["conditions"].encode("ascii")
        with pytest.raises(FileExistsError):
            api._dispatch("chiExport", cmd)
        if i == 4:
            assert b"Auto Sens" in data and b"Sensitivity (A/V)" not in data
            assert "自动量程" in result["warning"] and "Auto range" in result["warningEn"]
            assert len(set(name.source["量程码"])) > 1
        else:
            assert b"Sensitivity (A/V) = 0.001" in data
        if i == 3:
            assert "辅助电压" in result["warning"] and b"Aux omitted" in data
        if method == "i-t":
            assert b"Init E (V) = 0.25\r\nSample Interval (s) = 0.1\r\nRun Time (sec) = 1.2" in data
            if i == 0:
                assert b"Quiet Time (sec) = 0.11" in data
            assert x[0] == 0.1 and x[-1] == 1.2
        else:
            assert b"Init E (V) = -0.050247" in data
            assert (b"Scan Rate (V/s) = 0.005" if i == 4 else b"Scan Rate (V/s) = 0.02") in data
            assert b"Sample Interval (V) = 0.002" in data
            if method == "CV":
                assert b"Init P/N = P" in data and b"Segment = 3" in data
            else:
                assert b"Final E (V) = -0.250247" in data
        (copy,) = bundle(target)
        assert copy[0].technique == method and copy[1][0] == kind
        assert "实验时间" not in copy[0].metadata
        assert vendor_direct.checked_original(copy) is None
        np.testing.assert_array_equal(copy[1][1:3], [x, y])

        for key, changed in (
            ("接收状态", "stopped"),
            ("原码来源", "sample-transport-replay"),
            ("已存原码 SHA-256", "0" * 64),
            ("计划点数", len(x) + 1),
            ("采样间隔 / s", 0.123),
        ):
            with monkeypatch.context() as patch:
                patch.setitem(meta, key, changed)
                with pytest.raises(ValueError):
                    preview()
        with monkeypatch.context() as patch:
            patch.setitem(meta["样品采集核查"], "applied_setup_sha256", "0" * 64)
            with pytest.raises(ValueError):
                preview()
        if method == "CV":
            with monkeypatch.context() as patch:
                patch.setitem(meta["样品采集核查"]["series"], "manual_reverse", [{}])
                with pytest.raises(ValueError, match="手动反扫"):
                    preview()
        for col in (x, y):
            altered = col.copy()
            altered[1] += 1e-8
            api._items = [(name, (kind, altered if col is x else x, altered if col is y else y, None))]
            with pytest.raises(ValueError):
                api._dispatch("chiExport", cmd)
        assert target.read_bytes() == data


def test_numeric_window_preserves_full_text_or_rejects_inexact_import():
    assert vendor_usb._number("0.000000001") == "1e-9"
    assert vendor_usb._number("0.123456789") in ("0.123456789", ".123456789")
    with pytest.raises(ValueError, match="10 个字符"):
        vendor_usb._number("-0.000123456789")


def test_native_capacity_is_configurable():
    assert vendor_usb.capacity(256001) == 262144
    assert vendor_usb.capacity(262144) == 262144
    assert vendor_usb.capacity(262145) == 524288
    assert vendor_usb.capacity(5000000) == 8388608


@pytest.mark.parametrize("case", ["cv", "lsv", "it", "reverse", "charge", "center", "end"])
def test_nonstandard_acquisition(api, sample, tmp_path, monkeypatch, case):
    from tests.desktop.test_sample_adc_stop import install
    from tests.desktop.test_sample_cv_reverse import gate
    from voltlab.experiments import sample_route

    _, rows = sample
    if case == "reverse":
        row = scan("cv", True)
        row["fields"]["aux"] = "on"
        ready, release, _ = gate(monkeypatch, queued=True)
    elif case == "charge":
        row = design()
        row["fields"]["charge"] = "0.000003"
    elif case == "center":
        row = scan("lsv")
        row["fields"]["openCircuit"] = "on"
    elif case == "end":
        row = scan("cv")
        row["fields"].update(v="7.5", endE=".23")
    else:
        row = design() if case == "it" else scan(case, case == "lsv")
        reads = sample_route.resolve(row)[0].reads
        points = 1 if case == "it" else 5
        ready = install(monkeypatch, case, points * reads + int(reads > 1), 1)
    rows[:] = [row, design()]
    group = review(api, [("sample", r) for r in rows])
    if case == "charge":
        permit = ok(
            api,
            "deviceQueueConfirm",
            dict(
                key=group["key"],
                port="COM3",
                firstScope="sample",
                confirmed=True,
                recoveryConfirmed=False,
                acceptChargeEndpoint=True,
            ),
        )
    else:
        permit = confirmed(api, group)
    launched = next_(api, permit)
    stop = case in ("cv", "lsv", "it")
    if stop:
        assert ready.wait(6)
        api._session.request_stop()
    if case == "reverse":
        try:
            assert ready.wait(6)
            ok(api, "manualReverse", dict(record=launched["record"], revision=0, segment=1))
        finally:
            release.set()
    _, result = finished(api, permit, launched, stop=stop)
    assert result["state"] == ("stopped" if stop or case == "reverse" else "running"), result
    step = worklist.load(group["key"])["steps"][0]
    api._items, _, _ = sessions.load(worklist.record_path(step), single_input=True)
    name, (_, x, y, _) = api._items[0]
    target = tmp_path / f"synthetic-{case}.txt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    preview = api._dispatch("chiExportPreview", {"ids": [0]})
    api._dispatch("chiExport", {"ids": [0], "token": preview["token"]})
    text = target.read_text("ascii")
    assert f"{len(x)}/{name.metadata['计划点数']} points" in text
    data = np.loadtxt(text.split("\n\n")[-1].splitlines(), delimiter=",", ndmin=2)
    np.testing.assert_array_equal(data.T, [x, y])
    if stop:
        assert len(x) == points and "Stopped" in text
        assert "未补点" in preview["warning"]
        if case == "it":
            assert "Run Time (sec) = 1.2" in text and x[0] == 0.1
    elif case == "reverse":
        assert "Manual reversal" in text and "Aux omitted" in text and "Auto Sens" in text
        assert "手动反扫" in preview["warning"]
    elif case == "charge":
        assert "Charge cutoff" in text and "Run Time (sec) = 1.2" in text and len(x) == 4
    elif case == "center":
        assert "OCP centered" in text
        for k, label in [("Init", "居中起点"), ("Final", "居中终点")]:
            token = text.split(k + " E (V) = ")[1].splitlines()[0]
            assert np.float32(token[:10]) == name.metadata[label + " / V"]
    else:
        assert "End E (V): -0.070247" in text
