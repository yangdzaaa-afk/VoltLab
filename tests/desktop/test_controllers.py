"""Boundary tests for file selection, dispatched through the real desktop bridge."""

import json
import re
from pathlib import Path

import pytest

from voltlab.analysis.impedance import model
from voltlab.analysis.simulation.chemistry import preset
from voltlab.desktop import dialogs
from voltlab.desktop.app import COMMANDS, Api
from voltlab.formats import cv_file, imp_file


def test_desktop_exposes_one_bridge_method():
    assert [name for name in dir(Api) if not name.startswith("_")] == ["call"]
    assert all(callable(callback) for callback in COMMANDS.values())
    assert Api().call("unknown", None) == {"ok": False, "error": "未知请求"}


@pytest.mark.parametrize("cmd", ["eisOpen", "cvOpen", "quantOpen"])
def test_model_dialog_cancel(monkeypatch, cmd):
    monkeypatch.setattr(dialogs, "open_file", lambda _: None)
    api = Api()
    assert api.call(cmd, {}) == {"ok": True, "value": None}
    assert not api._items


def test_formats_can_be_opened_at_the_desktop_boundary(tmp_path, monkeypatch):
    api = Api()
    c = tmp_path / "等效电路.imp"
    c.write_bytes(imp_file.pack(model.preset("rqw")))
    v = tmp_path / "机理.sim"
    v.write_bytes(cv_file.pack(preset("E")))
    q = tmp_path / "定量.json"
    cfg = {"method": "volume", "rows": []}
    q.write_text(json.dumps({"format": "VoltLab.Quant.1", "config": cfg}), encoding="utf8")
    selected = iter([c, v, q])
    monkeypatch.setattr(dialogs, "open_file", lambda _: next(selected))
    assert api._dispatch("eisOpen", {})["model"] == imp_file.load(c)
    assert api._dispatch("cvOpen", {})["settings"] == cv_file.load(v)
    assert api._dispatch("quantOpen", {})["config"] == cfg


def test_save_dialog_extension_cancel_and_collision(monkeypatch, tmp_path):
    target = tmp_path / "表.TXT"
    paths = iter([str(target), (str(target),), (), (str(tmp_path / "表格"),)])

    class Window:
        def create_file_dialog(self, *args, **kwargs):
            return next(paths)

    monkeypatch.setattr(dialogs.webview, "windows", [Window()])
    assert str(target) in dialogs.save_as("data.txt", b"sample")
    with pytest.raises(FileExistsError):
        dialogs.save_as("data.txt", b"changed")
    assert target.read_bytes() == b"sample"
    assert dialogs.save_as("data.txt", b"skip") == "已取消"
    assert dialogs.select_destination("book.xlsx") == tmp_path / "表格.xlsx"


def test_registered_commands_include_direct_and_menu_calls():
    root = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts"
    script = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.js"))
    calls = set(re.findall(r"""\bapi\(\s*['"]([a-zA-Z][A-Za-z0-9]*)['"]""", script))
    # These branches select a command using a ternary expression, variable or format menu.
    variable = {
        "batchExcel",
        "batchFinish",
        "batchPdf",
        "batchStop",
        "restore",
        "importRecord",
        "retrieve",
        "open",
        "xlsx",
        "pdf",
        "png",
        "svg",
        "csv",
        "tsv",
        "opju",
    }
    assert calls and not ((calls | variable) - COMMANDS.keys())
    assert all(
        callback.__module__.startswith("voltlab.desktop.controllers.") for callback in COMMANDS.values()
    )
