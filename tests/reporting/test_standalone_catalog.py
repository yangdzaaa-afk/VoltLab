"""Pure Python coverage for actual source pipeline and pinned standalone API."""

import copy

import numpy as np
import pytest

from tools.verify.origin import multicolumn as cases
from tools.verify.origin.reopen import examples, trace
from voltlab.reporting.origin import runtime, specification
from voltlab.reporting.origin import standalone_catalog as codec
from voltlab.reporting.origin import standalone_runtime as standalone
from voltlab.workflow.pipeline import prepare


def book(items, options):
    options = copy.deepcopy(options)
    spec, _ = specification.build(prepare(items, options), items, options, single_multicolumn=True)
    return runtime._workbook(spec)[0]


@pytest.fixture()
def four():
    items = []
    for i, n in enumerate((21, 35, 119, 237)):
        x = np.linspace(-0.42, 0.57, n)
        y = (np.sin(x * (2 + i)) + i / 4 - 0.012) * 1e-3
        item = trace("LSV", "E", x, y, name=["电催化 A µA", "样品 B Ω", "control C", "参比 D — β"][i])
        if i == 2:
            item[0].gap_indices = np.array([55], dtype=np.intp)
        items.append(item)
    return book(
        items,
        dict(
            mode="raw",
            basis="original",
            paper=dict(legend="on", legendPos="upper right", lineWidth=1.2, unit="mA"),
        ),
    )


def known_manifest(wb, kind):
    for entry in standalone.APPROVED[kind]:
        raw, manifest = standalone._entry(entry)
        if manifest["schema"] == codec.schema_of(wb):
            return raw, manifest
    pytest.skip("Test requires one exact carrier; no dynamic shortcut")


def test_real_four_lsv_pipeline_roundtrip_and_gap(four):
    assert np.count_nonzero(four["Plot"][4][3] == codec.MISSING) == 1
    assert np.count_nonzero(four["Plot"][5][3] == codec.MISSING) == 1
    assert not any(np.any(c[3] == codec.MISSING) for c in four["Raw"])
    raw, manifest = known_manifest(four, "single")
    standalone.validate(four, "single")
    actual = standalone.encode(four, "single")
    assert actual == codec.encode(raw, manifest, four)
    assert codec.verify_output(actual, manifest, four) == sum(
        len(c[3]) for cols in four.values() for c in cols
    )
    assert b"LSV placeholder" not in actual


@pytest.mark.parametrize("method", ["CP", "CV", "i-t", "EIS", "Tafel", "Cdl"])
def test_common_methods_source_pipeline(method):
    item = next(c for c in examples() if c[0] == method)
    wb = book(item[1], item[2])
    standalone.validate(wb, "single")
    a = standalone.encode(wb, "single")
    b = standalone.encode(wb, "single")
    assert a == b
    assert a.startswith(b"CPYUA ")


def test_independent_decoder_catches_corruption(four):
    _, man = known_manifest(four, "single")
    actual = standalone.encode(four, "single")
    changed = bytearray(actual)
    changed[codec.SIZE_OFFSET] ^= 1
    with pytest.raises(ValueError, match="framing"):
        codec.verify_output(bytes(changed), man, four)
    changed = bytearray(actual)
    changed[66] = 1
    with pytest.raises(ValueError, match="preview"):
        codec.verify_output(bytes(changed), man, four)


def test_invalid_and_oversized_input_rejected(four, monkeypatch):
    original = copy.deepcopy(four)
    four["Raw"][0][3][0] = np.nan
    with pytest.raises(ValueError):
        standalone.validate(four, "single")
    monkeypatch.setattr(codec, "MAX_CELLS", 100)
    with pytest.raises(ValueError, match="cell budget"):
        standalone.encode(original, "single")


def test_literal_numeric_decoder_bit_precision(four):
    _, man = known_manifest(four, "single")
    special = np.array(
        [
            -0.0,
            0.0,
            np.nextafter(0.0, 1.0),
            -np.nextafter(0.0, 1.0),
            np.finfo(float).max,
            -np.finfo(float).max,
            codec.MISSING,
            -1.23456789e-234,
            1.5,
        ],
        dtype="<f8",
    )
    four["Plot"][0] = (*four["Plot"][0][:3], special)
    four["Plot"][1] = (*four["Plot"][1][:3], np.arange(len(special), dtype="<f8"))
    data = standalone.encode(four, "single")
    assert codec.verify_output(data, man, four) > 0


def test_missing_or_tampered_assets_fail_closed(four, monkeypatch, tmp_path):
    monkeypatch.setattr(standalone, "ASSET_DIR", tmp_path)
    assert standalone.unavailable("single")
    with pytest.raises(ValueError):
        standalone.validate(four, "single")


@pytest.mark.parametrize("count", [8, 9, 15, 21])
def test_multicolumn_dynamic_schema(count):
    items, options = cases.fixture_inputs(count, "upper left" if count != 9 else None)
    wb = book(items, options)
    standalone.validate(wb, "multicolumn")
    data = standalone.encode(wb, "multicolumn")
    assert codec.verify_output(
        data, {"schema": codec.schema_of(wb), "container_build": codec.container(data)}, wb
    ) == sum(len(c[3]) for cols in wb.values() for c in cols)


