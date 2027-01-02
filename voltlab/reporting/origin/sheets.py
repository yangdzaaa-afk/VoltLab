"""Map physical units, data columns, analysis and style to plain worksheet data."""

import re

import numpy as np

from voltlab.reporting.origin import schema
from voltlab.reporting.origin.specification import as_text

SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"
SUB = "₀₁₂₃₄₅₆₇₈₉₊₋"
DIGITS = "0123456789+-"
SHEETS = ("Plot", "Raw", "Results", "Record", "View", "Style", "Text", "Fit")
# The OrgLab1040 text column saved only 799 UTF-8 bytes of a longer cell
# in the Windows 15-curve candidate. Keep every Record value byte by
# splitting at Unicode character boundaries, not at a character count.
# Leave margin below the observed bound instead of relying on the edge.
RECORD_CELL_BYTES = 768


def rich_label(text):
    """Escape literal slashes first. Only emit known scientific superscripts/subscripts."""
    text = text.replace("\\", "\\\\").replace("\u200b", "")
    for digits, code in ((SUPER, "+"), (SUB, "-")):
        mapping = str.maketrans(digits, DIGITS)
        text = re.sub(
            "[" + digits + "]+", lambda match: "\\" + code + "(" + match[0].translate(mapping) + ")", text
        )
    return text


def _display(text):
    # Origin long names and comments are labels, not LabTalk commands. Prevent
    # second-level substitutions in the linked legend. Keep literal sources in Record.
    if re.search(r"[%$]\(", text):
        raise ValueError("图例或标题含 Origin 变量引用，请改用普通文字后再导出 OPJU")
    return rich_label(text.replace("\n", " "))


def _axis(axis, key):
    lo, hi = axis["limits"]
    labels = axis["tickLabels"]
    decimals = max((len(label.partition(".")[2]) for label in labels), default=0)
    if not axis["logarithmic"] and decimals > 14:
        raise ValueError("当前坐标精度超出 OPJU 刻度验证范围，请换用合适的显示单位或选择 PNG、SVG、PDF")
    ticks = {"in": 5, "out": 10, "inout": 15}[axis["tickDirection"]]
    values = dict(
        min=min(lo, hi),
        max=max(lo, hi),
        reverse=int(lo > hi),
        step=axis["step"] or 1.0,
        tickSize=axis["labelSize"],
        titleSize=axis["title"]["size"],
        thickness=axis["thickness"],
        ticks=ticks,
        majorLength=axis["majorLength"],
        minorLength=axis["minorLength"],
        grid=int(axis["grid"]),
        decimals=0 if axis["logarithmic"] else min(decimals, 14),
        first=axis["ticks"][0] if axis["ticks"] else min(lo, hi),
    )
    return {key + k: v for k, v in values.items()}


def view(native):
    left, bottom, width, height = native["box"]
    legend = native["legend"]
    x, y, w, h = legend["box"] if legend else (0, 0, 0, 0)
    settings = dict(
        schema=1,
        rendered=0,
        curves=len(native["lines"]),
        width=native["width"],
        height=native["height"],
        left=left,
        bottom=bottom,
        plotWidth=width,
        plotHeight=height,
        xlog=int(native["x"]["logarithmic"]),
        font=schema.FONTS.index(native["font"]) + 1,
        **_axis(native["x"], "x"),
        **_axis(native["y"], "y"),
        legend=int(bool(legend)),
        legendSize=legend["size"] if legend else 0,
        legendLeft=x,
        legendBottom=y,
        legendWidth=w,
        legendHeight=h,
        titleSize=native["title"]["size"],
        hasTitle=int(bool(native["title"]["text"])),
        legendColumns=legend["columns"] if legend else 1,
    )
    return [settings[key] for key in schema.FIELDS]


def numeric(title, values, designation="Y", comment="", *, allow_gaps=False):
    values = np.asarray(values)
    if values.ndim != 1 or not len(values) or values.dtype.kind not in "iuf":
        raise ValueError("原生工程的数值列必须为非空一维数组")
    if values.dtype.kind in "iu" and (int(values.max()) > 2**53 or int(values.min()) < -(2**53)):
        raise ValueError("原始整数超出 Origin 双精度精确范围，请使用 VLT 保留原码")
    values = values.astype(np.float64, copy=False)
    if (
        np.isinf(values).any()
        or (values == schema.MISSING).any()
        or (not allow_gaps and np.isnan(values).any())
    ):
        raise ValueError("数值列包含非有限值或 Origin 保留的缺测值")
    if allow_gaps and np.isnan(values).any():
        values = np.where(np.isnan(values), schema.MISSING, values)
    return (title, comment, designation, values)


