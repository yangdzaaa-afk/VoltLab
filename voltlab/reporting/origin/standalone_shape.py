"""Pinned native single/multicolumn OPJU schema reshape.

This is not a general Origin file writer. Reuses independently tested
worksheet/data encoders and verified synthetic carrier/donor records.
No part of the generation or verification path invokes Origin.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

import numpy as np

if __package__:
    from . import standalone_catalog as codec
else:  # standalone development/CLI tests of the candidate module
    import standalone_catalog as codec


MANIFEST_KEYS = {"format", "sha256", "file_bytes", "container_build", "schema"}
AUXILIARY = ("Book1_A", "Book1_B")
PAIR_SHEETS = codec.SHEETS + tuple(name + "2" for name in codec.SHEETS)
MAX_X_GROUPS = 255  # observed one-byte property group; no silent wrap


def require(condition, message):
    codec.require(condition, message)


def dataset_name(sheet, idx):
    return f"VoltLab_{codec.letter(idx)}" + (f"@{sheet}" if sheet > 1 else "")


def sheet_headers(raw, from_offset):
    """Recognize the exact 409-byte worksheet headers verified on our carriers."""
    for p in codec.marker_positions(raw, from_offset):
        try:
            h, z = codec.unpack_rle(raw, p, 0x80, 409)
        except (ValueError, IndexError):
            continue
        if (
            len(h) == 409
            and h[:2] == b"\0\0"
            and h[2] in (94, 222, 126)
            and h[3] == 0
            and h[208:210] == b"Pd"
        ):
            yield p, z, h


@dataclass(frozen=True)
class Record:
    cid: int
    start: int
    stop: int
    header: bytearray
    text: list[str] | None
    body: int
    prop: tuple

    @property
    def kind(self):
        return "T" if self.text is not None else {0: "Y", 1: "N", 3: "X"}[self.prop[3][17]]


class Carrier:
    """Full framed data/property inventory; all named sheets must match."""

    def __init__(self, raw, schema):
        self.raw = raw
        self.build, _ = codec.layout(raw, schema)
        rr = list(codec.scan_records(raw))
        start = rr[-1][2] + 4
        pp = {cid: (i, e, p, h, l) for cid, i, e, p, h, l in codec.scan_props(raw, start)}
        require(len(rr) == len(pp) and set(pp) == set(range(1, len(rr) + 1)), "source census")
        self.records = {}
        for cid, (name, i, stop, h, v, body) in enumerate(rr, 1):
            require(name not in self.records, "duplicate dataset")
            self.records[name] = Record(cid, i, stop, h, v, body, pp[cid])
        self.sheets = {}
        heads = list(sheet_headers(raw, start))
        require(len(heads) == len(schema) + 1, "unknown sheet count")
        props = sorted(pp.items(), key=lambda pair: pair[1][0])
        by_id = {r.cid: n for n, r in self.records.items()}
        for j, (i, z, h) in enumerate(heads):
            stop = heads[j + 1][0] if j + 1 < len(heads) else len(raw)
            span = [(cid, x) for cid, x in props if i <= x[0] < stop]
            require(
                bool(span) and len(span) == codec.uint(h, 0x2B, 2) == codec.uint(h, 0x151),
                "sheet header or column census",
            )
            require(codec.uint(h, 301) == max(0, j - 1), "unknown sheet number")
            require(
                all(a[1][2] + 2 == b[1][0] for a, b in zip(span, span[1:])),
                "unknown inter-column framing",
            )
            names = list(AUXILIARY) if j == 0 else [dataset_name(j, i) for i in range(1, len(span) + 1)]
            require([by_id[cid] for cid, _ in span] == names, "dataset / property sheet order")
            self.sheets[j] = (i, z, h, span)
        self.datastart = rr[0][1]
        self.dataend = rr[-1][2] + 4
        require(all(a[2] + 4 == b[1] for a, b in zip(rr, rr[1:])), "nonconsecutive data records")
        require(tuple(self.records)[:2] == AUXILIARY, "auxiliary workbook order")
        for name, rec in self.records.items():
            short = name.split("_", 1)[1].split("@", 1)[0].encode("ascii")
            require(rec.prop[3][18:30].split(b"\0", 1)[0] == short, "column short name / record mismatch")
        for n in AUXILIARY:
            require(codec.uint(self.records[n].header, 0x21) == 0, "auxiliary workbook contains data")

    @classmethod
    def pinned(cls, raw, manifest):
        require(
            type(manifest) is dict and set(manifest) == MANIFEST_KEYS, "unrecognized carrier manifest"
        )
        require(
            manifest["format"] == "voltlab-opju-carrier/1"
            and hashlib.sha256(raw).hexdigest() == manifest["sha256"]
            and len(raw) == manifest["file_bytes"],
            "carrier SHA/size mismatch",
        )
        require(
            tuple(x[0] for x in manifest["schema"]) in (codec.SHEETS, PAIR_SHEETS),
            "carrier event sheet family",
        )
        obj = cls(raw, manifest["schema"])
        require(obj.build == manifest["container_build"], "carrier build mismatch")
        return obj


def grouped(columns, extra):
    """Every ordinary source/data group has X then Y, then optional N fields."""
    i = 0
    while i < len(columns):
        require(
            i + 1 < len(columns) and columns[i][2] == "X" and columns[i + 1][2] == "Y",
            "unverified X/Y column sequence",
        )
        rows = len(columns[i][3])
        require(len(columns[i + 1][3]) == rows, "X/Y extent mismatch")
        i += 2
        while extra and i < len(columns) and columns[i][2] == "N":
            require(len(columns[i][3]) == rows, "auxiliary raw/result extent mismatch")
            i += 1


def _view_contract(book, family):
    kinds = {name: "".join(c[2] for c in cols) for name, cols in book.items()}
    require(
        kinds["Record"] == "TTT"
        and kinds["View"] == "NT"
        and kinds["Style"] == "N" * 13
        and kinds["Text"] == "TT"
        and kinds["Fit"] in ("T", "TYYY"),
        "unverified dynamic fixed-sheet schema",
    )
    for name in ("Plot", "Raw", "Results"):
        grouped(book[name], name != "Plot")
    lines = len(book["Plot"]) // 2
    require(1 <= lines <= MAX_X_GROUPS, "unverified dynamic X-group count")
    require(all(len(c[3]) == lines for c in book["Style"]), "style extent does not match plot count")
    require(
        all(len(c[3]) == 46 for c in book["View"]) and all(len(c[3]) == 5 for c in book["Text"]),
        "event worksheet extent",
    )
    require(
        len({len(c[3]) for c in book["Record"]}) == 1 and len({len(c[3]) for c in book["Fit"]}) == 1,
        "metadata/fit extent",
    )
    view = book["View"][0][3]
    require(view[0] == 1 and view[1] == 0 and view[2] == lines, "event/curve count")
    require(
        np.array_equal(book["Style"][0][3], np.arange(1, 2 * lines, 2))
        and np.array_equal(book["Style"][1][3], np.arange(2, 2 * lines + 1, 2)),
        "style column bindings",
    )
    if family == "single":
        require(view[45] == 1, "single event cannot support a multicolumn legend")
    elif family == "multicolumn":
        cols = int(view[45])
        require(
            view[45] == cols
            and cols in (2, 3)
            and 7 * (cols - 1) < lines <= 7 * cols
            and view[33] == 1
            and view[12] == 0,
            "unverified multicolumn event layout",
        )
        # The caller runs existing multicolumn.validate_book as part of production.
    else:
        raise ValueError("unverified dynamic event family")
    return lines


def is_partial(record):
    fields = [
        value
        for group, field, value in zip(*(c[3] for c in record), strict=True)
        if group == "VoltLab" and field == "partial"
    ]
    require(
        len(fields) == 1 and fields[0] in ("true", "false"),
        "missing or ambiguous stage/saved measurement metadata",
    )
    return fields[0] == "true"


def target_schema(book, family):
    schema = codec.schema_of(book)
    if family == "pair":
        require(tuple(book) == PAIR_SHEETS, "unverified related two-view worksheet family")
        _view_contract({name: book[name] for name in codec.SHEETS}, "single")
        _view_contract({name: book[name + "2"] for name in codec.SHEETS}, "single")
        require(
            not is_partial(book["Record"]) and not is_partial(book["Record2"]),
            "paired exports cannot contain a stage snapshot",
        )
        require(
            "".join(c[2] for c in book["Fit"]) == "T" and "".join(c[2] for c in book["Fit2"]) == "TYYY",
            "unverified source / fit workbook roles",
        )
        require(
            len(book["Raw"]) == len(book["Raw2"])
            and all(
                a[:3] == b[:3] and np.array_equal(a[3], b[3])
                for a, b in zip(book["Raw"], book["Raw2"], strict=True)
            ),
            "related source worksheets differ",
        )
    else:
        require(tuple(book) == codec.SHEETS, "unverified dynamic worksheet family")
        _view_contract(book, "single" if family == "stage" else family)
        require(is_partial(book["Record"]) == (family == "stage"), "stage/saved event family mismatch")
    return schema


def donor_for(carrier, donors, sheet, idx, kind):
    n = dataset_name(sheet, idx)
    for obj in (carrier, *donors):
        rec = obj.records.get(n)
        if rec is not None and rec.kind == kind:
            return rec
    # Only proven extended-column forms may be cloned to new positions.
    require(idx >= 3, "no approved donor for leading worksheet column")
    for obj in (carrier, *donors):
        if sheet not in obj.sheets:
            continue
        for j in range(3, len(obj.sheets[sheet][3]) + 1):
            rec = obj.records[dataset_name(sheet, j)]
            if rec.kind == kind:
                return rec
    raise ValueError("no approved typed column donor")


def prepare(carrier, donors, source_manifest, workbook, family):
    schema = target_schema(workbook, family)
    src = Carrier.pinned(carrier, source_manifest)
    expected_names = PAIR_SHEETS if family == "pair" else codec.SHEETS
    require(
        tuple(x[0] for x in source_manifest["schema"]) == expected_names, "source event family mismatch"
    )
    typed = [Carrier.pinned(raw, manifest) for raw, manifest in donors]
    target = {}
    for sid, (sheet, columns) in enumerate(workbook.items(), 1):
        alloc = max(len(c[3]) for c in columns)
        for i, (title, comment, k, values) in enumerate(columns, 1):
            target[dataset_name(sid, i)] = (sid, i, title, comment, k, values, alloc)
    requested = set(target) | set(AUXILIARY)
    # Preserve original surviving stream order, append newly constructed columns.
    order = [n for n in src.records if n in requested]
    order.extend(n for n in target if n not in src.records)
    require(len(set(order)) == len(order) == len(requested) < 65536, "unverified global column-id count")
    ids = {n: i for i, n in enumerate(order, 1)}
    association = {}
    selected = {}
    for sid, (sheet, columns) in enumerate(workbook.items(), 1):
        last_x = None
        group = 0
        for idx, (_, _, kind, _) in enumerate(columns, 1):
            n = dataset_name(sid, idx)
            if kind == "X":
                last_x = ids[n]
                group += 1
            require(group <= MAX_X_GROUPS, "unverified dynamic X-group count")
            # N is a special case: property may point to X, data header does not.
            pp = last_x if kind in ("Y", "N") and last_x else 0
            dp = last_x if kind == "Y" and last_x else 0
            association[n] = (pp, dp, group)
            selected[n] = donor_for(src, typed, sid, idx, kind)
    return schema, src, target, order, ids, association, selected


def validate_dynamic(carrier, donors, source_manifest, workbook, *, family="single"):
    """Preflight exact approved bytes, worksheet patterns, values and donor coverage."""
    prepare(carrier, donors, source_manifest, workbook, family)


def assemble(raw, patches):
    size = len(raw) + sum(len(repl) - (end - start) for start, end, repl in patches)
    require(0 < size <= codec.MAX_FILE_SIZE, "dynamic output byte budget")
    out = bytearray(size)
    a = b = 0
    for start, end, repl in sorted(patches, key=lambda x: x[0]):
        require(a <= start < end <= len(raw), "overlapping dynamic structural patches")
        n = start - a
        out[b : b + n] = raw[a:start]
        b += n
        out[b : b + len(repl)] = repl
        b += len(repl)
        a = end
    out[b:] = raw[a:]
    require(len(out) == size, "dynamic output assembly extent")
    struct.pack_into("<I", out, codec.SIZE_OFFSET, size)
    return bytes(out)


def verify_dynamic(data, schema, build, workbook, order, ids, association):
    """Independent codec readback plus exact worksheet/name/association checks."""
    codec.verify_output(data, {"schema": schema, "container_build": build}, workbook)
    checked = Carrier(data, schema)
    require(list(checked.records) == order, "output global data stream order")
    for sid, (sheet, cols) in enumerate(workbook.items(), 1):
        _, _, h, span = checked.sheets[sid]
        alloc = max(len(c[3]) for c in cols)
        require(len(span) == len(cols) and codec.uint(h, 0x52) == alloc, "output sheet dimensions")
        for idx, col in enumerate(cols, 1):
            n = dataset_name(sid, idx)
            rec = checked.records[n]
            cid, prop = span[idx - 1]
            p = prop[3]
            pp, dp, group = association[n]
            require(cid == rec.cid == ids[n] and codec.uint(p, 4, 2) == cid, "output column id")
            require(
                codec.uint(p, 35, 2) == pp and codec.uint(rec.header, 0x52, 2) == dp and p[51] == group,
                "output column association",
            )
            require(
                codec.uint(rec.header, 0x19) == alloc
                and codec.uint(rec.header, 0x21) == codec.uint(p, 11) == len(col[3]),
                "output allocated / used rows",
            )
            if col[2] == "T":
                # The common text reader returns only used rows. Verify the
                # remaining allocation is entirely empty as well.
                used = len(col[3])
                rows, pos = codec.var(data, rec.body + 1)
                require(rows == alloc, "text allocation")
                for i in range(rows):
                    length, pos = codec.var(data, pos)
                    require(i < used or length == 0, "nonempty allocated text tail")
                    pos += length
                require(pos == rec.stop, "text record boundary")


def encode_dynamic(carrier, donors, source_manifest, workbook, *, family="single"):
    """Build a fresh pinned-family data stream and worksheet column inventory."""
    schema, src, target, order, ids, association, selected = prepare(
        carrier, donors, source_manifest, workbook, family
    )
    new_props = {}
    stream = bytearray()
    for n in order:
        if n in AUXILIARY:
            rec = src.records[n]
            stream += src.raw[rec.start : rec.stop + 4]
            continue
        sid, index, title, comment, kind, vals, alloc = target[n]
        donor = selected[n]
        h = donor.header.copy()
        ph = donor.prop[3].copy()
        name = n.encode("ascii")
        short = codec.letter(index).encode("ascii")
        require(len(name) < 24 and len(short) < 12, "unverified dataset or property short name width")
        h[88:112] = name.ljust(24, b"\0")
        ph[18:30] = short.ljust(12, b"\0")
        pp, dp, group = association[n]
        require(codec.uint(h, 0x1D) == 0 and codec.uint(ph, 7) == 0, "nonzero source range")
        struct.pack_into("<H", h, 0x52, dp)
        struct.pack_into("<H", ph, 4, ids[n])
        struct.pack_into("<H", ph, 35, pp)
        ph[51] = group
        struct.pack_into("<I", ph, 11, len(vals))
        block = codec.text_record(h, vals, alloc) if kind == "T" else codec.numeric_record(h, vals, alloc)
        stream += block + b"\0" * 4
        require(len(stream) <= codec.MAX_FILE_SIZE, "dynamic data-stream budget")
        new_props[n] = codec.rle(ph) + codec.rle(codec.label_bytes(title, comment), 0) + b"\x0a\0"
    patches = [(src.datastart, src.dataend, stream)]
    for sid, (sheet, columns) in enumerate(workbook.items(), 1):
        p, e, h, span = src.sheets[sid]
        nh = h.copy()
        cnt = len(columns)
        struct.pack_into("<H", nh, 0x2B, cnt)
        struct.pack_into("<I", nh, 0x151, cnt)
        struct.pack_into("<I", nh, 0x52, max(len(c[3]) for c in columns))
        if sheet.removesuffix("2") in ("Plot", "Raw", "Results"):
            nh[0x68] = int(sum(c[2] == "X" for c in columns) > 1)
        ps = span[0][1][0]
        pe = span[-1][1][2] + 2
        new = b"".join(new_props[dataset_name(sid, j)] for j in range(1, cnt + 1))
        patches.extend(((p, e, codec.rle(nh)), (ps, pe, new)))
    result = assemble(src.raw, patches)
    verify_dynamic(result, schema, src.build, workbook, order, ids, association)
    return result
