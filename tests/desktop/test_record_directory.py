"""Selected record folders remain read-only, window-scoped and revision-aware."""

import fnmatch
import sqlite3
from contextlib import closing

import pytest

from tests.desktop.test_projects import recorded
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.desktop.controllers.history import open_record
from voltlab.desktop.controllers.record_directory import identity
from voltlab.workflow import sessions


@pytest.fixture
def browser(monkeypatch, tmp_path):
    local = tmp_path / "本机历史"
    local.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: local)
    api = Api()
    yield api
    api._shutdown()


def choose(api, monkeypatch, root, children=False):
    monkeypatch.setattr(dialogs, "folder", lambda: root)
    reply = api.call("chooseRecordFolder", dict(children=children))
    assert reply["ok"], reply
    return reply["value"]


def ref(item):
    return {key: item[key] for key in ("file", "opened")}


@pytest.mark.parametrize("suffix", [".vlt", ".VLT", ".VlT"])
def test_default_history_accepts_mixed_case_on_case_sensitive_filesystems(
    browser, tmp_path, monkeypatch, suffix
):
    path = tmp_path / ("历史记录" + suffix)
    before = recorded(path, 12)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    original_glob = type(tmp_path).glob

    def sensitive_glob(folder, pattern):
        # Reproduce Linux matching on Windows as well.
        return (p for p in original_glob(folder, pattern) if fnmatch.fnmatchcase(p.name, pattern))

    monkeypatch.setattr(type(tmp_path), "glob", sensitive_glob)
    rows = browser.call("recordings", None)
    assert rows["ok"] and len(rows["value"]) == 1
    assert rows["value"][0]["file"] == path.name
    assert rows["value"][0]["state"] == "complete"
    assert path.read_bytes() == before


def test_same_filenames_are_distinct_and_browsing_preserves_samples(browser, tmp_path, monkeypatch):
    first = tmp_path / "原始数据"
    second = first / "批次甲"
    deeper = second / "内部"
    deeper.mkdir(parents=True)
    before = {}
    for path, n in [(first / "同名.vlt", 12), (second / "同名.vlt", 18), (deeper / "深层.vlt", 24)]:
        before[path] = recorded(path, n)
    a = choose(browser, monkeypatch, first)
    assert a["directory"] == "原始数据" and len(a["records"]) == 1 and not a["children"]
    row = a["records"][0]
    assert browser._items == [] and browser._opened_records == {}
    b = browser.call("readRecordFolder", dict(children=True))["value"]
    assert len(b["records"]) == 2 and len({i["opened"] for i in b["records"]}) == 2
    assert {i["subfolder"] for i in b["records"]} == {"", "批次甲"}
    assert next(i for i in b["records"] if not i["subfolder"])["opened"] == row["opened"]
    for row in b["records"]:
        view = browser.call("restore", ref(row))
        assert view["ok"], view
        (library, ids), _, state = view["value"]
        assert state == "complete" and library[ids[0]][2] == (18 if row["subfolder"] else 12)
        marked = browser.call("restore", dict(ref(row), revision=1, cut=True))
        assert marked["ok"] and marked["value"][2] == "bookmark"
        assert marked["value"][0][0][marked["value"][0][1][0]][2] == (9 if row["subfolder"] else 6)
        count = len(browser._items)
        browser.call("restore", ref(row))
        assert len(browser._items) == count
    assert len(browser._opened_records) == 2 and len(browser._items) == 4
    for path, raw in before.items():
        assert path.read_bytes() == raw
    # Restored files remain available after selecting another folder.
    choose(browser, monkeypatch, sessions.home())
    assert browser.call("timeline", ref(row))["ok"]
    assert len(browser.call("recordings", None)["value"]) == 2


def test_picker_cancel_retains_tokens_and_does_not_read_devices(browser, tmp_path, monkeypatch):
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(capture.station, "configured", lambda: pytest.fail("unexpected SSH"))
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("unexpected USB"))
    before = recorded(tmp_path / "测试.vlt", 12)
    row = choose(browser, monkeypatch, tmp_path)["records"][0]
    assert choose(browser, monkeypatch, None) is None
    again = browser.call("readRecordFolder", dict(children=False))
    assert again["ok"] and again["value"]["records"][0]["opened"] == row["opened"]
    assert not browser.call("restore", dict(ref(row), opened="missing"))["ok"]
    assert not browser.call("restore", dict(ref(row), file="other.vlt"))["ok"]
    assert (tmp_path / "测试.vlt").read_bytes() == before


@pytest.mark.parametrize(
    "payload",
    [None, {}, dict(children=1), dict(children="yes"), dict(children=False, folder="C:/"), [], False],
)
def test_browser_only_accepts_native_folder_selection(browser, payload):
    for command in ("chooseRecordFolder", "readRecordFolder"):
        reply = browser.call(command, payload)
        assert not reply["ok"] and "记录目录" in reply["error"]


@pytest.mark.parametrize("instrument", [True, False])
def test_browse_is_disabled_during_capture(browser, instrument, monkeypatch):
    monkeypatch.setattr(dialogs, "folder", lambda: pytest.fail("picker during capture"))
    browser._capture.pending = True
    browser._capture.instrument = instrument
    for command in ("chooseRecordFolder", "readRecordFolder"):
        assert not browser.call(command, dict(children=False))["ok"]
    browser._capture.pending = False


