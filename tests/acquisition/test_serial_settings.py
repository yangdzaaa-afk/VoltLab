"""Offline cases for the CHI660E 21.02 communications profile."""

import struct

import pytest

from tools.verify.acquisition.serial_settings import verify
from voltlab.formats.serial_settings import fields


def profile(port, flag):
    data = bytearray(712)
    struct.pack_into("<II", data, 0, 62080, 40)
    struct.pack_into("<i", data, 536, port)
    struct.pack_into("<i", data, 708, flag)
    return data


@pytest.mark.parametrize("flag", [0, 1])
def test_profile_offsets(flag):
    data = profile(3, flag)
    assert fields(data + b"unused") == (3, flag)
    for size in (0, 7, 536, 708, 711):
        with pytest.raises(ValueError):
            fields(data[:size])
    for offset in (0, 4):
        changed = data.copy()
        changed[offset] ^= 1
        with pytest.raises(ValueError):
            fields(changed)


@pytest.mark.parametrize("port,flag", [(0, 1), (-1, 0), (3, -1), (1, 2)])
def test_unknown_settings(port, flag):
    with pytest.raises(ValueError):
        fields(profile(port, flag))


def test_wrong_executable_is_rejected_before_emulation(tmp_path):
    unknown = tmp_path / "unverified.bin"
    unknown.write_bytes(b"unexpected version")
    with pytest.raises(ValueError, match="21.02"):
        verify(unknown, profile(3, 1))


@pytest.mark.parametrize("flag,baud", [(0, 19200), (1, 115200), (9, None)])
def test_saved_profile_is_display_only(tmp_path, monkeypatch, flag, baud):
    from voltlab.desktop.controllers import files

    cfg = tmp_path / "saved.cfg"
    raw = profile(12, flag)
    struct.pack_into("<I", raw, 216, flag)
    cfg.write_bytes(raw)
    monkeypatch.setattr(files.dialogs, "open_files", lambda *_: [cfg])
    name, data = files.preferences(None, None, None)
    assert name == cfg.name and cfg.read_bytes() == raw
    assert data["link"] == (dict(port="COM12", baud=baud) if baud else None)
    assert data["cellBetween"] is (bool(flag) if flag in (0, 1) else None)
    cfg.write_bytes(raw[:520])
    assert files.preferences(None, None, None)[1]["link"] is None
