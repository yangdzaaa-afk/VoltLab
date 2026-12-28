from tests.formats.test_archive import raw_record
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api


def test_convert_pick_and_cancel_do_not_touch_the_workspace(tmp_path, monkeypatch):
    api = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *args, **kwargs: ())
    assert api.call("convertPick", None) == dict(ok=True, value=None)
    assert not api.call("convertStep", {})["ok"]
    files = [tmp_path / "x.bin", tmp_path / "y.bin"]
    for p in files:
        p.write_bytes(raw_record())

    def select(filters, multiple=False):
        assert ".bin" in filters[0] and multiple
        return files

    monkeypatch.setattr(dialogs, "open_files", select)
    monkeypatch.setattr(dialogs, "folder", lambda: None)
    assert api.call("convertPick", None)["value"] == ["x.bin", "y.bin"]
    assert not api.call("convertPreview", dict(index=-1, options={}))["ok"]
    assert api.call("convertPreview", dict(index=0, options={}))["value"]["method"] == "CV"
    assert api.call("convertBegin", {}) == dict(ok=True, value=None)
    assert len(list(tmp_path.iterdir())) == 2
    monkeypatch.setattr(dialogs, "folder", lambda: tmp_path)
    assert not api.call("convertBegin", dict(digits=12))["ok"]
    assert api.call("convertBegin", dict(digits=5))["value"]
    assert not api.call("convertPick", None)["ok"]
    assert api.call("convertStep", None)["value"]["output"] == "x.txt"
    assert api.call("convertFinish", None)["value"]["skipped"] == 1
    assert api._conversion is None and api._items == []
