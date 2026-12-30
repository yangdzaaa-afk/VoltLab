"""Manifest-bound, experimental native OPJU carrier writer.

Reads/writes only project-file bytes. No Origin/COM, registry, SDK or GUI
imports. File grammar based on publicly documented format evidence at
pquarterman17/quantized commit 956528d3ee9ecf23750f44db927a49a075b88208
(docs/origin_project_format.md); implementation here independently
constructed for our fixed carrier. Not a general OPJU writer.
"""

import argparse
import hashlib
import json
import math
import struct
from datetime import datetime
from pathlib import Path

import numpy as np

SUPPORTED_BUILDS = (b"4.3835", b"4.3836")
MISSING = -1.23456789e-300
SHEETS = ("Plot", "Raw", "Results", "Record", "View", "Style", "Text", "Fit")
COUNTS = (8, 8, 8, 3, 2, 13, 2, 1)
DESIGNATIONS = {"X": 3, "Y": 0, "N": 1, "T": 1}
SIZE_OFFSET = 194
MAX_ROWS = 1_000_000
MAX_CELLS = 8_000_000
MAX_FILE_SIZE = 96 * (1 << 20)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def uint(raw, offset, width=4):
    return int.from_bytes(raw[offset : offset + width], "little")


def var(raw, i):
    v = 0
    for s in range(0, 70, 7):
        b = raw[i]
        i += 1
        v |= (b & 127) << s
        if b < 128:
            return v, i
    raise ValueError("oversized varint")


def vb(v):
    require(v >= 0, "negative varint")
    b = bytearray()
    while v > 127:
        b.append((v & 127) | 128)
        v >>= 7
    b.append(v)
    return bytes(b)


def unpack_rle(raw, i, marker, limit):
    require(raw[i] == marker, "unexpected RLE marker")
    count, p = var(raw, i + 1)
    end = p + count
    require(end <= len(raw), "RLE size")
    out = bytearray()
    while p < end:
        token = raw[p]
        p += 1
        if token < 128:
            out += raw[p : p + token]
            p += token
        elif token < 192:
            out += bytes((token & 63) + 3)
        else:
            out += bytes((raw[p],)) * ((token & 63) + 3)
            p += 1
        require(len(out) <= limit, "RLE expansion exceeds gate")
    require(p == end, "RLE stream mismatch")
    return out, end


def rle(raw, marker=0x80):
    b = bytearray()
    i = 0
    while i < len(raw):
        n = 1
        while i + n < len(raw) and raw[i + n] == raw[i] and n < 66:
            n += 1
        if n >= 3:
            b.append((0x80 if raw[i] == 0 else 0xC0) | (n - 3))
            if raw[i]:
                b.append(raw[i])
            i += n
            continue
        start = i
        i += n
        while (
            i < len(raw)
            and i - start <= 125
            and not (i + 2 < len(raw) and raw[i] == raw[i + 1] == raw[i + 2])
        ):
            i += 1
        b.append(i - start)
        b += raw[start:i]
    return bytes([marker]) + vb(len(b)) + b


def fletcher(body):
    """Fletcher u32 sums with bounded NumPy scratch, exactly modulo 2**32."""
    if len(body) % 4:
        body += bytes((-len(body)) % 4)
    words = np.frombuffer(body, dtype="<u4")
    a = b = 0
    for start in range(0, len(words), 262144):
        prefix = np.cumsum(words[start : start + 262144], dtype=np.uint64)
        if prefix.size:
            b = (b + int(prefix.sum(dtype=np.uint64)) + a * prefix.size) & 0xFFFFFFFF
            a = (a + int(prefix[-1])) & 0xFFFFFFFF
    return a, b


def marker_positions(raw, start=0):
    i = start - 1
    while (i := raw.find(b"\x80", i + 1)) != -1:
        yield i


