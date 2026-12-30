"""Formal single-graph routing/data contract; simulated workers are not native evidence."""

import hashlib
import re
import sys
from copy import deepcopy

import numpy as np
import pytest

from tools.verify.origin import multicolumn as candidate
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.origin import (
    multicolumn,
    multicolumn_runtime,
    multicolumn_worker,
    runtime,
    sheets,
    specification,
    transfer,
    worker,
)
from voltlab.workflow.pipeline import prepare


def spec(count, *, partial=False):
    items, options = candidate.fixture_inputs(count, "upper left")
    return specification.build(
        prepare(items, deepcopy(options)), items, options, partial=partial, single_multicolumn=True
    )[0]


@pytest.mark.parametrize(
    "count, expected",
    [
        (8, [1, 5, 2, 6, 3, 7, 4, 8]),
        (9, [1, 6, 2, 7, 3, 8, 4, 9, 5]),
        (10, [1, 6, 2, 7, 3, 8, 4, 9, 5, 10]),
        (15, [1, 6, 11, 2, 7, 12, 3, 8, 13, 4, 9, 14, 5, 10, 15]),
    ],
)
def test_formal_capture_uses_actual_columns_and_preserves_nonlegend_data(count, expected):
    captured = spec(count)
    legend = captured["native"]["legend"]
    assert legend["columns"] == (2 if count <= 14 else 3)
    reference = sheets.sheets(captured)
    mapped = multicolumn.workbook(captured)
    for name in reference:
        for i, (old, new) in enumerate(zip(reference[name], mapped[name], strict=True)):
            assert old[:3] == new[:3]
            if (name, i) == ("Text", 0):
                assert old[3][:4] == new[3][:4]
                assert list(map(int, re.findall(r"\\l\((\d+)\)", new[3][4]))) == expected
                assert list(map(int, re.findall(r"%\((\d+),@L\)", new[3][4]))) == expected
            else:
                np.testing.assert_array_equal(old[3], new[3])


def test_unsupported_or_unverified_complex_structure_cannot_bypass_gate():
    captured = spec(9)
    for modify in (
        lambda s: s["native"]["legend"].update(columns=4),
        lambda s: s["native"]["x"].update(logarithmic=True),
        lambda s: s["metadata"].update(partial=True),
        lambda s: s["native"]["lines"][0].update(label="_hidden"),
    ):
        altered = deepcopy(captured)
        modify(altered)
        with pytest.raises(ValueError, match="多栏图例"):
            multicolumn.workbook(altered)
    # Pair and stage routes still call default capture, even if a single-view
    # multi-column template is later pinned.
    items, options = candidate.fixture_inputs(9, None)
    with pytest.raises(ValueError, match="多栏图例"):
        specification.build(prepare(items, options), items, options)


def _fake_pin(monkeypatch, tmp_path):
    data = b"CPYUA " + b"simulated template, not native evidence" * 30
    path = tmp_path / "fake-template.opju"
    path.write_bytes(data)
    monkeypatch.setattr(multicolumn_runtime, "TEMPLATE", path)
    monkeypatch.setattr(multicolumn_runtime, "TEMPLATE_SHA256", hashlib.sha256(data).hexdigest())
    return path, data


def test_formal_desktop_gate_and_worker_selection_are_independent_of_default_template(
    monkeypatch, tmp_path
):
    items, options = candidate.fixture_inputs(9, None)
    api = Api()
    api._add(items)
    payload = {"ids": list(range(len(items))), "o": options}
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(multicolumn_runtime, "TEMPLATE_SHA256", None)
    monkeypatch.setattr(dialogs, "select_destination", lambda *_: pytest.fail("unverified native picker"))
    reply = api.call("opju", payload)
    assert not reply["ok"] and "多栏图例" in reply["error"]

    template, _ = _fake_pin(monkeypatch, tmp_path)
    target = tmp_path / "new.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda *_: target)
    seen = []

    def encode(book, module):
        seen.append(module)
        if module.endswith("multicolumn_worker"):
            multicolumn.validate_book(book)
        return b"mock output; native validation not performed"

    monkeypatch.setattr(runtime, "_encode_workbook", encode)
    reply = api.call("opju", payload)
    assert reply["ok"], reply
    assert target.exists()
    assert seen == ["voltlab.reporting.origin.multicolumn_worker"]
    # A single-column/hidden legend keeps the verified original worker and is
    # not blocked when its separate multicolumn binary is unavailable.
    template.unlink()
    options["paper"]["legend"] = "off"
    target = tmp_path / "single.opju"
    reply = api.call("opju", payload)
    assert reply["ok"], reply
    assert seen[-1] == "voltlab.reporting.origin.worker"


def test_worker_independently_validates_digest_and_link_order(monkeypatch, tmp_path):
    template, original = _fake_pin(monkeypatch, tmp_path)
    book = multicolumn.workbook(spec(9))
    folder = tmp_path / "transfer"
    folder.mkdir()
    transfer.write(folder, book)
    monkeypatch.setattr(sys, "argv", ["worker", str(folder)])
    called = []

    def produce(path, target, workbook):
        called.append(target)
        assert path.read_bytes() == original
        multicolumn.validate_book(workbook)

    monkeypatch.setattr(worker, "produce", produce)
    multicolumn_worker.main()
    assert called == [folder / "figure.opju"]
    (folder / "empty.opju").unlink()
    template.write_bytes(original + b"x")
    with pytest.raises(ValueError, match="校验失败"):
        multicolumn_worker.main()
    assert len(called) == 1 and not (folder / "empty.opju").exists()
    template.write_bytes(original)
    book["Text"][0][3][4] = "incorrect link"
    bad = tmp_path / "bad"
    bad.mkdir()
    transfer.write(bad, book)
    monkeypatch.setattr(sys, "argv", ["worker", str(bad)])
    with pytest.raises(ValueError, match="链接"):
        multicolumn_worker.main()
    assert len(called) == 1 and not (bad / "empty.opju").exists()


def test_distributed_multicolumn_template_is_exact_native_verified_asset():
    assert multicolumn_runtime.TEMPLATE_SHA256 == (
        "16491cd63dd2fc71fc88f0155811b4a5a69abf1e081a5b452512fc2bbb5a5356"
    )
    assert (
        hashlib.sha256(multicolumn_runtime.template_bytes()).hexdigest()
        == multicolumn_runtime.TEMPLATE_SHA256
    )
