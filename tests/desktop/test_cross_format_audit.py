"""Integration acceptance: independent source files -> UI bridge -> saved files -> UI bridge."""

import csv
import hashlib
import io
from copy import deepcopy

import numpy as np
from openpyxl import load_workbook

from tests.desktop.test_capture import call, wait
from tests.fixtures.chi import raw_record
from tests.formats.test_gamry_text import head, sample
from tests.workflow.test_capture_conditions import plan, start
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.workflow import sessions


def opts():
    # Deliberately wrong previous-sample UI values. The recorded context
    # should override them without changing any source evidence.
    return dict(
        conditionMode="recorded",
        mode="raw",
        basis="raw",
        ref=dict(kind="total", offset=3),
        area=99,
        paper=dict(unit="mA", timeUnit="h"),
        limit=100,
    )


def same_raw(before, after):
    old, expected = before
    new, actual = after
    assert actual[0] == expected[0]
    for a, b in zip(actual[1:], expected[1:], strict=True):
        np.testing.assert_array_equal(a, b)
    assert new.technique == old.technique and new.scan == old.scan
    assert new.metadata.get("测量条件") == old.metadata.get("测量条件")
    assert new.metadata.get("来源") == old.metadata.get("来源")
    assert set(new.source or {}) == set(old.source or {})
    for key, values in (old.source or {}).items():
        np.testing.assert_array_equal(new.source[key], values)


def test_mixed_real_paths_with_stale_conditions(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    # Make an independent VLT by exercising the offline receive command,
    # not merely constructing a TraceName with ideal metadata.
    receiver = Api()
    first = start(receiver, plan("lsv", ref=dict(kind="total", offset=0.8), area=0.5))
    try:
        result = wait(receiver, lambda i: i["state"] != "running")
        assert result["state"] == "complete" and first["options"]["shift"] == "0.8"
        vlt = receiver._session.path
        complete, _, state = sessions.load(vlt)
        assert state == "complete" and len(complete) == 1
    finally:
        if receiver._session:
            receiver._session.close()

    chi = tmp_path / "synthetic-CHI.bin"
    chi.write_bytes(raw_record())
    ordinary = tmp_path / "plain.csv"
    ordinary.write_text("Potential/V,Current/mA\n-.4,-2\n.3,4\n.3,2\n-.4,-1\n")
    ec = tmp_path / "EC-Lab.txt"
    ec.write_text(
        "EC-Lab ASCII FILE\nNb header lines : 3\n"
        "mode\ttime/s\tEwe/V\t<I>/mA\tcycle number\n"
        "0\t0\t-.4\t-2\t1\n0\t1800\t.3\t4\t1\n"
        "0\t1800\t.3\t2\t2\n0\t7200\t-.4\t-1\t2\n"
    )
    gamry = tmp_path / "synthetic.DTA"
    gamry.write_text(head() + sample())
    sources = [chi, ordinary, ec, gamry, vlt]
    hashes = {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in sources}
    api = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: [chi, ordinary, ec, gamry])
    files, errors = call(api, "open", {})
    assert not errors and len(files) == 8
    assert [d[0] for _, d in api._items] == ["E", "E", "E", "t", "V", "E", "t", "V"]
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: [vlt])
    record = call(api, "importRecord")
    (files, ids), _, state = record["record"]
    assert state == "complete" and ids == [8]
    known = api._items[8]
    same_raw(complete[0], known)

    original = deepcopy(api._items)
    e_ids = [0, 1, 2, 5, 8]
    # Native known curve automatically displays RHE and density even though
    # stale UI settings came from a different sample.
    o = opts()
    frame = call(api, "preview", dict(ids=[8], o=o))
    plot_rows, geom = api._chart
    np.testing.assert_allclose(plot_rows[0][1], known[1][1] + 0.8)
    np.testing.assert_allclose(plot_rows[0][2], known[1][2] * 1000 / 0.5)
    assert "RHE" in frame[-2][0] and "density" in frame[-2][1]
    for i in e_ids[:-1]:
        frame = call(api, "preview", dict(ids=[i], o=opts()))
        rows, geom = api._chart
        np.testing.assert_array_equal(rows[0][1], original[i][1][1])
        np.testing.assert_allclose(rows[0][2], original[i][1][2] * 1000)
        assert "raw ref" in frame[-2][0] and "density" not in frame[-2][1]

    # Mixed sources with unknown reference/area fall back explicitly to raw
    # coordinates, without silently reusing the known sample's transform.
    frame = call(api, "preview", dict(ids=e_ids, o=opts()))
    rows, geom = api._chart
    assert "source scales" in frame[-2][0] and "density" not in frame[-2][1]
    for j, i in enumerate(e_ids):
        np.testing.assert_array_equal(rows[j][1], original[i][1][1])
        np.testing.assert_allclose(rows[j][2], original[i][1][2] * 1000)

    # Export all nine curves individually. A direct spreadsheet reader sees
    # only raw SI numeric data in the normal columns, and reopening from
    # each file restores raw arrays, condition ownership and auxiliary columns.
    save = tmp_path / "export"
    save.mkdir()
    paths = []
    for i, before in enumerate(original):
        path = save / f"{i}.csv"
        monkeypatch.setattr(dialogs, "save_as", lambda title, data, path=path: path.write_bytes(data))
        raw = call(api, "dataTable", dict(ids=[i], o=opts()))
        data = before[1]
        np.testing.assert_array_equal(raw["rows"][0][:2], [data[1][0], data[2][0]])
        call(api, "csv", dict(ids=[i], o=opts()))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            records = list(csv.reader(stream))
        np.testing.assert_array_equal(
            np.array(records[1:])[:, :2].astype(float), np.column_stack(data[1:3])
        )
        paths.append(path)

    fresh = Api()
    monkeypatch.setattr(dialogs, "open_files", lambda *_, **__: paths)
    files, errors = call(fresh, "open", {})
    assert not errors and len(files) == 9
    for before, after in zip(original, fresh._items, strict=True):
        same_raw(before, after)

    # Real workbook export goes through the same transformation path. A
    # long measurement displays h in results, but raw sheet remains seconds.
    for i in [3, 8]:
        monkeypatch.setattr(dialogs, "save_as", lambda _name, content: content)
        workbook = call(fresh, "xlsx", dict(ids=[i], o=opts()))
        wb = load_workbook(io.BytesIO(workbook), read_only=True)
        try:
            raw = list(wb["原始1"].values)
            result = list(wb["结果1"].values)
            expected = original[i][1]
            np.testing.assert_allclose(
                [r[:2] for r in raw[2:]], np.column_stack(expected[1:3]), rtol=1e-14
            )
            if i == 3:
                assert raw[1][0] == "t/s" and result[1][0] == "Time (h)"
                np.testing.assert_allclose([r[0] for r in result[2:]], expected[1] / 3600)
                np.testing.assert_allclose([r[1] for r in result[2:]], expected[2] * 1000)
            else:
                assert "RHE" in result[1][0] and "density" in result[1][1]
                np.testing.assert_allclose([r[0] for r in result[2:]], expected[1] + 0.8)
                np.testing.assert_allclose([r[1] for r in result[2:]], expected[2] * 1000 / 0.5)
        finally:
            wb.close()

    # Original source files remain byte-identical after all imports, previews,
    # exports and rereads; names and raw metadata never receive stale UI values.
    assert hashes == {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in sources}
    for before, after in zip(original, api._items, strict=True):
        same_raw(before, after)
        assert before[0].metadata == after[0].metadata