def scan_records(raw):
    # The file's dataset records are non-overlapping and wholly framed.
    # Skip each validated body, instead of walking every compressed-data byte.
    i = -1
    while (i := raw.find(b"\x80", i + 1)) != -1:
        marker = 0x80
        try:
            h, end = unpack_rle(raw, i, marker, 147)
            require(len(h) == 147, "not dataset header")
            own_name = h[88:].split(b"\0", 1)[0].decode("ascii")
            require(own_name and all(c.isalnum() or c in "_@.-" for c in own_name), "dataset name")
            require(raw[end : end + 9] == b"\x18" + struct.pack("<Q", 24), "preface")
            body = end + 26
            require(raw[body - 1 : body + 1] == b"\x0a\x05", "dataset mode")
            allocated, p = var(raw, body + 1)
            require(allocated == uint(h, 0x19), "allocated extent")
            used = uint(h, 0x21)
            require(0 <= used <= allocated <= MAX_ROWS, "dataset extent")
            text = raw[end + 9 : end + 25] == b"\x22" * 16
            if text:
                require(h[0x17] == 0x40 and h[0x3E] == 0x94, "typed text marker")
                values = []
                for _ in range(allocated):
                    length, p = var(raw, p)
                    require(length < (h[0x3D] | h[0x92] << 8), "text width")
                    values.append(raw[p : p + length].decode("utf-8"))
                    p += length
                require(not any(values[used:]), "nonempty allocated text tail")
                stop = p
            else:
                length = uint(raw, end + 9, 8)
                require(length <= len(raw) - body, "body length")
                stop = body + length
                require(fletcher(raw[body:stop]) == struct.unpack_from("<II", raw, end + 17), "checksum")
                values = None
            require(raw[stop : stop + 4] == b"\0" * 4, "unknown record boundary")
        except (ValueError, IndexError, UnicodeDecodeError):
            continue
        yield own_name, i, stop, h, values[:used] if text else None, body
        i = stop + 3


def scan_props(raw, start=0):
    for i in marker_positions(raw, start):
        marker = 0x80
        try:
            h, end = unpack_rle(raw, i, marker, 519)
            require(len(h) == 519 and h[0] == 16, "not worksheet property")
            cid = uint(h, 4, 2)
            require(cid > 0, "property id")
            label, stop = unpack_rle(raw, end, 0, 1 << 16)
            require(raw[stop : stop + 2] == b"\x0a\0", "label suffix")
        except (ValueError, IndexError):
            continue
        yield cid, i, end, stop, h, label


def float_value(value):
    value = float(value)
    require(math.isfinite(value), "non-finite input")
    if value == MISSING:
        return b"\x65"
    raw = struct.pack("<d", value)
    if raw == bytes(8):
        return b"\x64"
    payload = raw.lstrip(b"\0")
    return bytes([8 + 9 * len(payload)]) + payload


def numeric_record(h, values, alloc):
    require(h[0x3D] == 8 and not h[0x17] & 1, "not numeric carrier")
    h = h.copy()
    struct.pack_into("<I", h, 0x19, alloc)
    struct.pack_into("<I", h, 0x21, len(values))
    body = bytearray(b"\x05" + vb(alloc))
    # Bound the temporary join's Python-object count on long acquisitions.
    for start in range(0, len(values), 65536):
        body += b"".join(b"\x01" + float_value(v) for v in values[start : start + 65536])
    if alloc > len(values):
        body += vb(2 * (alloc - len(values))) + b"\x65"
    body = bytes(body)
    return rle(h) + b"\x18" + struct.pack("<QQII", 24, len(body), *fletcher(body)) + b"\x0a" + body


def text_record(h, values, alloc):
    require(h[0x17] == 0x40 and h[0x3E] == 0x94, "not text carrier")
    h = h.copy()
    encoded = []
    for value in values:
        require(isinstance(value, str) and "\0" not in value, "bad text")
        b = value.encode("utf-8")
        require(len(b) <= 768, "unverified text length")
        encoded.append(b)
    width = max(50, max(map(len, encoded), default=0) + 1, h[0x3D] | h[0x92] << 8)
    require(width < 65536, "text capacity")
    h[0x3D], h[0x92] = width & 255, width >> 8
    struct.pack_into("<I", h, 0x19, alloc)
    struct.pack_into("<I", h, 0x21, len(values))
    body = bytearray(b"\x05" + vb(alloc))
    for raw in encoded:
        body += vb(len(raw)) + raw
    body += b"\0" * (alloc - len(values))
    return rle(h) + b"\x18" + struct.pack("<Q", 24) + b"\x22" * 16 + b"\x0a" + body


