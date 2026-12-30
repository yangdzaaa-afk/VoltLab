"""Windows text-cell regression, with a simulated byte-limited COM bridge."""

import json
import sys
import weakref
from types import SimpleNamespace

import pytest

from tools.verify.origin.multicolumn import check_record_sources, fixture
from voltlab.reporting.origin import sheets, specification, worker

OBSERVED_BYTES = 799


def _value(record, group, field):
    groups, fields, values = [column[3] for column in record]
    index = next(i for i, row in enumerate(zip(groups, fields, strict=True)) if row == (group, field))
    chunks = [values[index]]
    while index + 1 < len(fields) and groups[index + 1] == group and fields[index + 1] == "↳":
        index += 1
        chunks.append(values[index])
    return "".join(chunks), chunks


class Column:
    def __init__(self):
        self.DataFormat = 0
        self.Type = 0
        self.LongName = ""
        self.Comments = ""
        self.values = []

    @property
    def Rows(self):
        return len(self.values)

    def SetData(self, chunk, start):
        assert self.DataFormat == 1  # all Record columns are text
        assert start == len(self.values)
        self.values.extend(
            v.encode("utf-8")[:OBSERVED_BYTES].decode("utf-8", errors="ignore") for v in chunk
        )
        return True

    def GetData(self, data_format, start, end, _):
        assert data_format == 6
        return tuple(self.values[start : end + 1])


class Sheet:
    Name = "Record"

    def __init__(self):
        self.columns = [Column() for _ in range(3)]
        self.Cols = len(self.columns)
        self.Rows = 0


def _bridge(monkeypatch, *, dispatch=None, initialize=lambda: None, uninitialize=lambda: None):
    # Exact worker write/check functions; only the COM transport is simulated.
    client = SimpleNamespace(VARIANT=None, DispatchEx=dispatch)
    monkeypatch.setitem(
        sys.modules,
        "pythoncom",
        SimpleNamespace(CLSCTX_INPROC_SERVER=1, CoInitialize=initialize, CoUninitialize=uninitialize),
    )
    monkeypatch.setitem(sys.modules, "win32com", SimpleNamespace(client=client))
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    monkeypatch.setattr(worker, "_column", lambda sheet, i: sheet.columns[i])


@pytest.mark.parametrize("count, byte_length", [(8, 641), (15, 1194)])
def test_actual_multicolumn_fixture_sources_do_not_lose_bytes(monkeypatch, count, byte_length):
    record = fixture(count)["Record"]
    expected = [
        dict(
            name=f"样品{i + 1:02d}" if count == 15 and i % 2 else f"Sample {i + 1:02d}",
            kind="E",
            technique="LSV",
            scan_mV_s=None,
            points=101,
        )
        for i in range(count)
    ]
    original = specification.as_text(expected)
    assert len(original.encode("utf-8")) == byte_length
    reconstructed, chunks = _value(record, "VoltLab", "sources")
    assert reconstructed == original
    assert json.loads(reconstructed) == expected
    assert all(len(v.encode("utf-8")) <= sheets.RECORD_CELL_BYTES < OBSERVED_BYTES for v in chunks)
    assert len(chunks) == (1 if count == 8 else 2)
    _bridge(monkeypatch)
    sheet = Sheet()
    worker._write(sheet, record)
    worker._check(sheet, record)
    reopened = SimpleNamespace(cols=3, to_list=lambda i: sheet.columns[i].values)
    op = SimpleNamespace(find_sheet=lambda *_: reopened)
    check_record_sources(op, {"Record": record}, count)
    # Native reopening must detect source loss, even if a valid-looking JSON
    # list happens to survive the truncation.
    if count == 15:
        source_row = record[1][3].index("sources")
        sheet.columns[2].values[source_row] = sheet.columns[2].values[source_row][:-1]
        with pytest.raises(AssertionError, match="Record sources differ"):
            check_record_sources(op, {"Record": record}, count)


