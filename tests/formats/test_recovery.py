import struct

import numpy as np
import pytest

from voltlab.formats.chi_archive import NUMBER
from voltlab.formats.dataio import bundle
from voltlab.formats.recovery import read_preferences, traces, unpack


def raw(key="CV", flags=(), arr=None, counts=()):
    header = bytearray(676)
    struct.pack_into("<8I", header, 0, 105, 2026, 10, 5, 11, 20, 31, NUMBER[key])
    for i in flags:
        struct.pack_into("<I", header, i * 4, 1)
    struct.pack_into("<f", header, 73 * 4, 0.05)
    if arr is None:
        arr = np.column_stack([np.arange(24) * 0.1, np.linspace(0, 0.003, 24)])
    return (
        bytes(header) + np.asarray(counts, dtype="<u4").tobytes() + np.asarray(arr, dtype="<f4").tobytes()
    )


def test_cfg():
    u = [0xF280, 40] + [0] * 128
    u[23] = u[27] = u[129] = 1
    cfg = struct.pack("<130I", *u)
    info = read_preferences(cfg)
    assert info["currentSign"] == "cathodic"
    assert info["autoSave"] and info["retrieve"] and not info["text"]
    with pytest.raises(ValueError):
        read_preferences(cfg[:-1])
    u[28] = 2
    with pytest.raises(ValueError):
        read_preferences(struct.pack("<130I", *u))


@pytest.mark.parametrize("drop", range(1, 9))
def test_incomplete(tmp_path, drop):
    path = tmp_path / "recovery.TMP"
    data = raw()[:-drop]
    path.write_bytes(data)
    ((n, (k, x, y, _)),) = bundle(path)
    assert n.technique == "CV" and n.scan == 50 and k == "E"
    assert n.metadata["尾部未成行 / 字节"] == 8 - drop
    assert "恢复片段" in n and ("末行不完整" in n) == (drop != 8)
    assert len(x) == len(y) == 23
    assert path.read_bytes() == data


def test_uninterrupted_not_claimed():
    q = unpack(raw())
    assert "无法判断" in q.metadata["恢复状态"] and "电流方向" not in q.metadata
    assert q.metadata["实验时间"] == "2026-10-05 11:20:31"


@pytest.mark.parametrize(
    "file",
    [
        b"",
        bytes(999),
        raw()[:676],
        raw()[:684],
        raw()[:4] + bytes(4) + raw()[8:],
        raw(flags=(23,)),
        raw(arr=[[0, 1], [1, np.nan]]),
        raw("SSF", counts=(0,) * 12),
    ],
)
def test_unsafe(file):
    with pytest.raises(ValueError):
        unpack(file)


def test_ecn_explicit_only():
    data = raw("ECN", arr=[[1, 2, 3], [4, 5, 6]])
    with pytest.raises(ValueError, match="ECN"):
        unpack(data)
    a, b = traces(unpack(data, "IV"))
    assert a[1][0] == "t" and b[1][0] == "U"
    assert list(a[1][2]) == [2, 5] and list(b[1][2]) == [3, 6]


def test_mixed():
    data = raw("SSF", counts=(12, 15) + (0,) * 10)
    segments = traces(unpack(data))
    assert [d[0] for n, d in segments] == ["E", "t"]
    assert [len(d[1]) for n, d in segments] == [12, 12]
    channels = traces(unpack(raw("DPA", arr=[[1, 2, 3], [4, 5, 6]])))
    assert list(channels[0][1][2]) == [-1, -1]
    z = traces(unpack(raw("IMP", arr=[[1, 2, -3], [4, 5, -6]])))[0][1]
    assert list(z[1]) == [2, 5] and list(z[2]) == [3, 6] and list(z[3]) == [1, 4]
    with pytest.raises(ValueError, match="频率"):
        traces(unpack(raw("IMP", arr=[[0, 2, 3], [4, 5, 6]])))


def test_dual_swv():
    d = raw("SWV", (13,), [[1, 1, 2, 1, 3, 4, 1], [2, 2, 4, 2, 2, 4, 2]])
    channels = traces(unpack(d))
    assert len(channels) == 6
    assert list(channels[3][1][2]) == [3, 2]
    with pytest.raises(ValueError, match="分量"):
        traces(unpack(d[:-4] + struct.pack("<f", 10.0)))


def test_tpa_uses_time_even_when_screen_shows_potential():
    d = bytearray(raw("TPA"))
    struct.pack_into("<f", d, 74 * 4, 0.001)
    q = unpack(d)
    assert q.layout == ("t",) and "横轴说明" in q.metadata