def label_bytes(title, comments):
    require(isinstance(title, str) and isinstance(comments, str) and title, "invalid label")
    require(
        "\0" not in title + comments and "\r" not in title + comments and "\n" not in title + comments,
        "unverified label delimiters",
    )
    require(len(title) <= 255 and len(comments) <= 1000, "label bound")
    return (title + ("\r\n\r\n" + comments if comments else "") + "\0").encode("utf-8")


def read_transfer(folder):
    """Test/CLI import; production should pass the regular frozen workbook."""
    obj = json.loads((folder / "columns.json").read_text("utf-8"))
    number = 0
    for cols in obj.values():
        for c in cols:
            require(len(c) == 4 and c[2] in DESIGNATIONS, "bad transfer record")
            if c[2] != "T":
                require(c[3] is None, "numeric transfer must use npy")
                c[3] = np.load(folder / f"{number}.npy", allow_pickle=False)
                number += 1
    return obj


def letter(i):
    require(1 <= i <= 4096, "carrier column bound")
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def container(raw):
    """Exact observed format family and full-file-size guard."""
    require(isinstance(raw, bytes) and 194 + 4 < len(raw) <= MAX_FILE_SIZE, "container size")
    nl = raw.find(b"\n")
    header = raw[:nl].split()
    require(
        len(header) == 3
        and header[0] == b"CPYUA"
        and header[1] in SUPPORTED_BUILDS
        and nl + 6 + 172 == SIZE_OFFSET
        and uint(raw, nl + 1) == 3228303655
        and raw[nl + 5] == 0x11
        and uint(raw, SIZE_OFFSET) == len(raw),
        "unverified CPYUA build, framing or size",
    )
    # Actual API-written synthetic carriers have no old project preview.
    require(
        raw[58:66] == b"PrvwOPJU" and raw[66:74] == bytes(8),
        "carrier has an unknown or nonempty project preview",
    )
    return header[1].decode("ascii")


def schema_of(book):
    """Schema key contains only sheet names and column designations."""
    require(isinstance(book, dict) and 1 <= len(book) <= 32, "worksheet schema")
    out = []
    names = set()
    cells = 0
    for name, columns in book.items():
        require(
            isinstance(name, str)
            and name
            and name not in names
            and isinstance(columns, (list, tuple))
            and 0 < len(columns) <= 4096,
            "worksheet schema",
        )
        names.add(name)
        kinds = []
        allocated = max((len(c[3]) for c in columns), default=0)
        for c in columns:
            require(isinstance(c, (list, tuple)) and len(c) == 4, "bad workbook column")
            title, comments, kind, vals = c
            require(kind in DESIGNATIONS and 0 < len(vals) <= MAX_ROWS, "bad type or row count")
            label_bytes(title, comments)
            if kind == "T":
                require(
                    isinstance(vals, (list, tuple))
                    and all(
                        isinstance(v, str) and "\0" not in v and len(v.encode("utf-8")) <= 768
                        for v in vals
                    ),
                    "bad text vector or unverified width",
                )
            else:
                vals = np.asarray(vals)
                require(
                    vals.ndim == 1 and vals.dtype.kind in "fiu" and np.isfinite(vals).all(),
                    "bad numeric vector",
                )
                # Preserve the same integer precision contract as VoltLab sheets.
                if vals.dtype.kind in "iu":
                    require(
                        int(vals.min()) >= -(2**53) and int(vals.max()) <= 2**53,
                        "integer precision exceeds double storage",
                    )
                if name not in ("Plot", "Plot2"):
                    require(not np.any(vals == MISSING), "missing outside Plot")
            kinds.append(kind)
        cells += allocated * len(columns)
        require(cells <= MAX_CELLS, "standalone carrier cell budget exceeded")
        out.append([name, kinds])
    return out


