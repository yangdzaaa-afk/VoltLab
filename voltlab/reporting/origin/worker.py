"""Isolated, headless Orglab worksheet writer. No Origin application automation."""

import hashlib
import sys
import traceback
from pathlib import Path

import numpy as np

from voltlab.reporting.origin import transfer

CHUNK = 65536


def _column(sheet, index):
    columns = sheet.Columns
    columns._FlagAsMethod("Item")
    column = columns.Item(index)
    column._FlagAsMethod("SetData", "GetData")
    return column


def _write(sheet, columns):
    import pythoncom
    from win32com.client import VARIANT

    sheet.Cols = len(columns)
    sheet.Rows = max(len(v) for _, _, _, v in columns)
    for index, (title, comment, designation, values) in enumerate(columns):
        column = _column(sheet, index)
        column.DataFormat = 1 if designation == "T" else 0
        column.Type = transfer.DESIGNATIONS[designation]
        column.LongName = title
        if comment:
            column.Comments = comment
        for start in range(0, len(values), CHUNK):
            chunk = values[start : start + CHUNK]
            if designation != "T":
                chunk = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, chunk.tolist())
            if not column.SetData(chunk, start):
                raise ValueError(f"无法写入 {sheet.Name} 第 {index + 1} 列")


def _check(sheet, columns):
    if sheet.Cols != len(columns):
        raise ValueError(f"{sheet.Name} 工作表列数回读不一致")
    for index, (title, comment, designation, values) in enumerate(columns):
        column = _column(sheet, index)
        address = f"{sheet.Name} 第 {index + 1} 列"
        if (
            column.Type != transfer.DESIGNATIONS[designation]
            or column.LongName != title
            or (column.Comments or "") != comment
            or column.DataFormat != int(designation == "T")
        ):
            raise ValueError(f"{address} 列名、用途或数据类型回读不一致")
        if column.Rows != len(values):
            raise ValueError(f"{address} 实际行数 {column.Rows} 与预期 {len(values)} 不一致")
        for start in range(0, len(values), CHUNK):
            end = min(start + CHUNK, len(values))
            actual = column.GetData(6 if designation == "T" else 1, start, end - 1, 0)
            if not np.array_equal(actual, values[start:end]):
                raise ValueError(f"{address} 内容回读不一致，已取消导出")


def _process(template, target, workbook):
    import pythoncom
    from win32com.client import DispatchEx

    app = DispatchEx(transfer.PROGID, clsctx=pythoncom.CLSCTX_INPROC_SERVER)
    app._FlagAsMethod("Load", "Save", "FindWorksheet")
    if not app.Load(str(template)):
        raise ValueError("Orglab 无法载入 VoltLab 工程模板")
    for name, columns in workbook.items():
        _write(app.FindWorksheet("[VoltLab]" + name), columns)
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    if not app.Save(str(target)):
        raise ValueError("Orglab 未能生成 OPJU 文件")
    if not app.Load(str(target)):
        raise ValueError("Orglab 不能重新打开刚保存的工程")
    for name, columns in workbook.items():
        _check(app.FindWorksheet("[VoltLab]" + name), columns)


def _release_failed_frames(error):
    # An exception traceback keeps the unwound _process/_check frames alive,
    # including DispatchEx's app and worksheet/column COM wrappers. Release
    # those references before CoUninitialize, while retaining the traceback's
    # filenames and line numbers and the original failure. In-process callers
    # must also be able to remove an unsuccessfully checked temporary file.
    pending = [error]
    seen = set()
    while pending:
        failure = pending.pop()
        if id(failure) in seen:
            continue
        seen.add(id(failure))
        # Start at a known private worker frame. An unrelated exception which
        # happened to be active in the caller must not have its locals cleared.
        tb = failure.__traceback__
        owned = (_process.__code__, _write.__code__, _check.__code__, _column.__code__)
        while tb is not None and tb.tb_frame.f_code not in owned:
            tb = tb.tb_next
        if tb is not None:
            traceback.clear_frames(tb)
        pending.extend(e for e in (failure.__cause__, failure.__context__) if e is not None)


def produce(template, target, workbook):
    import pythoncom

    pythoncom.CoInitialize()
    try:
        _process(template, target, workbook)
    except BaseException as error:
        _release_failed_frames(error)
        raise
    finally:
        pythoncom.CoUninitialize()


def main():
    folder = Path(sys.argv[1]).resolve(strict=True)
    template = transfer.TEMPLATE.read_bytes()
    if hashlib.sha256(template).hexdigest() != transfer.TEMPLATE_HASH:
        raise ValueError("VoltLab 原生 OPJU 模板校验失败")
    # Only load our own verified template, never a user-supplied project.
    path = folder / "empty.opju"
    with path.open("xb") as fp:
        fp.write(template)
    produce(path, folder / "figure.opju", transfer.read(folder))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error) or type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