def test_multibyte_params_notes_and_empty_values_reassemble_exactly(monkeypatch):
    long = "科研参比与电流⚡🧪English µA\n" * 150
    spec = dict(
        metadata=dict(parameters={"setting": long, "empty": ""}, notes=[long], sources=[{"text": long}]),
        raw=[("Sample", ["E", "I"], (), {"条件": long})],
    )
    record = sheets._record(spec)
    for group, field, value in (
        ("Parameters", "setting", long),
        ("Parameters", "empty", ""),
        ("Analysis", "1", long),
        ("VoltLab", "sources", specification.as_text([{"text": long}])),
        ("Raw 1", "条件", long),
    ):
        recovered, chunks = _value(record, group, field)
        assert recovered == value
        assert all(len(v.encode("utf-8")) <= sheets.RECORD_CELL_BYTES for v in chunks)
    _bridge(monkeypatch)
    sheet = Sheet()
    worker._write(sheet, record)
    worker._check(sheet, record)


def test_full_readback_rejects_legacy_truncation_and_corruption(monkeypatch):
    _bridge(monkeypatch)
    sheet = Sheet()
    legacy = [
        sheets.text("Group", ["VoltLab"]),
        sheets.text("Field", ["sources"]),
        sheets.text("Value", ["样品A" * 250]),
    ]
    worker._write(sheet, legacy)
    assert len(sheet.columns[2].values[0].encode("utf-8")) <= OBSERVED_BYTES
    with pytest.raises(ValueError, match="Record 第 3 列 内容回读不一致"):
        worker._check(sheet, legacy)
    record = sheets._record(dict(metadata=dict(sources=["样品A" * 250]), raw=[]))
    sheet = Sheet()
    worker._write(sheet, record)
    worker._check(sheet, record)
    sheet.columns[2].values[-1] += "x"
    with pytest.raises(ValueError, match="Record 第 3 列 内容回读不一致"):
        worker._check(sheet, record)


@pytest.mark.parametrize("legacy", [False, True])
def test_private_worker_releases_failed_readback_wrappers_before_com_uninitialize(
    monkeypatch, tmp_path, legacy
):
    refs, events = [], []

    class App:
        def __init__(self):
            self.sheet = Sheet()
            refs.extend(weakref.ref(v) for v in (self, self.sheet, *self.sheet.columns))

        def _FlagAsMethod(self, *_):
            pass

        def Load(self, _):
            return True

        def Save(self, _):
            return True

        def FindWorksheet(self, name):
            assert name == "[VoltLab]Record"
            return self.sheet

    def dispatch(*_, **__):
        return App()

    def uninitialize():
        # On the actual failed path, the exception stays alive; only its
        # unwound private COM frame locals should have been released.
        assert refs and all(ref() is None for ref in refs)
        events.append("uninitialize")

    _bridge(
        monkeypatch,
        dispatch=dispatch,
        initialize=lambda: events.append("initialize"),
        uninitialize=uninitialize,
    )
    record = sheets._record(dict(metadata=dict(sources=["样品A" * 250]), raw=[]))
    if legacy:
        # Reproduce the pre-fix write (one oversized text cell).
        record = [
            sheets.text("Group", ["VoltLab"]),
            sheets.text("Field", ["sources"]),
            sheets.text("Value", ["样品A" * 250]),
        ]
        with pytest.raises(ValueError, match="Record 第 3 列 内容回读不一致") as exc:
            worker.produce(tmp_path / "template.opju", tmp_path / "candidate.opju", {"Record": record})
        assert exc.traceback[-1].name == "_check"
        assert exc.traceback[-1].lineno >= 0
    else:
        worker.produce(tmp_path / "template.opju", tmp_path / "candidate.opju", {"Record": record})
    assert events == ["initialize", "uninitialize"]


def test_cleanup_does_not_clear_an_unrelated_active_exception(monkeypatch, tmp_path):
    def caller_failure():
        retained = "caller state"  # noqa: F841 - inspect traceback below
        raise RuntimeError("caller failure")

    def private_failure(*_):
        raise ValueError("private failure")

    monkeypatch.setattr(worker, "_process", private_failure)
    _bridge(monkeypatch)
    try:
        caller_failure()
    except RuntimeError as original:
        with pytest.raises(ValueError, match="private failure") as exc:
            worker.produce(tmp_path / "a", tmp_path / "b", {})
        assert exc.value.__context__ is original
        assert original.__traceback__.tb_next.tb_frame.f_locals["retained"] == "caller state"