def test_changed_or_removed_record_needs_refresh(browser, tmp_path, monkeypatch):
    path = tmp_path / "one.vlt"
    recorded(path, 12)
    row = choose(browser, monkeypatch, tmp_path)["records"][0]
    with path.open("ab") as stream:
        stream.write(b"\0")
    reply = browser.call("restore", ref(row))
    assert not reply["ok"] and "重新打开" in reply["error"]
    new = browser.call("readRecordFolder", dict(children=False))["value"]["records"][0]
    assert new["opened"] != row["opened"] and browser._items == []
    path.unlink()
    assert not browser.call("restore", ref(new))["ok"]


def test_replaced_directory_requires_picker(browser, tmp_path, monkeypatch):
    folder = tmp_path / "selected"
    folder.mkdir()
    recorded(folder / "one.vlt", 12)
    row = choose(browser, monkeypatch, folder)["records"][0]
    folder.rename(tmp_path / "old")
    folder.mkdir()
    recorded(folder / "one.vlt", 12)
    reply = browser.call("readRecordFolder", dict(children=False))
    assert not reply["ok"] and "重新选择" in reply["error"]
    assert not browser.call("restore", ref(row))["ok"]
    assert choose(browser, monkeypatch, folder)["records"][0]["opened"] != row["opened"]


def test_invalid_file_is_visible_without_hiding_valid_records(browser, tmp_path, monkeypatch):
    recorded(tmp_path / "one.vlt", 12)
    (tmp_path / "broken.vlt").write_bytes(b"not sqlite")
    (tmp_path / "ignore.txt").write_text("not a record", encoding="utf8")
    result = choose(browser, monkeypatch, tmp_path)
    assert len(result["records"]) == 2 and len(browser._record_directory.entries) == 1
    bad = next(row for row in result["records"] if row["file"] == "broken.vlt")
    assert bad["state"] == "unavailable" and "opened" not in bad
    assert browser._items == []


def test_opening_already_browsed_file_reuses_token(browser, tmp_path, monkeypatch):
    path = tmp_path / "one.vlt"
    recorded(path, 12)
    row = choose(browser, monkeypatch, tmp_path)["records"][0]
    item = open_record(browser, path)["item"]
    assert item["opened"] == row["opened"]
    rows = browser.call("readRecordFolder", dict(children=False))["value"]["records"]
    assert rows[0]["opened"] == row["opened"]
    assert len(browser._items) == 1


def test_wal_change_invalidates_snapshot(tmp_path):
    path = tmp_path / "record.vlt"
    recorded(path, 12)
    before = identity(path)
    side = path.with_name(path.name + "-wal")
    side.write_bytes(b"changed")
    assert identity(path) != before
    side.unlink()
    assert identity(path) == before


@pytest.mark.parametrize(
    "source,origin,expected",
    [
        ("instrument", "sample-usb", "sample-usb"),
        ("capture", "sample-transport-replay", "sample-transport-replay"),
        ("instrument", "isolated", "isolated"),
        ("instrument", None, None),
        ("capture", "sample-usb", None),
        ("analysis", "isolated", None),
    ],
)
def test_describe_distinguishes_sample_from_disconnected_input(tmp_path, source, origin, expected):
    import json

    path = tmp_path / "input.vlt"
    recorded(path, 8)
    with closing(sqlite3.connect(path)) as db, db:
        (raw,) = db.execute("select settings from run").fetchone()
        options = json.loads(raw)
        if origin is not None:
            options["capture"] = {"method": "OCPT", "origin": origin}
        db.execute("update run set source=?,settings=?", (source, json.dumps(options)))
    assert sessions.describe(path).get("captureOrigin") == expected


def test_describe_tracks_collection_and_shutdown_independently(tmp_path):
    path = tmp_path / "record.vlt"
    # Fourteen actual stored rows, not merely a metadata claim of fourteen.
    recorded(path, 14)
    import json

    with closing(sqlite3.connect(path)) as db, db:
        (raw,) = db.execute("select meta from run").fetchone()
        rows = json.loads(raw)
        rows[0][6].update(
            {
                "方法": "IMP",
                "开始时间": "2026-12-29T05:26:09+08:00",
                "退出序列": "未发送",
                "端口关闭": True,
                "计划点数": 21,
                "有效点数": 14,
                "内置电阻": True,
                "检查设置": {"method": "IMP", "low": 1, "high": 100},
            }
        )
        db.execute("update run set source='instrument',meta=?", (json.dumps(rows),))
    summary = sessions.describe(path)
    assert summary["state"] == "complete" and summary["exitSent"] is False and summary["closed"] is True
    assert summary["points"] == 14 and summary["expected"] == 21 and summary["conditions"] == "100 → 1 Hz"
    assert summary["internal"] and summary["started"].startswith("2026-12-29")


def test_skip_symbolic_links(browser, tmp_path, monkeypatch):
    folder = tmp_path / "records"
    folder.mkdir()
    original = tmp_path / "original.vlt"
    recorded(original, 12)
    try:
        (folder / "symlink.vlt").symlink_to(original)
        (folder / "linkdir").symlink_to(tmp_path, target_is_directory=True)
    except OSError as exc:
        pytest.skip(str(exc))
    assert choose(browser, monkeypatch, folder, children=True)["records"] == []