def text(title, values):
    return (title, "", "T", list(values))


def worksheet(tables):
    return [
        numeric(header, values, "X" if i == 0 else "Y" if i == 1 else "N", title)
        for title, headers, arrays, _ in tables
        for i, (header, values) in enumerate(zip(headers, arrays, strict=True))
    ]


def _record_chunks(value):
    start = 0
    size = 0
    for i, char in enumerate(value):
        width = len(char.encode("utf-8"))
        if size + width > RECORD_CELL_BYTES:
            yield value[start:i]
            start, size = i, 0
        size += width
    yield value[start:]


def _record(spec):
    rows = []

    def add(group, name, value):
        value = value if isinstance(value, str) else as_text(value)
        for i, chunk in enumerate(_record_chunks(value)):
            rows.append((group, name if i == 0 else "↳", chunk))

    for key, value in spec["metadata"].items():
        if key == "notes":
            for i, note in enumerate(value, 1):
                add("Analysis", str(i), note)
        elif key == "parameters":
            for param, setting in value.items():
                add("Parameters", str(param), setting)
        else:
            add("VoltLab", key, value)
    for group, name, value in spec.get("extracted", ((), ()))[1]:
        add(group, name, value)
    for i, (name, headers, _, meta) in enumerate(spec["raw"], 1):
        group = f"Raw {i}"
        add(group, "Source", name)
        add(group, "Columns", headers)
        for key, value in meta.items():
            add(group, str(key), value)
    return [
        text(key, values) for key, values in zip(("Group", "Field", "Value"), zip(*rows), strict=True)
    ]


def _fit(spec):
    results = spec["metadata"].get("tafel")
    if results:
        return [
            text("Series", [r[0] for r in spec["result"]]),
            *[
                numeric(label, [fit[key] for fit in results])
                for key, label in (
                    ("slope_mV_dec", "Slope (mV/dec)"),
                    ("intercept_mV", "Intercept (mV)"),
                    ("r2", "R²"),
                )
            ],
        ]
    if fit := spec["metadata"].get("linearFit"):
        return [
            text("Series", [spec["result"][0][1][1]]),
            *[numeric(key, [value]) for key, value in fit.items()],
        ]
    if spec["metadata"]["parameters"].get("mode") == "cap":
        _, headers, (x, y), _ = spec["result"][0]
        slope, intercept = np.polyfit(x, y, 1)
        return [
            text("Series", [headers[1]]),
            numeric("Slope", [slope]),
            numeric("Intercept", [intercept]),
            numeric("R²", [np.corrcoef(x, y)[0, 1] ** 2]),
        ]
    return [text("Analysis", ["See Results and Record for data and conditions."])]


def sheets(spec):
    native = spec["native"]
    x, y = (_display(native[axis]["title"]["text"]) for axis in "xy")
    plot, entries = [], []
    for i, line in enumerate(native["lines"], 1):
        label = line["label"]
        if not label.startswith("_"):
            entries.append(r"\l(" + str(i) + ") %(" + str(i) + ",@L)")
            title = _display(label)
        else:
            title = (
                f"Fit {i}"
                if spec["metadata"]["parameters"].get("mode") in ("cap", "tafel")
                else f"Line {i}"
            )
        plot.extend(
            (
                numeric(x, line["x"], "X", allow_gaps=True),
                numeric(title, line["y"], "Y", y, allow_gaps=True),
            )
        )
    strings = [
        native["font"],
        x,
        y,
        _display(native["title"]["text"]),
        "\n".join(entries) if native["legend"] else "",
    ]
    result = dict(
        Plot=plot,
        Raw=worksheet(spec["raw"]),
        Results=worksheet(spec["result"]) + worksheet(spec.get("extracted", ((), ()))[0]),
        Record=_record(spec),
        View=[numeric("Value", view(native), "N"), text("Field", schema.FIELDS)],
        Style=[numeric(key, v, "N") for key, v in zip(schema.CURVES, zip(*spec["styles"]), strict=True)],
        Text=[text("Value", strings), text("Field", schema.STRINGS)],
        Fit=_fit(spec),
    )
    for columns in result.values():
        for title, comment, kind, values in columns:
            if not title or len(title) > 255 or len(comment) > 1000 or "\0" in title + comment:
                raise ValueError("Origin 列名或注释无效，请缩短曲线名后重试")
            if kind == "T" and any(not isinstance(v, str) or "\0" in v or len(v) > 30000 for v in values):
                raise ValueError("原生工程文字过长或含非法字符")
    return result