def scan_sheet_headers(raw, start=0):
    """Known 409-byte RLE worksheet containers, never guessed from row counts."""
    for i in marker_positions(raw, start):
        try:
            h, end = unpack_rle(raw, i, 0x80, 409)
            if (
                len(h) == 409
                and h[:2] == bytes(2)
                and h[2] in (94, 222, 126)
                and h[3] == 0
                and h[208:210] == b"Pd"
            ):
                yield i, end, h
        except (ValueError, IndexError):
            continue


def sheet_blocks(raw, sheet_schema, matches, *, verify_rows=False):
    start = max(match[2] for match in matches.values()) + 4
    blocks = list(scan_sheet_headers(raw, start))
    require(len(blocks) == 1 + len(sheet_schema), "worksheet header census")
    require(
        uint(blocks[0][2], 0x2B, 2) == uint(blocks[0][2], 0x151) == 2 and uint(blocks[0][2], 0x52) == 32,
        "auxiliary worksheet extent",
    )
    out = {}
    for sid, (name, kinds) in enumerate(sheet_schema, 1):
        p, end, h = blocks[sid]
        require(uint(h, 0x2B, 2) == uint(h, 0x151) == len(kinds), "worksheet column count")
        bound = blocks[sid + 1][0] if sid + 1 < len(blocks) else len(raw)
        cols = [matches[(name, j)] for j in range(1, len(kinds) + 1)]
        require(
            all(end <= col[6] < col[8] <= bound for col in cols), "property outside declared worksheet"
        )
        extent = max(uint(col[3], 0x19) for col in cols)
        if verify_rows:
            require(uint(h, 0x52) == extent, "worksheet row count mismatch")
        out[name] = (p, end, h)
    return out


def layout(raw, sheet_schema):
    """Parse the complete dataset/property inventory; no inferred missing columns."""
    require(isinstance(sheet_schema, list) and sheet_schema, "manifest schema")
    build = container(raw)
    rows = list(scan_records(raw))
    records = {n: (cid, i, p, h, values, body) for cid, (n, i, p, h, values, body) in enumerate(rows, 1)}
    # Approved carriers store the worksheet properties after every dataset.
    # Reject an incompatible layout via census rather than scanning payloads.
    require(rows, "missing dataset records")
    prop_list = list(scan_props(raw, max(row[2] for row in rows) + 4))
    props = {cid: (i, e, p, h, l) for cid, i, e, p, h, l in prop_list}
    expected = 2 + sum(len(kinds) for _, kinds in sheet_schema)
    require(
        len(rows) == len(records) == len(prop_list) == len(props) == expected
        and set(props) == set(range(1, expected + 1)),
        "dataset/property census",
    )
    require({"Book1_A", "Book1_B"}.issubset(records), "carrier auxiliary workbook")
    # All admitted native synthetic carriers have precisely these two empty
    # auxiliary columns. Reject stale values or unexpected metadata here.
    for name, role in (("Book1_A", 3), ("Book1_B", 0)):
        cid, _, stop, header, text, body = records[name]
        _, _, _, prop, label = props[cid]
        require(
            uint(header, 0x19) == 32
            and uint(header, 0x21) == 0
            and header[0x3D] == 10
            and text is None
            and raw[body:stop] == bytes.fromhex("0520ffff20014000cefa")
            and uint(prop, 7) == uint(prop, 11) == 0
            and prop[0x11] == role
            and label == bytes(1),
            "carrier auxiliary workbook must be empty",
        )
    matched = set()
    matches = {}
    for sheet_idx, (name, kinds) in enumerate(sheet_schema, 1):
        for idx, kind in enumerate(kinds, 1):
            n = "VoltLab_" + letter(idx) + (f"@{sheet_idx}" if sheet_idx > 1 else "")
            require(n in records, "missing dataset: " + n)
            cid, i, stop, header, text, body = records[n]
            require(cid in props, "missing property: " + n)
            p, end, finish, prop, old_label = props[cid]
            require((text is not None) == (kind == "T"), "typed carrier storage")
            if kind != "T":
                require(header[0x3D] == 8 and not header[0x17] & 1, "numeric storage")
            require(
                uint(prop, 7) == 0
                and uint(prop, 11) == uint(header, 0x21)
                and prop[0x11] == DESIGNATIONS[kind],
                "property extent or role",
            )
            require(old_label.endswith(b"\0"), "label terminator")
            # Decode UTF8 in the pinned carrier as well as output.
            old_label[:-1].decode("utf8")
            matched.add(n)
            matches[(name, idx)] = (cid, i, stop, header, text, body, p, end, finish, prop, old_label)
    require(matched | {"Book1_A", "Book1_B"} == set(records), "unmatched carrier datasets")
    sheet_blocks(raw, sheet_schema, matches)
    return build, matches


