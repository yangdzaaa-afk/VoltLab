"""Source-bound VLRX trial conditions survive the real offline recording path."""

from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop.test_capture import call, wait
from tests.experiments.test_station import setup_row
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import bundle
from voltlab.workflow import sessions
from voltlab.workflow.incoming import offline_profile, profile
from voltlab.workflow.pipeline import prepare


def plan(method, *, basis="rhe", area=0.5, ref=None):
    row = deepcopy(setup_row(method))
    row.update(name="checked", basis=basis, area=area, ref=ref)
    if method in ("lsv", "swv"):
        row["fields"].update(ei=0.6, ef=0.7, si=1, sens="1e-3")
    return row


def start(api, row, source="sweeps", *, seconds=0, view=None, **kw):
    config = call(api, "captureInspect", dict(source=source, row=row))
    return call(
        api,
        "captureStart",
        dict(
            token=config["token"],
            channel=0,
            mode="raw",
            seconds=seconds,
            # Stale previous sample conditions cannot become this run's facts.
            options=dict(dict(ref=dict(kind="total", offset=3), area=99), **(view or {})),
            **kw,
        ),
    )


@pytest.mark.parametrize(
    "ref,basis,offset,actual_basis",
    [
        (None, "raw", "", "original"),
        ({"kind": "", "temp": "", "ph": "", "offset": ""}, "raw", "", "original"),
        ({"kind": "ag3", "temp": 25, "ph": ""}, "raw", "", "original"),
        ({"kind": "total", "offset": 0}, "raw", "0.0", "raw"),
        ({"kind": "total", "offset": 0.8, "ph": None}, "rhe", "0.8", "raw"),
    ],
)
def test_plan_to_vlt_to_raw_csv(tmp_path, monkeypatch, ref, basis, offset, actual_basis):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    area = "" if ref is None else 0.5
    row = plan("lsv", basis=basis, ref=ref, area=area)
    first = start(api, row)
    try:
        assert first["options"]["basis"] == actual_basis
        assert first["options"]["shift"] == offset and first["options"]["area"] == area
        assert first["options"]["ref"] == (ref or {})
        final = wait(api, lambda i: i["state"] != "running")
        assert final["state"] == "complete" and "frame" in final and not final.get("waiting")
        ((n, data),), settings, state = sessions.load(api._session.path)
        assert state == "complete" and settings["basis"] == actual_basis
        expected = dict(basis=actual_basis, area=area, ref=ref or {})
        assert n.metadata["测量条件"] == api._items[0][0].metadata["测量条件"] == expected
        assert n.metadata["设备结束"] == "没有设备确认"
        assert settings["conditionsFrom"] == dict(row, version=2)
        # RHE input 0.6 V with +0.8 V measured offset means physical raw -0.2 V.
        assert data[1][0] == pytest.approx(-0.2 if basis == "rhe" else 0.6, abs=0.001001)
        saved = tmp_path / "curve.csv"
        monkeypatch.setattr(dialogs, "save_as", lambda _name, content: saved.write_bytes(content))
        call(api, "csv", dict(ids=[0], o=dict(basis="raw", area=42, ref=dict(kind="total", offset=1))))
        ((restored, arrays),) = bundle(saved)
        assert restored.metadata["测量条件"] == expected
        assert restored.metadata["来源"] == "合成自检"
        assert restored.metadata["设备结束"] == "没有设备确认"
        for a, b in zip(arrays[1:], data[1:], strict=True):
            np.testing.assert_array_equal(a, b)
    finally:
        api._session.close()


