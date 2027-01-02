"""Guard the offline native receiver without starting CHI or a device."""

import hashlib
from types import SimpleNamespace

import pytest

from tools.verify.formats import vendor_app


def test_program_digest_is_required(tmp_path, monkeypatch):
    program = tmp_path / "chi660e.exe"
    program.write_bytes(b"synthetic receiver")
    with pytest.raises(ValueError, match="21.02"):
        vendor_app.verified_program(program)
    monkeypatch.setattr(vendor_app, "EXPECTED", hashlib.sha256(program.read_bytes()).hexdigest())
    assert vendor_app.verified_program(program) == program.resolve()


def test_non_windows_never_starts_receiver(monkeypatch):
    app = object.__new__(vendor_app.VendorApp)
    monkeypatch.setattr(vendor_app.sys, "platform", "linux")
    with pytest.raises(OSError, match="Windows"):
        app.__enter__()


@pytest.mark.parametrize("number", [0, 0x8019, 0x8020, 0xE103, 0xFFFF])
def test_measurement_and_other_commands_are_rejected(number):
    app = object.__new__(vendor_app.VendorApp)
    with pytest.raises(ValueError, match="只允许文件菜单"):
        app.command(number)


@pytest.mark.parametrize("number", sorted(vendor_app.FILE_COMMANDS))
def test_file_commands_still_require_owned_window(number):
    app = object.__new__(vendor_app.VendorApp)
    app.main = 100
    app.process = SimpleNamespace(pid=42)
    app.gui = SimpleNamespace(IsWindow=lambda _: True)
    app.windows = SimpleNamespace(GetWindowThreadProcessId=lambda _: (1, 43))
    with pytest.raises(ValueError, match="其它进程"):
        app.command(number)


def test_open_only_accepts_owned_temporary_copy(tmp_path):
    app = object.__new__(vendor_app.VendorApp)
    app.folder = tmp_path / "private"
    source = tmp_path / "original.bin"
    source.write_bytes(b"original")
    with pytest.raises(ValueError, match="临时目录"):
        app.open(source)
    assert source.read_bytes() == b"original"


@pytest.mark.parametrize("target", ["outside.bin", "private/existing.bin", "private/output.csv"])
def test_save_cannot_overwrite_or_escape(tmp_path, target):
    app = object.__new__(vendor_app.VendorApp)
    app.folder = tmp_path / "private"
    app.folder.mkdir()
    existing = app.folder / "existing.bin"
    existing.write_bytes(b"keep")
    with pytest.raises(ValueError, match="临时目录的新"):
        app.save(tmp_path / target)
    assert existing.read_bytes() == b"keep"


def fake_receiver(tmp_path):
    """The verified private app has a hidden modal; an unrelated window exists."""
    app = object.__new__(vendor_app.VendorApp)
    app.main = 100
    app.folder = tmp_path
    app.process = SimpleNamespace(pid=42, poll=lambda: None)
    app.timeout = 0
    app.con = SimpleNamespace(MF_BYPOSITION=0x400, MF_DISABLED=2, MF_GRAYED=1, WM_COMMAND=273)
    app.last_file_command = vendor_app.IMPORT
    app.windows = SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, 43 if h == 999 else 42))
    calls = []
    classes = {100: "Afx:main", 101: "AfxFrameOrView", 200: "#32770", 201: "Edit", 999: "foreign"}
    titles = {
        100: "CH Instruments Electrochemical Software [Untitled]",
        200: str(tmp_path / "candidate.txt"),
    }
    app.gui = SimpleNamespace(
        IsWindow=lambda h: h in classes,
        EnumWindows=lambda callback, arg: [callback(h, arg) for h in (100, 200, 999)],
        EnumChildWindows=lambda h, callback, arg: [
            callback(c, arg) for c in {100: [101, 999], 200: [201]}.get(h, [])
        ],
        GetClassName=lambda h: classes[h],
        GetWindowText=lambda h: titles.get(h, ""),
        GetDlgCtrlID=lambda h: 1148 if h == 201 else 0,
        IsWindowVisible=lambda h: h not in (200, 201),
        IsWindowEnabled=lambda h: h != 100,
        GetMenu=lambda h: 300,
        GetMenuItemCount=lambda m: 1 if m == 300 else 2,
        GetMenuItemID=lambda m, pos: (vendor_app.OPEN, vendor_app.IMPORT)[pos] if m == 301 else -1,
        GetMenuState=lambda m, pos, flag: 1 if pos == 1 else 0,
        GetSubMenu=lambda m, pos: 301 if m == 300 else 0,
        PostMessage=lambda *args: calls.append(("post", args)),
        ShowWindow=lambda *args: calls.append(("show", args)),
    )
    return app, calls


