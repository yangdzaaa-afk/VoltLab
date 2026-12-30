"""Synthetic candidate checks plus optional untracked reference verification."""

import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

from tests.formats.test_vendor_imp_pair import synthetic_pair
from voltlab.formats import vendor_imp_template as imp
from voltlab.formats.dataio import binary_bundle, bundle


def fixture(monkeypatch, tmp_path):
    raw, template = synthetic_pair()
    template = template.replace(
        b"Synthetic Setting = 123\r\nResults:\r\nstale private analysis",
        b"Init E (V) = 0.2\r\nHigh Frequency (Hz) = 1e+5\r\nLow Frequency (Hz) = 1\r\nImp FT\r\nAmplitude (V) = 0.005\r\nQuiet Time (sec) = 2",
    ).replace(b"CHI660E", b"CHI920D")
    # The production restriction is exactly the separately verified 60-point
    # layout. Generate 60 synthetic points from the fixture and bind hashes
    # explicitly to these invented files only for exercising the code path.
    source_rows = np.frombuffer(raw[-7 * 16 :], "<f4").reshape(-1, 4)
    rows = np.resize(source_rows, (60, 4)).copy()
    from tests.fixtures.chi import raw_record

    raw = raw_record("IMP", n=60, cols=4)[: -rows.nbytes] + rows.tobytes()
    real, imag, f = rows[:, 2].astype(float), rows[:, 3].astype(float), rows[:, 0].astype(float)
    cols = np.column_stack((f, real, imag, np.hypot(real, imag), np.degrees(np.arctan2(imag, real))))
    prefix = template.split(b"\r\n\r\n10000")[0]
    table = "\r\n".join(", ".join(format(v, ".9g") for v in row) for row in cols)
    template = prefix + b"\r\n\r\n" + table.encode() + b"\r\n"
    path = tmp_path / "synthetic.txt"
    path.write_bytes(template)
    (txt_item,) = bundle(path)
    (bin_item,) = binary_bundle("synthetic.bin", raw)
    monkeypatch.setattr(imp, "REFERENCE_BIN", hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(imp, "REFERENCE_TXT", hashlib.sha256(template).hexdigest())
    monkeypatch.setattr(
        imp,
        "REFERENCE_BIN_DATA",
        hashlib.sha256(np.column_stack((f, real, -imag)).astype("<f8").tobytes()).hexdigest(),
    )
    monkeypatch.setattr(
        imp, "REFERENCE_TXT_AXIS", hashlib.sha256(txt_item[1][3].astype("<f8").tobytes()).hexdigest()
    )
    return path, bin_item, txt_item


@pytest.mark.parametrize("native", ["bin", "txt"])
def test_full_candidate_reopen_signed_complex_data(tmp_path, monkeypatch, native):
    source, bin_item, txt_item = fixture(monkeypatch, tmp_path)
    item = bin_item if native == "bin" else txt_item
    original = source.read_bytes()
    candidate, _ = imp.encode(item, original)
    assert source.read_bytes() == original and b"private" not in candidate and candidate.endswith(b"\r\n")
    assert b"Imp FT\r\n" in candidate and b"Freq/Hz, Z'/ohm, Z\"/ohm, Z/ohm, Phase/deg" in candidate
    out = tmp_path / "candidate.txt"
    out.write_bytes(candidate)
    restored = bundle(out)[0]
    for a, b in zip(item[1][1:], restored[1][1:], strict=True):
        np.testing.assert_array_equal(a, b)


def test_unknown_bin_and_changed_template_refused(tmp_path, monkeypatch):
    path, item, txt_item = fixture(monkeypatch, tmp_path)
    data = path.read_bytes()
    with pytest.raises(ValueError, match="采集参数"):
        imp.encode(item, data.replace(b"Quiet Time (sec) = 2", b"Quiet Time (sec) = 3"))
    with pytest.raises(ValueError, match="同一原厂"):
        imp.encode(item, data.replace(b"private sample name", b"changed"))
    with pytest.raises(ValueError, match="同一原始"):
        imp.encode(txt_item, data.replace(b"private sample name", b"changed"))
    item[0].metadata["SHA-256"] = "a" * 64
    with pytest.raises(ValueError, match="未知 BIN"):
        imp.checked(item)


def test_frequency_token_and_source_protection_on_desktop(tmp_path, monkeypatch):
    from voltlab.desktop import dialogs
    from voltlab.desktop.app import Api

    template, item, txt_item = fixture(monkeypatch, tmp_path)
    api = Api()
    api._items = [txt_item]
    target = tmp_path / "native.txt"
    monkeypatch.setattr(dialogs, "open_file", lambda filter: template)
    monkeypatch.setattr(dialogs, "select_destination", lambda name: target)
    preview = api.call("chiExportPreview", {"ids": [0]})["value"]
    assert preview["method"] == "IMP" and preview["points"] == 60
    request = {"ids": [0], "token": preview["token"]}
    assert api.call("chiExport", request)["ok"]
    original = target.read_bytes()
    assert not api.call("chiExport", request)["ok"]
    assert original == target.read_bytes()
    txt_item[1][3][0] += 1
    assert not api.call("chiExport", request)["ok"]
    assert original == target.read_bytes()
    assert api._items[0] is txt_item


def test_optional_actual_reference(tmp_path):
    directory = os.environ.get("VOLTLAB_IMP_REFERENCE")
    if not directory:
        pytest.skip("No authorized native reference pair supplied")
    base = Path(directory)
    b, t = base / "imp1.bin", base / "imp1.txt"
    template = t.read_bytes()
    from voltlab.formats.vendor_imp_pair import verify_pair

    assert verify_pair(b.read_bytes(), template).points == 60
    for src in (b, t):
        (item,) = bundle(src)
        data, _ = imp.encode(item, template)
        p = tmp_path / (src.stem + src.suffix + ".txt")
        p.write_bytes(data)
        (reopened,) = bundle(p)
        for actual, original in zip(reopened[1][1:], item[1][1:], strict=True):
            np.testing.assert_array_equal(actual, original)
