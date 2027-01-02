"""All inputs are synthetic. No vendor file, application or workstation required."""

from datetime import datetime

import numpy as np
import pytest

from tests.fixtures.chi import raw_record
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats import vendor_direct
from voltlab.formats.chi_archive import prefix
from voltlab.formats.dataio import binary_bundle, bundle
from voltlab.workflow import sessions


def make_binary(method):
    n, p = {
        "CV": (64, [0.16, 0, 0.16, 0, 0.125, 0.005, 0, 2, 0.005]),
        "LSV": (32, [-0.08, 0.08, 0, 0, 0.04, 0.005, 1, 1, 0.005]),
        "i-t": (24, [-0.12, 0, 0, 0, 0, 0, 0, 1, 0.125]),
    }[method]
    raw = bytearray(raw_record(method, n=n, p=p, notes="private notes"))
    offset = prefix(raw)[2]
    slots = np.frombuffer(raw, "<u4", 335, offset)
    slots[[1, 92, 100, 107, 157]] = [1, 5, 9, 660, 5]
    slots.view("<f4")[[195, 196, 199]] = [1e-5, 2, 3]
    np.frombuffer(raw, "<f4", n, offset + 4 * 335)[:] = np.linspace(-1e-6, 1e-6, n)
    return raw, slots


@pytest.mark.parametrize("method", ["CV", "LSV", "i-t"])
def test_raw_bridge_without_template_and_without_original_after_reopen(method, tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "sessions")
    monkeypatch.setattr(dialogs, "open_file", lambda *_: pytest.fail("No external template"))
    source = tmp_path / "private-name.bin"
    raw, header = make_binary(method)
    stamp = datetime(*map(int, header[99:105]))
    source.write_bytes(raw)
    api = Api()
    (item,) = bundle(source)
    api._add([item])
    opts = dict(mode="raw", recipe=[dict(op="multiply", value=-3)], area="4")
    key = api._dispatch("snapshot", {"ids": [0], "o": opts})
    assert source.read_bytes() == raw
    source.unlink()
    fresh = Api()
    (_, ids), o, state = fresh._dispatch("restore", key)
    assert state == "complete" and o["recipe"] == opts["recipe"]
    preview = fresh._dispatch("chiExportPreview", {"ids": ids})
    assert preview["direct"] and preview["method"] == method
    cmd = {"ids": ids, "token": preview["token"], "o": o}
    target = tmp_path / "copy.txt"
    monkeypatch.setattr(dialogs, "select_destination", lambda name: target)
    fresh._dispatch("chiExport", cmd)
    txt = target.read_bytes()
    assert txt.startswith(stamp.strftime("Sept. 1, %Y   %H:%M:%S\r\n").encode("ascii"))
    assert b"private" not in txt and b"Instrument Model:  CHI660E" in txt
    assert txt.endswith(b"\r\n") and txt.count(b"\r\n\r\n") == 3
    assert preview["conditions"].encode("ascii") == txt.split(b"\r\n\r\n")[1]
    if method == "i-t":
        assert b"Time/sec, Current/A" in txt
        assert b"Init E (V) = -0.12\r\nSample Interval (s) = 0.125\r\nRun Time (sec) = 3" in txt
    elif method == "LSV":
        assert b"Init E (V) = -0.08\r\nFinal E (V) = 0.08\r\nScan Rate (V/s) = 0.04" in txt
        assert b"Segment" not in txt
    else:
        assert b"Init P/N = N" in txt and b"Segment = 2" in txt
    (reread,) = bundle(target)
    np.testing.assert_array_equal(reread[1][1:3], item[1][1:3])
    assert vendor_direct.encode(vendor_direct.checked_original(reread)) == txt
    assert not fresh.call("chiExport", cmd)["ok"] and target.read_bytes() == txt
    fresh._items[ids[0]][0].metadata["实验时间"] = stamp.replace(hour=0, minute=0, second=0).isoformat(
        sep=" "
    )
    with pytest.raises(ValueError, match="发生变化"):
        fresh._dispatch("chiExport", cmd)


@pytest.mark.parametrize(
    "slot,value",
    [
        (1, 0),
        (5, 1),
        (19, 1),
        (21, 1),
        (26, 1),
        (28, 1),
        (46, 1),
        (78, 1),
        (82, 1),
        (88, 1),
        (107, 777),
        (157, 8),
        (215, 0x41200000),
    ],
)
def test_unknown_or_modified_binary_is_readable_but_not_directly_exportable(slot, value):
    raw, slots = make_binary("CV" if slot == 82 else "LSV")
    slots[slot] = value
    (item,) = binary_bundle("demo.bin", bytes(raw))
    assert vendor_direct.checked_original(item) is None