def prepare_manifest(carrier, reference_book):
    """Run at development-time with a synthetic native oracle-validated carrier.

    The returned manifest contains no source data or old labels. Package only
    the approved carrier + manifest after native verification. This helper
    is NOT an approval or a claim that a supplied carrier is accepted.
    """
    schema = schema_of(reference_book)
    build, matches = layout(carrier, schema)
    sheet_blocks(carrier, schema, matches, verify_rows=True)
    for name, columns in reference_book.items():
        for idx, (title, comments, kind, vals) in enumerate(columns, 1):
            cid, _, _, h, text, _, _, _, _, prop, old_label = matches[(name, idx)]
            require(
                uint(h, 0x21) == len(vals) and old_label == label_bytes(title, comments),
                "reference carrier extent/label",
            )
            if kind == "T":
                # Created timestamp can differ between product and oracle capture.
                if name in ("Record", "Record2") and idx == 3:
                    created = 2
                    require(
                        reference_book[name][0][3][created] == "VoltLab"
                        and reference_book[name][1][3][created] == "created"
                        and text[:created] == vals[:created]
                        and text[created + 1 :] == vals[created + 1 :],
                        "reference text mismatch",
                    )
                    datetime.fromisoformat(text[created])
                    datetime.fromisoformat(vals[created])
                else:
                    require(text == vals, "reference carrier text")
    return dict(
        format="voltlab-opju-carrier/1",
        sha256=hashlib.sha256(carrier).hexdigest(),
        file_bytes=len(carrier),
        container_build=build,
        schema=schema,
    )


def decode_value(raw, i):
    """Independent decoder for the writer's literal/repeat subset."""
    t = raw[i]
    i += 1
    if t == 0x64:
        return 0.0, i
    if t == 0x65:
        return MISSING, i
    n, rem = divmod(t - 8, 9)
    require(rem == 0 and 1 <= n <= 8, "value tag")
    require(i + n <= len(raw), "short value")
    if n == 8:
        return struct.unpack_from("<d", raw, i)[0], i + 8
    return struct.unpack("<d", bytes(8 - n) + raw[i : i + n])[0], i + n


def decode_numeric(raw, body, stop, allocated, used):
    """Decode output using the documented independent value-segment grammar.

    Other valid Origin codecs (FPC, matrices, typed ints) are deliberately
    rejected here: the generated stream must be our verified subset.
    """
    require(raw[body] == 5, "numeric output mode")
    rows, i = var(raw, body + 1)
    require(rows == allocated and 0 <= used <= allocated <= MAX_ROWS, "numeric output row header")
    values = np.empty(used, dtype="<f8")
    n = 0
    while n < rows:
        code, i = var(raw, i)
        count = (code >> 1) ^ -(code & 1)
        require(count == -1 or count > 0, "unexpected generated segment")
        value, i = decode_value(raw, i)
        run = 1 if count == -1 else count
        require(n + run <= rows, "numeric output row overflow")
        if n < used:
            values[n : min(used, n + run)] = value
        if n + run > used:
            require(value == MISSING, "nonempty allocated tail")
        n += run
    require(i == stop, "numeric output record boundary")
    return values


def verify_output(data, manifest, workbook):
    schema = schema_of(workbook)
    require(schema == manifest["schema"], "manifest schema drift")
    build, matches = layout(data, schema)
    require(build == manifest["container_build"], "output build changed")
    sheet_blocks(data, schema, matches, verify_rows=True)
    for name, columns in workbook.items():
        for idx, (title, comments, kind, values) in enumerate(columns, 1):
            cid, _, stop, header, text, body, _, _, _, prop, label = matches[(name, idx)]
            used = uint(header, 0x21)
            require(
                used == len(values) and label == label_bytes(title, comments),
                "output column extent or labels",
            )
            if kind == "T":
                require(text == values, "output text mismatch")
            else:
                actual = decode_numeric(data, body, stop, uint(header, 0x19), used)
                expected = np.asarray(values, dtype="<f8")
                require(
                    np.array_equal(actual.view("<u8"), expected.view("<u8")),
                    "output numeric bits mismatch",
                )
    return sum(len(c[3]) for columns in workbook.values() for c in columns)


