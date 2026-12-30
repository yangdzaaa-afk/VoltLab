"""Real desktop bridge; only native picker responses are substituted."""

import numpy as np

from tests.formats.test_vendor_cv import make_curve, synthetic_template
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import bundle


def test_preview_then_template_and_exclusive_output(tmp_path, monkeypatch):
    api = Api()
    item = make_curve()
    api._items.append(item)
    template = tmp_path / "native.txt"
    original = synthetic_template(item)
    template.write_bytes(original)
    target = tmp_path / "export.txt"
    monkeypatch.setattr(dialogs, "open_file", lambda filter: template)
    monkeypatch.setattr(dialogs, "select_destination", lambda name: target)
    preview = api.call("chiExportPreview", {"ids": [0]})
    assert preview["ok"] and preview["value"]["points"] == len(item[1][1])
    request = dict(ids=[0], token=preview["value"]["token"], o={"mode": "tafel", "limit": 10})
    assert api.call("chiExport", request)["ok"]
    assert template.read_bytes() == original
    (restored,) = bundle(target)
    np.testing.assert_array_equal(restored[1][1], item[1][1])
    np.testing.assert_array_equal(restored[1][2], item[1][2])
    prior = target.read_bytes()
    assert not api.call("chiExport", request)["ok"]
    assert target.read_bytes() == prior
    assert api._items[0] is item


def test_no_provisional_selection_or_stale_confirmation(tmp_path, monkeypatch):
    api = Api()
    item = make_curve()
    api._items.append(item)
    calls = []
    monkeypatch.setattr(dialogs, "open_file", lambda *args: calls.append(1))
    for ids in [[], [0, 0], [-1], [True], [99]]:
        assert not api.call("chiExportPreview", {"ids": ids})["ok"]
    preview = api.call("chiExportPreview", {"ids": [0]})["value"]
    request = dict(ids=[0], token=preview["token"])
    item[1][2][0] = 2e-4
    assert not api.call("chiExport", request)["ok"]
    api._capture.pending = True
    assert not api.call("chiExportPreview", {"ids": [0]})["ok"]
    assert calls == []
    api._capture.pending = False
    preview = api.call("chiExportPreview", {"ids": [0]})["value"]
    assert api.call("chiExport", dict(ids=[0], token=preview["token"])) == dict(ok=True, value=None)
    assert calls == [1]
    assert not list(tmp_path.iterdir())