def test_inactive_settings_do_not_invent_a_final_potential_for_it():
    raw, slots = make_binary("i-t")
    slots[[19, 20, 46, 82]] = 1
    (item,) = binary_bundle("demo.bin", bytes(raw))
    text = vendor_direct.encode(vendor_direct.checked_original(item))
    assert b"Run Time" in text and b"Final E" not in text and b"Deposition" not in text


def test_processed_cv_cannot_fall_back_to_clean_template():
    raw, slots = make_binary("CV")
    slots[5] = 1
    api = Api()
    api._add(binary_bundle("smoothed.bin", bytes(raw)))
    with pytest.raises(ValueError, match="普通 CV 模板"):
        api._dispatch("chiExportPreview", {"ids": [0]})


def test_imported_cv_with_processing_flag_cannot_use_raw_template(tmp_path):
    raw, _ = make_binary("CV")
    (item,) = binary_bundle("native.bin", bytes(raw))
    text = vendor_direct.encode(vendor_direct.checked_original(item))
    path = tmp_path / "smoothed.txt"
    path.write_bytes(text.replace(b"Header: ", b"Data Proc:  Smoothing\r\nHeader: "))
    api = Api()
    api._add(bundle(path))
    with pytest.raises(ValueError, match="普通 CV 模板"):
        api._dispatch("chiExportPreview", {"ids": [0]})


def test_dont_invent_runtime_or_accept_changed_current(tmp_path):
    raw, slots = make_binary("i-t")
    slots.view("<f4")[199] = 8
    (item,) = binary_bundle("short.bin", bytes(raw))
    assert item[0].metadata["运行时间设定 / s"] == 8
    assert vendor_direct.checked_original(item) is None
    slots.view("<f4")[199] = 3
    (item,) = binary_bundle("source.bin", bytes(raw))
    out = vendor_direct.encode(vendor_direct.checked_original(item))
    path = tmp_path / "native.txt"
    path.write_bytes(out.replace(b"Header: ", b"Header: private").replace(b"Note: ", b"Note: private"))
    (text,) = bundle(path)
    assert vendor_direct.encode(vendor_direct.checked_original(text)) == out
    text[1][2][0] *= -1
    with pytest.raises(ValueError, match="发生变化"):
        vendor_direct.checked_original(text)
    for key, value in [
        (b"Run Time (sec) = 3", b"Run Time (sec) = 4"),
        (b"Sample Interval (s)", b"Extra = 2\r\nSample Interval (s)"),
        (b"Experiment", b"Int Dummy"),
        (b"Sample Interval (s)", b"Run Time (sec) = 3\r\nSample Interval (s)"),
    ]:
        path.write_bytes(out.replace(key, value))
        (rejected,) = bundle(path)
        assert vendor_direct.checked_original(rejected) is None


def _it_import():
    import struct

    from voltlab.formats.chi_archive import MAGIC, NWORDS

    raw, words = make_binary("i-t")
    label = b"Amperometric i-t Curve"
    head = MAGIC + struct.pack("<I", 3) + b"i-t" + struct.pack("<I", len(label)) + label + bytes(17 * 4)
    words[[98, 183]] = [0, 1]
    words.view("<f4")[[194, 326]] = [0.125, 1.0]
    doc = bytearray(head + raw[prefix(raw)[2] :])
    return doc, np.frombuffer(doc, "<u4", NWORDS, len(head))


def test_implicit_it_axis_after_native_text_save_is_not_an_original():
    doc, _ = _it_import()
    (item,) = binary_bundle("transfer.bin", bytes(doc))
    name, (k, x, y, _) = item
    assert k == "t" and name.metadata["原厂点数校验槽"] == 0
    assert "Data Source" not in name.metadata and vendor_direct.checked_original(item) is None
    np.testing.assert_array_equal(x, np.arange(1, 25) * 0.125)
    np.testing.assert_array_equal(y, np.linspace(-1e-6, 1e-6, 24).astype("f4"))


@pytest.mark.parametrize(
    "slot", [1, 17, 24, 27, 28, 48, 49, 73, 84, 96, 97, 98, 126, 183, 193, 194, 195, 199, 326]
)
def test_empty_secondary_count_never_waives_it_validation(slot):
    doc, h = _it_import()
    h[slot] = 0 if h[slot] else 1
    for raw in (doc, doc[:-4], doc + bytes(4)):
        with pytest.raises(ValueError):
            binary_bundle("wrong.bin", bytes(raw))
