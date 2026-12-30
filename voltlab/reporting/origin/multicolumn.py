"""Data mapping for the separately verified single-graph multi-column event."""

from itertools import zip_longest

from voltlab.reporting.origin import schema, sheets


def requested(spec):
    legend = spec.get("native", {}).get("legend") if isinstance(spec, dict) else None
    return bool(legend and legend["columns"] > 1)


def legend_rows(entries, columns):
    """Matplotlib fills columns; Origin label -al fills rows."""
    if columns < 1 or columns > len(entries):
        raise ValueError("Invalid legend columns")
    n, remainder = divmod(len(entries), columns)
    groups = []
    start = 0
    for column in range(columns):
        end = start + n + (column < remainder)
        groups.append(entries[start:end])
        start = end
    return [entry for row in zip_longest(*groups) for entry in row if entry is not None]


def _expected(count, columns):
    if columns not in (2, 3) or not 7 * (columns - 1) < count <= 7 * columns:
        raise ValueError("多栏图例仅支持当前原生单图的两栏或三栏范围")
    return legend_rows([rf"\l({i}) %({i},@L)" for i in range(1, count + 1)], columns)


def validate_book(book):
    """Independently check layout, plot correspondence and immutable links."""
    if tuple(book) != sheets.SHEETS:
        raise ValueError("多栏图例 OPJU 工作表架构无效")
    view = book["View"][0][3]
    if len(view) != len(schema.FIELDS):
        raise ValueError("多栏图例 OPJU View 架构无效")
    raw_count, raw_columns = (view[schema.ROWS[k] - 1] for k in ("curves", "legendColumns"))
    count, columns = int(raw_count), int(raw_columns)
    if (count, columns) != (raw_count, raw_columns):
        raise ValueError("多栏图例曲线数或栏数无效")
    expected = _expected(count, columns)
    if (
        view[schema.ROWS["xlog"] - 1]
        or not view[schema.ROWS["legend"] - 1]
        or len(book["Plot"]) != 2 * count
        or book["Text"][0][3][4] != "\n".join(expected)
    ):
        raise ValueError("多栏图例曲线、坐标或链接对应关系无效")


def workbook(spec):
    native = spec["native"]
    legend = native["legend"]
    if not legend or native["x"]["logarithmic"] or spec["metadata"].get("partial"):
        raise ValueError("多栏图例暂仅支持完整的原生线性单图")
    labels = [line["label"] for line in native["lines"]]
    if list(legend["labels"]) != labels or any(value.startswith("_") for value in labels):
        raise ValueError("多栏图例暂仅支持曲线与图例一一对应的普通单图")
    expected = _expected(len(labels), legend["columns"])
    book = sheets.sheets(spec)
    values = book["Text"][0][3]
    if values[4].splitlines() != [rf"\l({i}) %({i},@L)" for i in range(1, len(labels) + 1)]:
        raise ValueError("多栏图例原链接无法确认")
    values[4] = "\n".join(expected)
    validate_book(book)
    return book
