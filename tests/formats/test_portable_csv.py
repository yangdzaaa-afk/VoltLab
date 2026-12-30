"""The raw CSV button exports numbers and trace-local conditions, not UI guesses."""

import csv
import io
import json
from copy import deepcopy

import numpy as np
import pytest
from openpyxl import Workbook, load_workbook

from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import bundle
from voltlab.formats.portable_csv import MARKER, encode


def trace(label, kind="E", conditions=None):
    name = TraceName(label)
    name.technique = {"E": "CV", "Z": "IMP", "t": "i-t"}.get(kind)
    if kind == "E":
        name.scan = 20.0
    name.metadata = {"实验时间": "2026-12-30", "通道": "工作电极"}
    if conditions is not None:
        name.metadata["测量条件"] = deepcopy(conditions)
    name.source = {"=危险标题": np.array([1.0, 2.0, 3.0, 4.0])}
    x = np.array([-0.23, 0.0, 0.51, -0.23])  # CV acquisition order, not sorted
    y = np.array([0.0, 1e-8, -2e-7, np.nextafter(1.0, 2.0)])
    f = None
    if kind == "Z":
        f = np.array([1000.0, 100.0, 10.0, 1.0])
    elif kind in ("t", "V", "U", "C", "Q", "ZT"):
        x = np.array([0.0, 1.0, 1.0, 2.0])  # do not reconstruct rounded time
    return name, (kind, x, y, f)


def rows(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))


def csv_bytes(records):
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\r\n").writerows(records)
    return stream.getvalue().encode("utf-8-sig")


def test_four_independent_raw_curve_exports_and_imports(tmp_path, monkeypatch):
    api = Api()
    conditions = [
        {"basis": "raw", "area": 0.5, "ref": {"kind": "ag3", "ph": "1", "temp": 25, "offset": ""}},
        {"basis": "rhe", "area": "1.2", "ref": {}},
        {"basis": "original", "area": "", "ref": {"kind": "ag3", "ph": "", "temp": None}},
        None,
    ]
    items = [trace(f"=sample-{i}", conditions=c) for i, c in enumerate(conditions)]
    api._add(items)
    original = deepcopy([n.metadata for n, _ in items])
    saved = {}

    def save(name, data):
        path = tmp_path / name
        path.write_bytes(data)
        saved[name] = data
        return path.name

    monkeypatch.setattr(dialogs, "save_as", save)
    # Deliberately conflicting previous/current window's parameters. They must
    # never become evidence of any of these four measured samples.
    options = {"basis": "raw", "area": 99, "ref": {"kind": "total", "offset": 0.99}, "limit": 100}
    for i in range(4):
        api._dispatch("csv", {"ids": [0, 1, 2, 3], "index": i, "o": options})
    paths = [tmp_path / f"VoltLab-原始-{i + 1}.csv" for i in range(4)]
    assert all(p.is_file() for p in paths)
    # Conventional spreadsheet-style reading: the first row is the header;
    # numbers are the first columns, no preamble, metadata only in a final cell.
    for data in saved.values():
        records = rows(data)
        assert records[0] == ["E/V", "I/A", "'=危险标题", MARKER]
        assert len(records) == 5 and all(len(row) == 4 for row in records)
        assert records[1][-1].startswith("{") and all(not r[-1] for r in records[2:])
        assert records[1][0] == "-0.23" and records[2][1] == "1e-08"
        assert "99" not in json.loads(records[1][-1]).get("conditions", {}).values()
    # Spreadsheet cells can be populated directly without a special preamble;
    # simulate a workbook and verify no header or descriptor becomes a formula.
    wb = Workbook()
    for row in rows(saved[paths[0].name]):
        wb.active.append(row)
    stream = io.BytesIO()
    wb.save(stream)
    reopened = load_workbook(io.BytesIO(stream.getvalue()))
    assert reopened.active["A1"].value == "E/V"
    assert reopened.active["C1"].data_type != "f"
    assert reopened.active["D2"].data_type != "f"
    reopened.close()
    # Re-import the four CSVs at once into a fresh desktop API, just as a user
    # selects their four original files through the usual Open dialog.
    fresh = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: paths)
    display, errors = fresh._dispatch("open", {})
    assert not errors and len(display) == len(fresh._items) == 4
    for i, ((old, expected), (new, actual)) in enumerate(zip(items, fresh._items, strict=True)):
        assert actual[0] == expected[0] and new.technique == old.technique and new.scan == old.scan
        assert new.metadata["原始曲线名称"] == str(old)
        assert new.metadata.get("测量条件") == conditions[i]
        assert ("测量条件" in new.metadata) == (conditions[i] is not None)
        assert new.metadata["数据范围"] == "导出全部已载入点"
        np.testing.assert_array_equal(new.source["=危险标题"], old.source["=危险标题"])
        for a, b in zip(actual[1:], expected[1:], strict=True):
            np.testing.assert_array_equal(a, b)
        assert paths[i].read_bytes() == saved[paths[i].name]
    assert [n.metadata for n, _ in items] == original