def test_diagnostic_reports_hidden_owned_modal_and_file_menu_state(tmp_path):
    app, calls = fake_receiver(tmp_path)
    proof = app.diagnostic()
    assert proof["lastFileCommand"] == f"0x{vendor_app.IMPORT:04X}"
    assert proof["fileMenuStates"]["0x80CB"] == {"rawFlags": 1, "enabled": False}
    assert proof["fileMenuStates"]["0xE101"] == {"rawFlags": 0, "enabled": True}
    assert [w["handle"] for w in proof["windows"]] == [100, 200]
    assert proof["windows"][0]["enabled"] is False
    modal = proof["windows"][1]
    assert modal["visible"] is False and modal["class"] == "#32770"
    assert modal["children"][0]["controlId"] == 1148
    assert modal["title"].replace("\\", "/") == "<private-temp>/candidate.txt"
    assert str(tmp_path) not in str(proof)
    assert "foreign" not in str(proof)
    assert calls == []


def test_import_dialog_timeout_distinguishes_not_submitted_from_rejected(tmp_path):
    app, calls = fake_receiver(tmp_path)
    with pytest.raises(TimeoutError, match="导入 TXT.*尚未输入文件名.*0x80CB") as exc:
        app._dialog("导入 TXT")
    assert '"visible":false' in str(exc.value)
    assert "原厂拒绝文件" not in str(exc.value)
    assert calls == []


def test_presubmission_modal_prompt_is_not_data_rejection_or_hidden(tmp_path, monkeypatch):
    app, calls = fake_receiver(tmp_path)
    app.timeout = 1
    app.gui.GetClassName = lambda h: "Static" if h == 201 else "#32770" if h == 200 else "Afx:main"
    app.gui.GetDlgCtrlID = lambda h: 65535 if h == 201 else 0
    previous = app.gui.GetWindowText
    app.gui.GetWindowText = lambda h: "Select a method" if h == 201 else previous(h)
    with pytest.raises(RuntimeError, match="文件名尚未提交.*Select a method") as exc:
        app._dialog("导入 TXT")
    assert "原厂拒绝文件" not in str(exc.value)
    assert calls == []


def test_failed_diagnostic_keeps_original_timeout(tmp_path):
    app, calls = fake_receiver(tmp_path)
    app.diagnostic = lambda: (_ for _ in ()).throw(OSError("window destroyed"))
    with pytest.raises(TimeoutError, match="原厂导入 TXT.*diagnosticUnavailable.*OSError"):
        app._dialog("导入 TXT")
    assert calls == []


def test_normal_visible_dialog_is_returned_without_new_commands(tmp_path):
    app, calls = fake_receiver(tmp_path)
    app.timeout = 1
    app.gui.IsWindowVisible = lambda h: True
    assert app._dialog("导入 TXT") == 200
    assert calls == []


def test_text_open_timeout_never_submits_filename_or_retries(tmp_path):
    app, calls = fake_receiver(tmp_path)
    app.timeout = 0.005
    incoming = tmp_path / "candidate.txt"
    incoming.write_bytes(b"do not pass a filename to a hidden dialog")
    previous = app.children
    lookup, exists = app.gui.GetClassName, app.gui.IsWindow
    app.gui.GetClassName = lambda h: "AfxFrameOrView" if h == 102 else lookup(h)
    app.gui.IsWindow = lambda h: h == 102 or exists(h)
    app.gui.IsWindowEnabled = lambda h: h == app.main
    flush = []
    app.send = lambda h, message: flush.append((h, message))

    def children(parent):
        values = previous(parent)
        if parent == app.main and any(c == ("post", (100, 273, vendor_app.NEW, 0)) for c in calls):
            return [*values, 102]
        return values

    app.children = children
    app._filename = lambda *args: calls.append(("filename", args))
    with pytest.raises(TimeoutError, match="导入 TXT.*尚未输入文件名"):
        app.open(incoming, text=True)
    assert calls == [
        ("post", (100, 273, vendor_app.NEW, 0)),
        ("post", (100, 273, vendor_app.IMPORT, 0)),
    ]
    assert flush == [(app.main, 0)]
    assert incoming.read_bytes() == b"do not pass a filename to a hidden dialog"


def test_child_disappearing_during_native_save_does_not_repeat_file_command(tmp_path):
    app, calls = fake_receiver(tmp_path)
    original = app.gui.GetClassName
    stale = set()
    app.gui.IsWindow = lambda h: h not in stale

    def lookup(h):
        if h == 201:
            stale.add(h)
            failure = OSError("destroyed dialog control")
            failure.winerror = 1400
            raise failure
        return original(h)

    app.gui.GetClassName = lookup
    assert not app.error() and 201 in stale and not calls
    app.gui.IsWindow = lambda h: True
    with pytest.raises(OSError, match="destroyed dialog"):
        app.error()
    assert not calls
