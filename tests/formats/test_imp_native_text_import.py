"""Narrow imported IMP layout regression plus optional actual native evidence."""

import hashlib
import os
import struct
from pathlib import Path

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.formats import chi_archive, vendor_imp_template
from voltlab.formats.dataio import binary_bundle, bundle


def imported_header(raw):
    # The real native sample uses its descriptive title. Construct a
    # synthetic equivalent, not a redistribution of the native file.
    _, _, pos = chi_archive.prefix(raw)
    previous = struct.pack("<I", 5) + b"title"
    title = b"A.C. Impedance"
    prefix = raw[:pos].replace(previous, struct.pack("<I", len(title)) + title, 1)
    output = bytearray(prefix + raw[pos:])
    pos = chi_archive.prefix(output)[2]
    for i, v in [(98, 0), (183, 1), (326, 0x3F800000)]:
        struct.pack_into("<I", output, pos + i * 4, v)
    return bytes(output)


def synthetic_import(monkeypatch):
    raw = raw_record("IMP", n=60, cols=4)
    f = np.geomspace(10000, 0.1, 60).astype("<f4")
    real = np.linspace(1, 20, 60).astype("<f4")
    imag = np.linspace(-12, 12, 60).astype("<f4")
    rows = np.column_stack((f, f, real, imag)).astype("<f4")
    result = imported_header(raw[: -rows.nbytes] + rows.tobytes())
    monkeypatch.setattr(chi_archive, "IMP_TEXT_FREQ_SHA256", hashlib.sha256(f.tobytes()).hexdigest())
    return result, f, real, imag


def test_imported_count_slot_zero_only_matches_complete_verified_layout(monkeypatch):
    raw, f, real, imag = synthetic_import(monkeypatch)
    name, (kind, x, y, frequency) = binary_bundle("synthetic.log.bin", raw)[0]
    assert name.technique == "IMP" and kind == "Z"
    np.testing.assert_array_equal(frequency, f)
    np.testing.assert_array_equal(x, real)
    np.testing.assert_array_equal(y, -imag)
    assert name.metadata["原厂点数校验槽"] == 0
    assert "采集参数未证" in name.metadata["核验范围"]
    assert name.metadata["SHA-256"] == hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="未核验"):
        vendor_imp_template.checked((name, (kind, x, y, frequency)))


@pytest.mark.parametrize(
    "word,value", [(96, 59), (97, 1), (98, 59), (183, 0), (326, 0), (48, 1), (73, 0)]
)
def test_unknown_count_and_signature_are_never_relaxed(monkeypatch, word, value):
    raw, *_ = synthetic_import(monkeypatch)
    pos = chi_archive.prefix(raw)[2]
    changed = bytearray(raw)
    struct.pack_into("<I", changed, pos + word * 4, value)
    with pytest.raises(ValueError):
        chi_archive.unpack(changed)


def test_payload_tail_and_inconsistent_or_unknown_frequency_refused(monkeypatch):
    raw, *_ = synthetic_import(monkeypatch)
    for changed in (raw[:-4], raw + b"extra"):
        with pytest.raises(ValueError, match="BIN 点数"):
            chi_archive.unpack(changed)
    start = chi_archive.prefix(raw)[2] + 4 * chi_archive.NWORDS
    changed = bytearray(raw)
    struct.pack_into("<f", changed, start + 4, 123)
    with pytest.raises(ValueError, match="BIN 点数"):
        chi_archive.unpack(changed)
    struct.pack_into("<f", changed, start, 123)
    with pytest.raises(ValueError, match="BIN 点数"):
        chi_archive.unpack(changed)


def test_standard_imp_corrupted_validation_slot_remains_rejected():
    raw = bytearray(raw_record("IMP", n=60, cols=4))
    pos = chi_archive.prefix(raw)[2]
    struct.pack_into("<I", raw, pos + 98 * 4, 0)
    with pytest.raises(ValueError, match="BIN 点数"):
        chi_archive.unpack(raw)


def test_optional_actual_native_import_and_signed_complex_replay(monkeypatch):
    directory = os.environ.get("VOLTLAB_IMP_NATIVE_RECEIVED")
    if not directory:
        pytest.skip("No authorized actual native receipt supplied")
    base = Path(directory)
    b, t = base / "received.bin", base / "candidate.txt"
    raw = b.read_bytes()
    assert (
        hashlib.sha256(raw).hexdigest()
        == "74794a9905e27a139b07e3fe920700f92f6c0767eacf3432fa6f2d07684c6600"
    )
    name, (kind, x, y, f) = bundle(b)[0]
    _, (kind2, x2, y2, f2) = bundle(t)[0]
    assert kind == kind2 == "Z" and len(f) == 60 and name.metadata["原厂点数校验槽"] == 0
    assert name.metadata["实验时间"] == "2021-06-01 16:13:39"
    for actual, expected in zip((x, y, f), (x2, y2, f2), strict=True):
        np.testing.assert_array_equal(actual, expected.astype(np.float32).astype(float))

    # Exercise the actual file-open and both normal scientific display paths.
    from voltlab.desktop import dialogs
    from voltlab.desktop.app import Api

    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: [b])
    api = Api()
    reply = api.call("open", {})
    assert reply["ok"] and not reply["value"][1], reply
    for mode, expected_x, expected_y in (("raw", x, y), ("bode", f, np.hypot(x, y))):
        reply = api.call("preview", {"ids": [0], "o": {"mode": mode, "basis": "original"}})
        assert reply["ok"], reply
        ((_, px, py, _),) = api._chart[0]
        np.testing.assert_array_equal(px, expected_x)
        np.testing.assert_allclose(py, expected_y, rtol=1e-14, atol=0)
    # An imported native record must not be turned into a first-party raw
    # acquisition or use guessed settings for a new exchange candidate.
    assert not api.call("chiExportPreview", {"ids": [0]})["ok"]