def encode(carrier, manifest, workbook):
    """Encode only an explicitly approved exact carrier and frozen workbook.

    Callers select the manifest by the whole schema. No fallback, no
    arbitrary paths/scripts, no implicit omission of unsupported columns.
    """
    require(
        type(manifest) is dict
        and set(manifest) == {"format", "sha256", "file_bytes", "container_build", "schema"},
        "unrecognized manifest",
    )
    require(
        manifest["format"] == "voltlab-opju-carrier/1"
        and hashlib.sha256(carrier).hexdigest() == manifest["sha256"]
        and len(carrier) == manifest["file_bytes"],
        "carrier SHA/size mismatch",
    )
    schema = schema_of(workbook)
    require(schema == manifest["schema"], "unsupported standalone workbook schema")
    build, matches = layout(carrier, schema)
    require(build == manifest["container_build"], "carrier build mismatch")
    changes = []
    blocks = sheet_blocks(carrier, schema, matches, verify_rows=True)
    for name, columns in workbook.items():
        allocated = max(len(c[3]) for c in columns)
        sheet_start, sheet_end, sheet_h = blocks[name]
        if uint(sheet_h, 0x52) != allocated:
            updated = sheet_h.copy()
            struct.pack_into("<I", updated, 0x52, allocated)
            changes.append((sheet_start, sheet_end, rle(updated)))
        for idx, (title, comments, kind, vals) in enumerate(columns, 1):
            cid, i, stop, header, text, body, p, end, finish, prop, old_label = matches[(name, idx)]
            replacement = (
                text_record(header, vals, allocated)
                if kind == "T"
                else numeric_record(header, vals, allocated)
            )
            changes.append((i, stop, replacement))
            new_prop = prop.copy()
            struct.pack_into("<I", new_prop, 11, len(vals))
            changes.append((p, finish, rle(new_prop) + rle(label_bytes(title, comments), 0)))
    # Build once in source order; avoid repeatedly moving the already-written
    # large numeric blocks on ragged or million-point acquisitions.
    new_size = len(carrier) + sum(len(replacement) - (end - i) for i, end, replacement in changes)
    require(0 < new_size <= MAX_FILE_SIZE, "output size budget")
    output = bytearray(new_size)
    src_at = dst_at = 0
    for i, end, replacement in sorted(changes):
        require(src_at <= i < end <= len(carrier), "overlapping carrier edits")
        length = i - src_at
        output[dst_at : dst_at + length] = carrier[src_at:i]
        dst_at += length
        output[dst_at : dst_at + len(replacement)] = replacement
        dst_at += len(replacement)
        src_at = end
    output[dst_at:] = carrier[src_at:]
    require(len(output) == new_size, "output assembly extent")
    struct.pack_into("<I", output, SIZE_OFFSET, len(output))
    data = bytes(output)
    verify_output(data, manifest, workbook)
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--carrier", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--prepare-from", type=Path)
    command.add_argument("--target-transfer", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = args.carrier.read_bytes()
    if args.prepare_from:
        require(args.output is None, "manifest preparation cannot write project")
        manifest = prepare_manifest(raw, read_transfer(args.prepare_from))
        with args.manifest.open("x", encoding="utf-8") as out:
            json.dump(manifest, out, indent=2, ensure_ascii=False)
        print(f"Unapproved candidate manifest: {args.manifest}")
        return
    manifest = json.loads(args.manifest.read_text("utf-8"))
    require(args.output and args.output.suffix.lower() == ".opju", "output suffix")
    data = encode(raw, manifest, read_transfer(args.target_transfer))
    with args.output.open("xb") as out:
        out.write(data)
    print(f"Generated {len(data)} bytes; SHA256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