def test_single_dynamic_two_lsv():
    _, items, options = next(c for c in examples() if c[0] == "LSV")
    wb = book(items, options)
    standalone.validate(wb, "single")
    data = standalone.encode(wb, "single")
    assert codec.verify_output(
        data, {"schema": codec.schema_of(wb), "container_build": codec.container(data)}, wb
    )


@pytest.mark.parametrize(
    "mutate", ["missing_raw_column", "invalid_view_count", "wrong_partial", "wrong_role"]
)
def test_invalid_dynamic_schema_refused(four, mutate):
    if mutate == "missing_raw_column":
        four["Raw"].pop()
    elif mutate == "invalid_view_count":
        four["View"][0][3][2] = 3
    elif mutate == "wrong_partial":
        group, field, value = [c[3] for c in four["Record"]]
        idx = next(i for i, k in enumerate(zip(group, field)) if k == ("VoltLab", "partial"))
        value[idx] = "true"
    else:
        old = four["Raw"][0]
        four["Raw"][0] = (old[0], old[1], "N", old[3])
    with pytest.raises(ValueError):
        standalone.validate(four, "single")
    with pytest.raises(ValueError):
        standalone.encode(four, "single")


@pytest.mark.parametrize("method", ["Tafel", "Cdl"])
def test_pair_variant_uses_two_distinct_schemas(method):
    from voltlab.reporting.origin import pair

    _, items, options = next(c for c in examples() if c[0] == method)
    specs, _ = pair.prepare_views(items, options)
    wb = pair.workbook(*specs)
    assert tuple(wb) == pair.SHEETS
    standalone.validate(wb, "pair")
    data = standalone.encode(wb, "pair")
    assert codec.verify_output(
        data, {"schema": codec.schema_of(wb), "container_build": codec.container(data)}, wb
    )
    with pytest.raises(ValueError):
        standalone.validate(wb, "single")


def test_dynamic_partial_stage_not_ordinary_single():
    _, items, options = next(c for c in examples() if c[0] == "i-t")
    spec, _ = specification.build(
        prepare(items, options), items, options, partial=True, single_multicolumn=True
    )
    wb = runtime._workbook(spec)[0]
    standalone.validate(wb, "stage")
    data = standalone.encode(wb, "stage")
    assert codec.verify_output(
        data, {"schema": codec.schema_of(wb), "container_build": codec.container(data)}, wb
    )
    with pytest.raises(ValueError):
        standalone.validate(wb, "single")


def test_manifest_and_row_header_hygiene(four):
    import struct

    raw, manifest = known_manifest(four, "single")
    assert set(manifest) == {"format", "sha256", "file_bytes", "container_build", "schema"}
    assert "placeholder" not in str(manifest)
    data = standalone.encode(four, "single")
    _, matches = codec.layout(data, manifest["schema"])
    i, end, header = codec.sheet_blocks(data, manifest["schema"], matches)["Plot"]
    header = header.copy()
    struct.pack_into("<I", header, 0x52, codec.uint(header, 0x52) + 1)
    candidate = bytearray(data[:i] + codec.rle(header) + data[end:])
    struct.pack_into("<I", candidate, codec.SIZE_OFFSET, len(candidate))
    with pytest.raises(ValueError, match="worksheet row count"):
        codec.verify_output(bytes(candidate), manifest, four)
    candidate = bytearray(data)
    name, _, stop, _, _, body = next(codec.scan_records(data))
    assert name == "Book1_A"
    candidate[body + 6] ^= 2
    struct.pack_into("<II", candidate, body - 9, *codec.fletcher(bytes(candidate[body:stop])))
    with pytest.raises(ValueError, match="auxiliary workbook"):
        codec.verify_output(bytes(candidate), manifest, four)
    modified = bytearray(raw)
    modified[-1] ^= 1
    with pytest.raises(ValueError, match="SHA"):
        codec.encode(bytes(modified), manifest, four)


def test_single_legend_creation_is_pinned_in_every_native_event():
    import hashlib

    from tools.verify.origin import pair as pair_event
    from tools.verify.origin import template
    from voltlab.reporting.origin import multicolumn_runtime, pair_runtime, transfer

    source = template.SCRIPT.read_text(encoding="ascii")
    assert hashlib.sha256(source.encode("ascii")).hexdigest() == transfer.EVENT_SHA256
    assert (
        hashlib.sha256(cases.event_source().encode("ascii")).hexdigest()
        == multicolumn_runtime.EVENT_SHA256
    )
    assert (
        hashlib.sha256(pair_event.event_source().encode("ascii")).hexdigest() == pair_runtime.EVENT_SHA256
    )

    first = b"if (vlCount == 1) legend;"
    second = b"if (v2Count == 1) legend;"
    # Origin's single plot does not necessarily create a Legend object. The
    # guard must appear in the source and in every shipped event carrier,
    # including the two independent slots and all typed dynamic donors.
    assert source.count(first.decode("ascii")) == 1
    assert pair_event.event_source().count(second.decode("ascii")) == 1
    for path, other_count in (
        (transfer.TEMPLATE, 0),
        (multicolumn_runtime.TEMPLATE, 0),
        (pair_runtime.TEMPLATE, 1),
    ):
        raw = path.read_bytes()
        assert raw.count(first) == 1 and raw.count(second) == other_count
    for kind, entries in standalone.APPROVED.items():
        for entry in entries:
            raw, _manifest = standalone._entry(entry)
            assert raw.count(first) == 1 and raw.count(second) == int(kind == "pair")