@pytest.mark.parametrize("kind", ["E", "t", "V", "U", "C", "Z", "ZE", "ZT", "Q", "index"])
def test_all_raw_column_types_roundtrip(tmp_path, kind):
    name, expected = trace("raw", kind, {"area": "", "basis": "original"})
    path = tmp_path / "raw.CSV"
    path.write_bytes(encode((name, expected)))
    ((new, actual),) = bundle(path)
    assert actual[0] == kind
    for a, b in zip(actual[1:], expected[1:], strict=True):
        np.testing.assert_array_equal(a, b)
    assert new.metadata["测量条件"] == {"area": "", "basis": "original"}
    np.testing.assert_array_equal(new.source["=危险标题"], name.source["=危险标题"])


def test_partial_export_and_existing_plain_formats(tmp_path, monkeypatch):
    api = Api()
    item = trace("raw", conditions={"area": 0.5})
    api._add([item])
    saved = {}
    monkeypatch.setattr(dialogs, "save_as", lambda name, data: saved.setdefault(name, data))
    p = {"ids": [0], "o": {"limit": 50, "mode": "raw", "basis": "original"}}
    api._dispatch("csv", p)
    path = tmp_path / "prefix.csv"
    path.write_bytes(saved["VoltLab-原始-1-片段.csv"])
    ((name, actual),) = bundle(path)
    assert len(actual[1]) == 2 and name.metadata["数据范围"] == "导出片段"
    assert name.metadata["测量条件"] == {"area": 0.5}
    np.testing.assert_array_equal(actual[1], item[1][1][:2])
    api._dispatch("tsv", p)
    assert MARKER.encode() not in saved["VoltLab-原始-1-片段.tsv"]
    api._dispatch("csv", p | {"derived": True})
    assert MARKER.encode() not in saved["VoltLab-结果-1-片段.csv"]
    # Unmarked ordinary third-party CSV continues through the original unit
    # parser and has no sample conditions invented by the new reader.
    path = tmp_path / "third-party.csv"
    path.write_text("Potential/V,Current/mA\n0.2,-5.0\n0.3,1.0\n", encoding="utf-8")
    ((name, actual),) = bundle(path)
    assert name.metadata["格式"] == "TXT / CSV" and "测量条件" not in name.metadata
    np.testing.assert_allclose(actual[2], [-0.005, 0.001])


def test_diagnostic_provenance_keeps_native_basis_guard(tmp_path):
    name, data = trace("check")
    name.metadata.update(内置电阻=True, 未记录参比=True, 电位说明="空载检查")
    path = tmp_path / "check.csv"
    path.write_bytes(encode((name, data)))
    ((new, _),) = bundle(path)
    assert new.metadata["内置电阻"] is True and new.metadata["未记录参比"] is True
    assert new.metadata["电位说明"] == "空载检查"
    assert "测量条件" not in new.metadata


@pytest.mark.parametrize(
    "fault", ["header", "version", "truncated", "nonfinite", "metadata", "condition", "repeat"]
)
def test_marked_malformed_csv_is_not_guessed_as_ordinary_csv(tmp_path, fault):
    records = rows(encode(trace("raw", conditions={"area": 0.5})))
    if fault == "header":
        records[0][0] = "E/mV"
    elif fault == "version":
        records[0][-1] = MARKER.replace("/1", "/2")
    elif fault == "truncated":
        records.pop()
    elif fault == "nonfinite":
        records[2][0] = "nan"
    elif fault == "metadata":
        records[1][-1] = "{" + records[1][-1]
    elif fault == "condition":
        meta = json.loads(records[1][-1])
        meta["conditions"]["area"] = -1
        records[1][-1] = json.dumps(meta)
    else:
        records[2][-1] = records[1][-1]
    path = tmp_path / "broken.csv"
    path.write_bytes(csv_bytes(records))
    with pytest.raises(ValueError, match="原始 CSV"):
        bundle(path)


def test_reexport_preserves_original_name_and_recorded_source_digest(tmp_path):
    import hashlib

    source = tmp_path / "source.csv"
    source.write_text("Potential/V,Current/A\n0,1\n1,2\n")
    origin = hashlib.sha256(source.read_bytes()).hexdigest()
    item = bundle(source)[0]
    for i in range(2):
        path = tmp_path / f"round-{i}.csv"
        path.write_bytes(encode(item))
        item = bundle(path)[0]
        info = item[0].metadata
        assert info["原始曲线名称"] == "source.csv"
        assert info["原始来源 SHA-256"] == origin
        assert info["SHA-256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert info["SHA-256"] != origin


def test_old_unrecorded_origin_digest_stays_unknown_on_reexport(tmp_path):
    # An older portable file never carried a source digest; hashing that file
    # is not evidence about the original sample's source.
    item = trace("original")
    first = tmp_path / "legacy.csv"
    first.write_bytes(encode(item))
    saved = bundle(first)[0]
    assert "原始来源 SHA-256" not in saved[0].metadata
    second = tmp_path / "new.csv"
    second.write_bytes(encode(saved))
    reopened = bundle(second)[0]
    assert reopened[0].metadata["原始曲线名称"] == "original"
    assert "原始来源 SHA-256" not in reopened[0].metadata
