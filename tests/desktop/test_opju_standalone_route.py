"""Actual desktop route with an injected writer, not native format evidence.

The separate encoder/catalog must prove readback and real Origin reopening.
These tests enforce routing, exact-schema preflight, capture and publication.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from tools.verify.origin import reopen
from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api, lock
from voltlab.desktop.controllers import origin_export
from voltlab.reporting.origin import pair_runtime, runtime, standalone_route
from voltlab.workflow import sessions


def setup(count=4):
    api = Api()
    arrays = []
    for i in range(count):
        x = np.linspace(0.1, 0.6, 12 + i)
        arrays.append(x)
        name = TraceName(f"样品{i} µA Ω")
        name.technique = "LSV"
        api._add([(name, ("E", x, x * 1e-3 * (i + 1), None))])
    payload = {
        "ids": list(range(count)),
        "o": {"mode": "raw", "basis": "original", "paper": {"legend": "on"}},
    }
    return api, arrays, payload


def ordinary(kind):
    return "" if kind in standalone_route.ORDINARY_KINDS else "variant not approved"


def forbid(*_args, **_kwargs):
    pytest.fail("Unexpected writer, renderer or picker")


@pytest.fixture
def no_com(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    monkeypatch.setattr(runtime, "unavailable", lambda: "no Orglab")
    monkeypatch.setattr(runtime, "_encode_workbook", forbid)
    monkeypatch.setattr(runtime.subprocess, "run", forbid)


def install(monkeypatch, backend):
    monkeypatch.setattr(standalone_route, "_backend", lambda: backend)
    return backend


def ok_profile(api):
    result = api.call("readExportPreferences", {})
    assert result["ok"], result
    return result["value"]


def test_standalone_exact_frozen_workbook_and_no_backend_switch(no_com, monkeypatch, tmp_path):
    api, sources, payload = setup()
    old = [x.copy() for x in sources]
    path = tmp_path / "four.opju"
    fake = b"CPYUA " + b"route-only native simulation" * 80
    plan = []
    events = []

    def validate(book, kind):
        assert not lock.locked()
        assert kind == "single"
        assert tuple(book) == ("Plot", "Raw", "Results", "Record", "View", "Style", "Text", "Fit")
        assert len(book["Plot"]) == len(book["Raw"]) == 8
        for col, expected in zip(book["Raw"][::2], old, strict=True):
            np.testing.assert_array_equal(col[3], expected)
        events.append("validate")
        plan.append(book)

    def encode(book, kind):
        assert not lock.locked() and kind == "single"
        assert book is plan[0]
        for col, expected in zip(book["Raw"][::2], old, strict=True):
            np.testing.assert_array_equal(col[3], expected)
        events.append("encode")
        return fake

    def picker(name):
        assert not lock.locked() and name == "VoltLab.opju"
        events.append("pick")
        # Simulate mutation and 1040 registration after the preflight.
        sources[0][0] = 99
        payload["o"]["paper"]["legend"] = "off"
        monkeypatch.setattr(runtime, "unavailable", lambda: "")
        return path

    install(monkeypatch, SimpleNamespace(unavailable=ordinary, validate=validate, encode=encode))
    profile = ok_profile(api)
    assert profile["available"][0] == "opju"
    assert profile["opjuBackend"] == "standalone"
    assert not profile["stageOpju"]["available"]
    assert not profile["relatedOpju"]["available"]
    monkeypatch.setattr(dialogs, "select_destination", picker)
    monkeypatch.setattr(runtime, "encode", forbid)
    reply = api.call("opju", payload)
    assert reply["ok"], reply
    assert events == ["validate", "pick", "encode"]
    assert path.read_bytes() == fake
    assert not list(tmp_path.glob(".voltlab-opju-*"))


@pytest.mark.parametrize("reason", ["exact schema has no carrier", "manifest checksum mismatch"])
def test_standalone_rejection_never_requests_destination(no_com, monkeypatch, reason):
    api, _, payload = setup()

    def validate(_book, _kind):
        raise ValueError(reason)

    install(monkeypatch, SimpleNamespace(unavailable=ordinary, validate=validate, encode=forbid))
    monkeypatch.setattr(dialogs, "select_destination", forbid)
    reply = api.call("opju", payload)
    assert not reply["ok"] and reply["error"].startswith(origin_export.PREFLIGHT)
    assert reason in reply["error"]


def test_standalone_variants_are_separate(no_com, monkeypatch):
    api, _, payload = setup()
    # A multicolumn-only catalog means some ordinary OPJU is available, but
    # it can never authorize the unsupported single graph or related graph.
    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind == "multicolumn" else "single template unavailable",
            validate=forbid,
            encode=forbid,
        ),
    )
    assert ok_profile(api)["available"][0] == "opju"
    monkeypatch.setattr(dialogs, "select_destination", forbid)
    reply = api.call("opju", payload)
    assert not reply["ok"] and "single template unavailable" in reply["error"]
    other = Api()
    _, items, options = next(case for case in reopen.examples() if case[0] == "Tafel")
    other._add(items)
    reply = other.call("exportRelatedOpju", {"ids": [0], "o": options})
    assert not reply["ok"] and reply["error"].startswith(origin_export.PREFLIGHT)
    assert "no Orglab" in reply["error"]


def test_multicolumn_standalone_uses_its_own_carrier(no_com, monkeypatch, tmp_path):
    api, _, payload = setup(8)
    expected = tmp_path / "eight.opju"
    checked = []
    fake = b"CPYUA " + b"route-only multicolumn result" * 80

    def validate(book, kind):
        assert kind == "multicolumn"
        assert len(book["Plot"]) == 16
        checked.append(book)

    def encode(book, kind):
        assert kind == "multicolumn" and book is checked[0]
        return fake

    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind == "multicolumn" else "single unavailable",
            validate=validate,
            encode=encode,
        ),
    )
    # A standalone carrier is independently pinned: the COM multicolumn
    # template gate must neither authorize nor erroneously block that route.
    monkeypatch.setattr(runtime.multicolumn_runtime, "template_bytes", forbid)
    monkeypatch.setattr(dialogs, "select_destination", lambda _: expected)
    reply = api.call("opju", payload)
    assert reply["ok"], reply
    assert expected.read_bytes() == fake


@pytest.mark.parametrize("case", ["cancel", "bad bytes", "worker fails", "late collision"])
def test_standalone_publication_is_exclusive_and_failure_safe(no_com, monkeypatch, tmp_path, case):
    api, _, payload = setup()
    target = tmp_path / "chosen.opju"

    def encode(_book, _kind):
        if case == "cancel":
            pytest.fail("writer used after cancel")
        if case == "worker fails":
            raise ValueError("standalone readback failed")
        if case == "bad bytes":
            return b"not an opju"
        target.write_bytes(b"other writer")
        return b"CPYUA " + b"native route simulation" * 80

    install(monkeypatch, SimpleNamespace(unavailable=ordinary, validate=lambda *_: None, encode=encode))
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None if case == "cancel" else target)
    result = api.call("opju", payload)
    if case == "cancel":
        assert result["ok"]
    else:
        assert not result["ok"]
    if case == "late collision":
        assert target.read_bytes() == b"other writer"
    else:
        assert not target.exists()
    assert not list(tmp_path.glob(".voltlab-opju-*"))


def test_verified_com_path_stays_preferred_and_no_fallback_on_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    install(monkeypatch, SimpleNamespace(unavailable=forbid, validate=forbid, encode=forbid))
    api, _, payload = setup()
    target = tmp_path / "failed.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    monkeypatch.setattr(
        runtime,
        "_encode_workbook",
        lambda *_args: (_ for _ in ()).throw(ValueError("Orglab readback failed")),
    )
    result = api.call("opju", payload)
    assert not result["ok"] and "Orglab readback failed" in result["error"]
    assert not target.exists()


@pytest.mark.parametrize("mode", ["Tafel", "Cdl"])
def test_pair_standalone_requires_own_variant_and_exact_frozen_workbook(
    no_com, monkeypatch, tmp_path, mode
):
    _, items, options = next(case for case in reopen.examples() if case[0] == mode)
    api = Api()
    api._add(items)
    original = items[0][1][1].copy()
    payload = {"ids": list(range(len(items))), "o": options}
    target = tmp_path / "related.opju"
    frozen = []
    fake = b"CPYUA " + b"route-only pair simulation" * 80

    def validate(book, kind):
        assert not lock.locked() and kind == "pair"
        assert tuple(book) == pair_runtime.SCHEMA
        np.testing.assert_array_equal(book["Raw"][0][3], original)
        np.testing.assert_array_equal(book["Raw2"][0][3], original)
        frozen.append(book)

    def encode(book, kind):
        assert not lock.locked() and kind == "pair" and book is frozen[-1]
        np.testing.assert_array_equal(book["Raw"][0][3], original)
        np.testing.assert_array_equal(book["Raw2"][0][3], original)
        return fake

    def picker(name):
        assert name == "VoltLab-related.opju" and not lock.locked()
        items[0][1][1][0] = 999
        payload["o"]["paper"] = {"xmin": 100}
        return target

    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind == "pair" else "variant not approved",
            validate=validate,
            encode=encode,
        ),
    )
    profile = ok_profile(api)
    assert "opju" not in profile["available"]
    assert not profile["stageOpju"]["available"]
    assert profile["relatedOpju"]["available"] and profile["relatedOpju"]["backend"] == "standalone"
    monkeypatch.setattr(dialogs, "select_destination", picker)
    monkeypatch.setattr(pair_runtime, "encode", forbid)
    reply = api.call("exportRelatedOpju", payload)
    assert reply["ok"], reply
    assert target.read_bytes() == fake
    assert len(frozen) == 1


def test_pair_catalog_availability_does_not_promise_an_actual_shape(no_com, monkeypatch):
    _, items, options = next(case for case in reopen.examples() if case[0] == "Tafel")
    api = Api()
    api._add(items)
    payload = {"ids": list(range(len(items))), "o": options}

    def reject(book, kind):
        assert kind == "pair" and tuple(book) == pair_runtime.SCHEMA
        raise ValueError("pair schema has no native acceptance")

    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind == "pair" else "variant not approved",
            validate=reject,
            encode=forbid,
        ),
    )
    assert ok_profile(api)["relatedOpju"]["available"]
    monkeypatch.setattr(dialogs, "select_destination", forbid)
    result = api.call("exportRelatedOpju", payload)
    assert not result["ok"] and result["error"].startswith(origin_export.PREFLIGHT)
    assert "pair schema has no native acceptance" in result["error"]
    preview = api.call("previewOriginPair", payload)
    assert preview["ok"] and not preview["value"]["nativeAvailable"]
    assert "pair schema has no native acceptance" in preview["value"]["reason"]


def test_saved_csv_prefix_has_stage_provenance_not_complete(no_com, monkeypatch, tmp_path):
    from voltlab.formats import portable_csv

    api, sources, payload = setup(1)
    original = sources[0].copy()
    incoming = tmp_path / "prefix.csv"
    incoming.write_bytes(portable_csv.encode(api._items[0], partial=True))
    reopened = Api()
    reopened._add(portable_csv.read(incoming))
    assert reopened._items[0][0].metadata["数据范围"] == "导出片段"
    target = tmp_path / "prefix.opju"
    fake = b"CPYUA " + b"stage route simulation" * 80

    def validate(book, kind):
        assert kind == "stage"
        np.testing.assert_array_equal(book["Raw"][0][3], original)
        rows = list(zip(*(c[3] for c in book["Record"]), strict=True))
        assert ("VoltLab", "partial", "true") in rows
        assert ("Raw 1", "数据范围", "导出片段") in rows

    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind == "stage" else "variant not approved",
            validate=validate,
            encode=lambda *_: fake,
        ),
    )
    # A stage-only catalog may service a saved prefix, but does not imply
    # ordinary complete-record support in the global format preferences.
    assert "opju" not in ok_profile(reopened)["available"]
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    result = reopened.call("opju", payload)
    assert result["ok"], result
    assert target.read_bytes() == fake
    monkeypatch.setattr(dialogs, "select_destination", forbid)
    result = api.call("opju", payload)
    assert not result["ok"] and result["error"].startswith(origin_export.PREFLIGHT)


def test_partial_multicolumn_remains_unapproved_before_picker(no_com, monkeypatch):
    api, _, payload = setup(8)
    api._items[0][0].metadata = {"数据范围": "导出片段"}
    install(
        monkeypatch,
        SimpleNamespace(
            unavailable=lambda kind: "" if kind in ("stage", "multicolumn") else "variant not approved",
            validate=forbid,
            encode=forbid,
        ),
    )
    monkeypatch.setattr(dialogs, "select_destination", forbid)
    result = api.call("opju", payload)
    assert not result["ok"] and result["error"].startswith(origin_export.PREFLIGHT)
    assert "多栏图例" in result["error"]
