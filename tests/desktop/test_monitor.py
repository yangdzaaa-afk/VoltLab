"""From directory polling through the desktop commands to a re-openable history record."""

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.workflow import monitor, sessions


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "inbox"
    path.mkdir()
    monkeypatch.setattr(dialogs, "folder", lambda: path)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    return path


def tick(api, options):
    result = api.call("tick", dict(options=options))
    assert result["ok"], result
    return result["value"]


def test_archive_masks_sample_specific_analysis_and_refreshes_reference(folder):
    api = Api()
    ref = dict(kind="ags", temp=25, ph=7)
    options = dict(
        ref=ref,
        area="0.25",
        currentSign="anodic",
        peakShape="method",
        recipe=[dict(op="reverse")],
        paper=dict(annotations=[dict(text="older")]),
        r=1,
        conditionsFrom={"name": "unrelated"},
        manualData="not for this file",
    )
    assert api.call("watch", dict(archive="autopeak", options=options))["value"] == folder.name
    a = folder / "cv.bin"
    a.write_bytes(raw_record())
    assert tick(api, options) is None
    updated = dict(options, ref=dict(ref, ph=9))
    row = tick(api, updated)
    assert row["errors"] == []
    (batch,) = row["batches"]
    (saved,) = batch["saved"]
    assert saved["kind"] == "E" and saved["peaks"] == 0
    path = sessions.home() / saved["record"]
    assert sessions.describe(path)["source"] == "monitor"
    items, data, state = sessions.load(path)
    assert state == "complete" and len(items) == 1
    assert data["mode"] == "autopeak" and data["ref"]["ph"] == 9 and data["area"] == "0.25"
    assert data["currentSign"] == "anodic" and float(data["shift"]) > 0.72
    assert not data.get("r") and not data.get("recipe") and not data.get("conditionsFrom")
    assert not data.get("paper", {}).get("annotations") and not data.get("manualData")
    np.testing.assert_array_equal(items[0][1][2], np.arange(300))
    assert tick(api, updated) is None
    assert api.call("stop", None)["ok"]
    a.write_bytes(raw_record(notes="later"))
    assert tick(api, updated) is None and api._watch is None
    assert len(list(sessions.home().glob("*.vlt"))) == 1


def test_noise_two_kinds_split_into_complete_records(folder):
    api = Api()
    options = dict(basis="rhe")
    assert api.call("watch", dict(archive="raw", options=options))["ok"]
    (folder / "noise.bin").write_bytes(raw_record("ECN", n=20, cols=2, mode=2))
    assert tick(api, options) is None
    data = tick(api, options)
    (b,) = data["batches"]
    assert b["first"] == 0 and b["count"] == 2
    assert [row["kind"] for row in b["saved"]] == ["t", "U"]
    for i, rec in enumerate(b["saved"]):
        items, params, state = sessions.load(sessions.home() / rec["record"])
        assert state == "complete" and params["mode"] == "raw" and len(items) == 1
        np.testing.assert_array_equal(items[0][1][2], np.arange(i, 40, 2))
    assert api.call("clear", None)["ok"] and api._watch is None


def test_autopeak_fallback_and_history_failure_are_explicit(folder, monkeypatch):
    api = Api()
    opts = dict(basis="rhe", searchWidth="invalid")
    assert api.call("watch", dict(archive="autopeak", options=opts))["ok"]
    (folder / "first.bin").write_bytes(raw_record())
    assert tick(api, opts) is None
    record = tick(api, opts)
    assert "改存曲线" in record["errors"][0]
    assert record["batches"][0]["saved"][0]["peaks"] is None
    assert api.call("recordings", None)["value"][0]["mode"] == "raw"

    def full(*args, **kwargs):
        raise OSError("磁盘已满")

    monkeypatch.setattr(sessions.Session, "save_analysis", full)
    (folder / "second.bin").write_bytes(raw_record())
    assert tick(api, opts) is None
    r = tick(api, opts)
    assert r["batches"][0]["saved"] == []
    assert "磁盘已满" in r["errors"][-1] and len(api._items) == 2
    assert tick(api, opts) is None


def test_cancel_and_read_only_mode(folder, monkeypatch):
    api = Api()
    with monkeypatch.context() as ctx:
        ctx.setattr(dialogs, "folder", lambda: None)
        assert api.call("watch", None) == dict(ok=True, value=None)
    assert not api.call("watch", dict(archive="invalid"))["ok"]
    assert not api.call("watch", dict(archive="raw", options=dict(basis="raw")))["ok"]
    assert api._watch is None
    assert api.call("watch", None)["ok"]
    (folder / "a.BIN").write_bytes(raw_record())
    assert tick(api, {}) is None
    assert tick(api, {})["batches"][0]["saved"] == []
    assert not sessions.home().exists()


@pytest.mark.parametrize(
    "params", [dict(area=0), dict(area=-1), dict(currentSign="unknown"), dict(basis="x")]
)
def test_input_checks(params):
    with pytest.raises(ValueError):
        monitor.profile(dict({"basis": "rhe"}, **params))
