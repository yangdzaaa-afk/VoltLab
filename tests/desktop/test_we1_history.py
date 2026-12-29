"""Desktop WE1 record import stays offline and preserves immutable evidence."""

import json

import pytest

from tests.fixtures.we1 import simulate, synthetic
from voltlab.acquisition import link660
from voltlab.data import bench
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, history
from voltlab.workflow import sessions
from voltlab.workflow.we1_import import import_history


@pytest.fixture
def offline(monkeypatch, tmp_path):
    home = tmp_path / "sessions"
    monkeypatch.setattr(sessions, "home", lambda: home)

    api = Api()

    def forbidden(*args, **kwargs):
        pytest.fail("Offline WE1 import must never inspect or open a real port")

    monkeypatch.setattr(capture.station, "configured", forbidden)
    monkeypatch.setattr(capture, "candidates", forbidden)
    monkeypatch.setattr(link660.serial, "Serial", forbidden)
    return api, home


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize("method", ["i-t", "CPCR", "ISTEP", "CP", "BE", "PSA", "HMV"])
def test_desktop_multi_import_opens_each_channel_with_native_electrode_scale(
    offline, monkeypatch, tmp_path, method
):
    simulated = simulate(monkeypatch)
    api, home = offline
    valid = save(tmp_path / "sample.json", synthetic(simulated, method))
    damaged = save(tmp_path / "damaged.json", {"method": method, "error": "instrument failure"})
    monkeypatch.setattr(dialogs, "open_files", lambda *args, **kwargs: [valid, damaged])
    result = api.call("importWe1Records", None)
    assert result["ok"]
    rows = result["value"]
    assert [row["status"] for row in rows] == ["imported", "review"]
    assert rows[1]["device_error"] == "instrument failure"
    path = home / rows[0]["record"]["file"]
    assert path.is_file() and not (home / damaged.name).exists()
    ((all_rows, ids), settings, state) = history.open_record(api, path)["record"]
    assert state == "complete" and settings["basis"] == "original"
    assert [row[5] for row in all_rows] == ["we1"] * len(all_rows)
    assert len(all_rows) == (2 if method == "PSA" else 1)
    assert ids == [0]
    assert all((item[0].metadata or {}).get("外接模拟电解池") for item in api._items)
    opts = dict(settings, ref={"kind": "sce", "ph": "14", "temp": "90"}, area="42")
    assert not bench.guard([api._items[0]], opts)
    assert opts["basis"] == "original" and opts["shift"] == ""
    assert "ref" not in opts and opts["area"] == "" and opts["r"] == ""
    if method == "PSA":
        for channel in range(2):
            got = api.call("restore", dict(file=path.name))
            assert got["ok"]
            preview = api.call("preview", dict(ids=[channel], o=dict(settings)))
            assert preview["ok"], preview


def test_duplicate_inputs_share_content_address_and_report_original_label(offline, monkeypatch, tmp_path):
    simulated = simulate(monkeypatch)
    _, home = offline
    first = save(tmp_path / "first.json", synthetic(simulated, "CP"))
    second = tmp_path / "renamed.json"
    second.write_bytes(first.read_bytes())
    report = import_history([first, second], home)
    assert [row["status"] for row in report] == ["imported", "existing"]
    assert report[0]["record"]["file"] == report[1]["record"]["file"]
    loaded, _, _ = sessions.load(home / report[0]["record"]["file"])
    assert loaded[0][0].metadata["输入文件"] == "first.json"
    assert len(list(home.glob("*.vlt"))) == 1


def test_jsonl_keeps_line_numbers_and_bad_rows_without_blocking_following_record(
    offline, monkeypatch, tmp_path
):
    simulated = simulate(monkeypatch)
    _, home = offline
    good = synthetic(simulated, "BE")
    reverse = synthetic(simulated, "BE", reverse=True)
    path = tmp_path / "suite.jsonl"
    path.write_text(
        json.dumps(good) + "\n{broken}\n" + json.dumps(reverse),
        encoding="utf-8",
    )
    rows = import_history([path], home)
    assert [row["status"] for row in rows] == ["imported", "review", "imported"]
    assert [row.get("line") for row in rows] == [1, 2, 3]
    assert len(list(home.glob("*.vlt"))) == 2


def test_existing_corruption_is_reported_and_never_overwritten(offline, monkeypatch, tmp_path):
    simulated = simulate(monkeypatch)
    _, home = offline
    source = save(tmp_path / "sample.json", synthetic(simulated, "HMV"))
    first = import_history([source], home)[0]
    path = home / first["record"]["file"]
    original = path.read_bytes()
    path.write_bytes(b"not a VLT")
    tampered = path.read_bytes()
    second = import_history([source], home)[0]
    assert second["status"] == "review" and second["reason"]
    assert path.read_bytes() == tampered and path.read_bytes() != original


def test_desktop_cancel_is_inert_and_reports_are_exclusive(offline, monkeypatch, tmp_path):
    simulated = simulate(monkeypatch)
    api, home = offline
    monkeypatch.setattr(dialogs, "open_files", lambda *args, **kwargs: ())
    assert api.call("importWe1Records", None) == {"ok": True, "value": None}
    assert not home.exists()
    source = save(tmp_path / "sample.json", synthetic(simulated, "CPCR"))
    monkeypatch.setattr(dialogs, "open_files", lambda *args, **kwargs: [source])
    first = api.call("importWe1Records", None)["value"]
    assert first[0]["status"] == "imported"
    report_path = tmp_path / "report.json"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: report_path)
    exported = api.call("exportWe1ImportReport", None)
    assert exported["ok"] and json.loads(report_path.read_text(encoding="utf-8")) == first
    assert api.call("exportWe1ImportReport", None)["ok"] is False
    assert report_path.read_text(encoding="utf-8") == json.dumps(
        first, ensure_ascii=False, allow_nan=False, indent=2
    )
