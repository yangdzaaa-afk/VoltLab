"""Offline cases for the CHI660E 21.02 communications profile."""

import struct

import pytest

from tools.verify.acquisition.serial_settings import fields, verify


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
