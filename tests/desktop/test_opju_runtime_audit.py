"""Source-level OPJU export audits. Worker/registry simulations are not COM evidence."""

import importlib
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop import test_capture
from tests.desktop.test_capture import call, setup_file, wait
from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api, lock
from voltlab.desktop.controllers import origin_export
from voltlab.reporting.origin import runtime, sheets, transfer
from voltlab.workflow import sessions

desk = test_capture.desk


def test_orphaned_com_registration_is_not_export_capability(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: object())
    dll = tmp_path / "component.dll"
    clsid = "{11111111-2222-3333-4444-555555555555}"
    reg = {transfer.PROGID + r"\CLSID": clsid}

    def open_key(_root, key):
        if key not in reg:
            raise FileNotFoundError(key)
        return nullcontext(key)

    monkeypatch.setitem(
        sys.modules,
        "winreg",
        SimpleNamespace(HKEY_CLASSES_ROOT=0, OpenKey=open_key, QueryValueEx=lambda key, _: (reg[key], 1)),
    )
    api = Api()

    def available():
        return "opju" in api.call("readExportPreferences", {})["value"]["available"]

    assert not available()
    reg["CLSID\\" + clsid + r"\InprocServer32"] = str(dll)
    assert not available()  # registry entry alone is not enough
    dll.write_bytes(b"stand-in for registered DLL path; never loaded")
    assert available()  # discovery only, successful worker still required
    dll.unlink()
    assert not available()


@pytest.mark.parametrize("outcome", ["success", "empty", "bad-header", "nonzero", "timeout"])
def test_worker_requires_verified_file_and_cleans_temporary_folder(monkeypatch, tmp_path, outcome):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(
        runtime.sheets, "sheets", lambda _spec: {"Raw": [("Potential", "", "X", np.array([0.1, 0.2]))]}
    )
    folders = []
    # Synthetic worker return only. Production COM verifies every worksheet
    # after reopen before this parent-side container/signature sanity check.
    fake_opju = b"CPYUA " + b"x" * 1100

    def worker(args, **kwargs):
        folder = Path(args[-1])
        folders.append(folder)
        assert args[0] == sys.executable and args[-2] == "voltlab.reporting.origin.worker"
        assert kwargs["cwd"] == Path(runtime.__file__).resolve().parents[3]
        assert kwargs["timeout"] == 180
        np.testing.assert_array_equal(transfer.read(folder)["Raw"][0][-1], [0.1, 0.2])
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(args, 180)
        if outcome != "empty":
            (folder / "figure.opju").write_bytes(
                b"not an OPJU" * 130 if outcome == "bad-header" else fake_opju
            )
        return SimpleNamespace(returncode=int(outcome == "nonzero"), stderr="readback failed")

    monkeypatch.setattr(runtime.subprocess, "run", worker)
    if outcome == "success":
        assert runtime.encode(object()) == fake_opju
    else:
        with pytest.raises(ValueError):
            runtime.encode(object())
    assert len(folders) == 1 and not folders[0].exists()


def test_windows_publish_route_does_not_require_hardlink(monkeypatch, tmp_path):
    publication = importlib.import_module("voltlab.workflow.storage.publish")
    rename = Path.rename
    calls = []

    def windows_rename(source, target):
        # Simulate Windows' documented no-replacement rename semantics without
        # pretending POSIX rename is exclusive or that this host has FAT.
        calls.append((source, target))
        assert source.parent == target.parent
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        return rename(source, target)

    monkeypatch.setattr(
        publication,
        "os",
        SimpleNamespace(name="nt", link=lambda *_: pytest.fail("Windows tried a hard link")),
    )
    monkeypatch.setattr(Path, "rename", windows_rename)
    target = tmp_path / "figure.opju"
    origin_export._publish(target, b"checked-worker-result")
    assert target.read_bytes() == b"checked-worker-result"
    with pytest.raises(FileExistsError):
        origin_export._publish(target, b"replacement")
    assert target.read_bytes() == b"checked-worker-result"
    assert len(calls) == 2 and not list(tmp_path.glob(".voltlab-opju-*"))