def test_live_revision_and_all_channels_keep_frozen_measurement(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    first = start(api, plan("swv", ref=dict(kind="total", offset=0.8)), seconds=1.2)
    try:
        wait(api, lambda i: i["points"] >= 2 and i["state"] == "running")
        call(api, "pause", True)
        expected = dict(basis="raw", area=0.5, ref=dict(kind="total", offset=0.8))
        # Changing a live view is deliberate analytical action, not a new
        # measurement. Both early prefix and final raw recordings retain facts.
        cfg = deepcopy(first["options"])
        cfg.update(basis="original", shift="", area=99, ref=dict(kind="total", offset=3))
        seq = call(api, "configureLive", dict(ids=first["ids"], o=cfg))["revision"]
        draft = wait(api, lambda i: i["revision"] == seq and i["draft"])
        assert draft["saved"] == 0
        marked = call(api, "pin", dict(note="before end"))
        wait(api, lambda i: i["saved"] == marked)
        prefix, prefix_settings, state = sessions.load(api._session.path, marked, cut=True)
        assert state == "bookmark" and len(prefix) == 3 and prefix_settings["area"] == 99
        assert all(n.metadata["测量条件"] == expected for n, _ in prefix)
        call(api, "pause", False)
        final = wait(api, lambda i: i["state"] != "running")
        assert final["state"] == "complete"
        saved, settings, state = sessions.load(api._session.path)
        assert state == "complete" and settings["basis"] == "original" and settings["area"] == 99
        assert all(n.metadata["测量条件"] == expected for n, _ in saved)
        assert all(n.metadata["测量条件"] == expected for n, _ in api._items)
        # Each channel owns an independent metadata dictionary (no aliased
        # mutation of one channel can modify another channel's conditions).
        api._items[0][0].metadata["测量条件"]["ref"]["offset"] = 2
        assert api._items[1][0].metadata["测量条件"] == expected
        again, _, _ = sessions.load(api._session.path)
        assert all(n.metadata["测量条件"] == expected for n, _ in again)
    finally:
        api._session.close()


def test_density_entry_plan_is_not_raw_current_unit_and_conditions_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    row = plan("cp", ref={"kind": "total", "offset": 0.8})
    row["currentBasis"] = "density"
    row["fields"].update(current="10", anodic="-10", cathTime="0.5", anTime="0.5", dt="0.1")
    first = start(api, row, "phases")
    try:
        final = wait(api, lambda i: i["state"] != "running")
        assert final["state"] == "complete" and "frame" in final
        items, opts, state = sessions.load(api._session.path)
        assert state == "complete" and opts["conditionsFrom"]["currentBasis"] == "density"
        assert first["options"]["area"] == 0.5
        assert all(
            n.metadata["测量条件"] == dict(basis="raw", area=0.5, ref=row["ref"]) for n, _ in items
        )
        voltage = next((n, d) for n, d in items if d[0] == "V")
        # 10 mA cm^-2 × 0.5 cm^2 = 5 mA controlled current, in raw plan units.
        assert np.max(abs(voltage[0].source["设定电流 / mA"])) == pytest.approx(5)
        assert voltage[0].metadata["试读方案"]["fields"]["current"] == "10"
    finally:
        api._session.close()


def test_no_design_and_hardware_profile_not_relaxed(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    descriptor = call(api, "captureInspect", dict(source="method/LSV"))
    first = call(
        api,
        "captureStart",
        dict(
            token=descriptor["token"],
            channel=0,
            mode="raw",
            seconds=0,
            options=dict(ref={"kind": ""}, area=""),
        ),
    )
    try:
        assert first["options"]["basis"] == "original" and first["options"]["shift"] == ""
        final = wait(api, lambda i: i["state"] != "running")
        assert final["state"] == "complete" and "frame" in final
        saved, _, _ = sessions.load(api._session.path)
        assert all("测量条件" not in n.metadata for n, _ in saved)
    finally:
        api._session.close()
    settings, shift = offline_profile(
        SimpleNamespace(design=None), {"ref": {"kind": "total", "offset": 0.8}, "area": 9}
    )
    assert settings["basis"] == "raw" and shift == 0.8 and settings["area"] == 9
    with pytest.raises(ValueError, match="参比"):
        profile(dict(basis="raw", ref={"kind": ""}))
    for invalid in (
        dict(kind="ag3", temp=200, ph=7),
        dict(kind="ag3", temp=200, ph=""),
        dict(kind="total", offset=True),
    ):
        with pytest.raises(ValueError):
            offline_profile(SimpleNamespace(design=None), {"ref": invalid})


def test_explicit_original_display_does_not_discard_recorded_reference(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    row = plan("lsv", ref={"kind": "total", "offset": 0.8})
    result = start(api, row, view={"basis": "original"})
    try:
        assert result["options"]["basis"] == "original" and result["options"]["shift"] == ""
        assert result["options"]["ref"] == row["ref"]
        final = wait(api, lambda info: info["state"] != "running")
        assert final["state"] == "complete" and "frame" in final
        items, options, state = sessions.load(api._session.path)
        assert state == "complete" and options["basis"] == "original"
        assert items[0][0].metadata["测量条件"] == dict(basis="raw", area=0.5, ref=row["ref"])
        original = prepare(items, deepcopy(options))
        rhe = prepare(items, dict(options, basis="raw"))
        assert original[0][0] == "Potential (V, raw ref)" and rhe[0][0] == "Potential (V vs. RHE)"
        np.testing.assert_allclose(rhe[1][0][1] - original[1][0][1], 0.8)
    finally:
        api._session.close()


@pytest.mark.parametrize("method,source", [("cp", "phases"), ("step", "stages")])
def test_original_stage_levels_use_same_raw_scale_as_trace(tmp_path, monkeypatch, method, source):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    row = plan(method, ref={"kind": "total", "offset": 0.8})
    if method == "cp":
        row["fields"].update(lowT="0.3", highT="0.6", segments="3", anTime="0.4", cathTime="0.5")
    else:
        row["fields"].update(steps="0.1:0.2,0.2:0.2", cycles="1", dt="0.05")
    result = start(api, row, source, view={"basis": "original"})
    try:
        assert result["options"]["basis"] == "original" and result["options"]["ref"] == row["ref"]
        final = wait(api, lambda info: info["state"] != "running")
        assert final["state"] == "complete" and "frame" in final
        items, options, state = sessions.load(api._session.path)
        assert state == "complete"
        for item in items:
            original = prepare([item], deepcopy(options))
            rhe = prepare([item], dict(options, basis="raw"))
            if item[1][0] == "V":
                assert original.stages["responseUnit"] == "V vs. Ref."
                assert rhe.stages["responseUnit"] == "V vs. RHE"
                key = "end"
            else:
                assert original.stages["unit"] == "V vs. Ref."
                assert rhe.stages["unit"] == "V vs. RHE"
                key = "level"
            for a, b in zip(original.stages["rows"], rhe.stages["rows"], strict=True):
                assert b[key] - a[key] == pytest.approx(0.8)
                assert a["dt"] == b["dt"] and a["charge"] == b["charge"]
    finally:
        api._session.close()
