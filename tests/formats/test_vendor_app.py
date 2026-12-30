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