def test_frozen_render_and_com_lock_boundary_and_late_collision(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    api = Api()
    name = TraceName("synthetic LSV")
    name.technique = "LSV"
    original = np.array([0.1, 0.2, 0.3])
    api._add([(name, ("E", original, np.array([1e-3, 2e-3, 3e-3]), None))])
    target = tmp_path / "figure.opju"
    payload = {
        "ids": [0],
        "o": {"mode": "raw", "basis": "original", "paper": {"xmin": 0.12, "xmax": 0.28}},
    }
    build = origin_export.specification.build

    def checked_build(*args, **options):
        assert lock.locked(), "Matplotlib rcParams would be shared with another bridge render"
        return build(*args, **options)

    def picker(_):
        assert not lock.locked(), "A user waiting on the picker must not block other windows"
        # Simulate selection/style changes while the native picker is open.
        original[0] = 99
        payload["o"]["paper"]["xmin"] = -30
        return target

    def encode(spec):
        assert not lock.locked(), "COM must run outside the global bridge lock"
        np.testing.assert_array_equal(spec["raw"][0][2][0], [0.1, 0.2, 0.3])
        np.testing.assert_allclose(spec["native"]["x"]["limits"], [0.12, 0.28])
        # Another writer acquires the same target after the initial check.
        target.write_bytes(b"other writer")
        return b"synthetic worker output"

    monkeypatch.setattr(origin_export.specification, "build", checked_build)
    monkeypatch.setattr(dialogs, "select_destination", picker)
    monkeypatch.setattr(runtime, "encode", encode)
    reply = api.call("opju", payload)
    assert not reply["ok"] and "同名" in reply["error"]
    assert target.read_bytes() == b"other writer"
    assert not list(tmp_path.glob(".voltlab-opju-*"))
    for bad_limit in (0, 100.5, False, "99"):
        payload["o"]["limit"] = bad_limit
        monkeypatch.setattr(
            dialogs, "select_destination", lambda _: pytest.fail("bad replay limit accepted")
        )
        assert not api.call("opju", payload)["ok"]


@pytest.mark.parametrize("backend", ["orglab", "standalone"])
def test_saved_phase_vlt_keeps_partial_provenance(desk, monkeypatch, tmp_path, backend):
    # Use the real simulated acquisition entry point and genuine VLT snapshot,
    # not an invented metadata-only item. No physical instrument is touched.
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda status: status["points"] == 28 and status["capture"]["waiting"])
    phase = tmp_path / "phase.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: phase)
    assert call(desk, "snapshotLive", {"record": started["record"]})["state"] == "incomplete"
    phase_before = phase.read_bytes()
    another = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *_: [str(phase)])
    call(another, "importRecord")
    assert another._items[0][0].metadata["阶段快照"] is True
    target = tmp_path / "prefix.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    fake = b"CPYUA " + b"synthetic worker output" * 80

    def check_book(book):
        assert len(book["Raw"][0][3]) == 28
        group, field, value = [col[-1] for col in book["Record"]]
        rows = list(zip(group, field, value, strict=True))
        assert ("VoltLab", "partial", "true") in rows
        assert ("Raw 1", "阶段快照", "true") in rows

    if backend == "orglab":
        monkeypatch.setattr(runtime, "unavailable", lambda: "")

        def encode(spec):
            assert spec["metadata"]["partial"] is True
            check_book(sheets.sheets(spec))
            return fake

        monkeypatch.setattr(runtime, "encode", encode)
    else:
        monkeypatch.setattr(runtime, "unavailable", lambda: "no Orglab")
        validated = []

        def validate(book, kind):
            assert kind == "stage"
            check_book(book)
            validated.append(book)

        def encode(book, kind):
            assert kind == "stage" and book is validated[0]
            check_book(book)
            return fake

        monkeypatch.setattr(
            runtime.standalone_route,
            "_backend",
            lambda: SimpleNamespace(
                unavailable=lambda kind: "" if kind == "stage" else "variant not approved",
                validate=validate,
                encode=encode,
            ),
        )
        monkeypatch.setattr(runtime, "encode", lambda *_: pytest.fail("COM used for saved prefix"))

    assert call(another, "opju", {"ids": [0], "o": {"mode": "raw", "basis": "original", "paper": {}}})
    assert target.read_bytes() == fake
    assert phase.read_bytes() == phase_before
    with growing.open("ab") as fp:
        fp.write(remainder)
    wait(desk, lambda status: status["state"] == "complete")
