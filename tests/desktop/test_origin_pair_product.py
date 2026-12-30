"""Real product bridge, gate and worksheet preparation; no claim of native host success."""

from hashlib import sha256

import numpy as np
import pytest

from tools.verify.origin import pair as verification
from tools.verify.origin import reopen
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api, lock
from voltlab.desktop.controllers import origin_export
from voltlab.reporting.origin import pair_runtime, pair_worker, runtime, transfer, worker


def new_api(mode="Tafel"):
    _, items, options = next(case for case in reopen.examples() if case[0] == mode)
    api = Api()
    api._add(items)
    return api, items, {"ids": list(range(len(items))), "o": options}


def forbidden(*_args, **_kwargs):
    pytest.fail("Called picker or worker despite preflight/cancel")


def test_pending_template_gate_even_when_single_available(monkeypatch, tmp_path):
    assert pair_runtime.EVENT_SHA256 == sha256(verification.event_source().encode("ascii")).hexdigest()
    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(pair_runtime, "TEMPLATE", tmp_path / "new.opju")
    monkeypatch.setattr(pair_runtime, "TEMPLATE_SHA256", None)
    pair_runtime.TEMPLATE.write_bytes(b"CPYUA unverified template")
    monkeypatch.setattr(dialogs, "select_destination", forbidden)
    monkeypatch.setattr(pair_runtime, "encode", forbidden)
    api, _, p = new_api()
    reply = api.call("exportRelatedOpju", p)
    assert not reply["ok"] and "模板尚未正式验收" in reply["error"]
    assert reply["error"].startswith(origin_export.PREFLIGHT)
    from voltlab.workflow import sessions

    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "sessions")
    profile = api.call("readExportPreferences", {})["value"]
    assert profile["formats"] == ["opju"]
    assert "opju" in profile["available"]
    assert not profile["relatedOpju"]["available"]


def test_pinned_gate_rejects_tamper_and_missing(monkeypatch, tmp_path):
    p = tmp_path / "pair.opju"
    data = b"CPYUA test-only template"
    monkeypatch.setattr(pair_runtime, "TEMPLATE", p)
    monkeypatch.setattr(pair_runtime, "TEMPLATE_SHA256", sha256(data).hexdigest())
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    assert "缺失" in pair_runtime.unavailable()
    p.write_bytes(data + b"tamper")
    assert "校验失败" in pair_runtime.unavailable()
    p.write_bytes(data)
    assert not pair_runtime.unavailable()
    assert pair_runtime.template_bytes() == data


@pytest.mark.parametrize("mode", ["Tafel", "Cdl"])
def test_export_pair_uses_actual_frozen_workbook_and_one_destination(monkeypatch, tmp_path, mode):
    from voltlab.reporting.origin import pair

    api, items, p = new_api(mode)
    original_x = items[0][1][1].copy()
    monkeypatch.setattr(pair_runtime, "unavailable", lambda: "")
    created = []
    expected = pair.prepare_views(items, p["o"])[0]
    expected_book = pair_runtime.validate(expected)
    original_prepare = pair.prepare_views

    def prepare(*args, **kw):
        assert lock.locked()
        created.append("render")
        return original_prepare(*args, **kw)

    def pick(filename):
        assert not lock.locked() and filename == "VoltLab-related.opju"
        assert created == ["render"]
        created.append("picker")
        items[0][1][1][0] = 999  # UI/acquisition changes after picker do not leak into either view.
        p["o"]["paper"] = dict(xmin=900)
        return tmp_path / "related.opju"

    def encode(workbook):
        assert not lock.locked()
        created.append("worker")
        assert tuple(workbook) == pair_runtime.SCHEMA
        np.testing.assert_array_equal(workbook["Raw"][0][3], original_x)
        np.testing.assert_array_equal(workbook["Raw2"][0][3], original_x)
        for name in ("Plot", "Plot2", "Results", "Results2", "Fit2", "View", "View2"):
            for actual, want in zip(workbook[name], expected_book[name], strict=True):
                assert actual[:3] == want[:3]
                np.testing.assert_array_equal(actual[3], want[3])
        return b"test-only native worker output"

    monkeypatch.setattr(pair, "prepare_views", prepare)
    monkeypatch.setattr(dialogs, "select_destination", pick)
    monkeypatch.setattr(pair_runtime, "encode", encode)
    reply = api.call("exportRelatedOpju", p)
    assert reply["ok"], reply
    assert created == ["render", "picker", "worker"]
    assert list(tmp_path.iterdir()) == [tmp_path / "related.opju"]
    assert (tmp_path / "related.opju").read_bytes() == b"test-only native worker output"


def test_pair_cancel_collision_and_unsupported_do_not_write(monkeypatch, tmp_path):
    api, _, p = new_api()
    monkeypatch.setattr(pair_runtime, "unavailable", lambda: "")
    monkeypatch.setattr(pair_runtime, "encode", forbidden)
    monkeypatch.setattr(dialogs, "select_destination", forbidden)
    invalid = api.call("exportRelatedOpju", {"ids": p["ids"], "o": dict(p["o"], mode="raw")})
    assert not invalid["ok"] and "仅支持" in invalid["error"]
    invalid = api.call("exportRelatedOpju", {"ids": p["ids"], "o": dict(p["o"], limit=50)})
    assert not invalid["ok"] and "完整记录" in invalid["error"]
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert api.call("exportRelatedOpju", p)["value"] == "已取消"
    path = tmp_path / "old.opju"
    path.write_bytes(b"old")
    monkeypatch.setattr(dialogs, "select_destination", lambda _: path)
    assert not api.call("exportRelatedOpju", p)["ok"]
    assert path.read_bytes() == b"old"


def test_pair_worker_rechecks_pinned_template_and_schema(monkeypatch, tmp_path):
    data = b"CPYUA test-only template"
    template = tmp_path / "pair.opju"
    template.write_bytes(data)
    folder = tmp_path / "worker"
    folder.mkdir()
    monkeypatch.setattr(pair_runtime, "TEMPLATE", template)
    monkeypatch.setattr(pair_runtime, "TEMPLATE_SHA256", sha256(data).hexdigest())
    monkeypatch.setattr(pair_worker.sys, "argv", ["pair_worker", str(folder)])
    book = verification.fixture()
    transfer.write(folder, book)
    seen = []

    def produce(source, target, workbook):
        assert source.read_bytes() == data
        assert target == folder / "figure.opju"
        assert tuple(workbook) == pair_runtime.SCHEMA
        seen.append(source)

    monkeypatch.setattr(worker, "produce", produce)
    pair_worker.main()
    assert seen == [folder / "empty.opju"]
    (folder / "empty.opju").unlink()
    template.write_bytes(b"CPYUA tampered")
    with pytest.raises(ValueError, match="校验失败"):
        pair_worker.main()
    assert not (folder / "empty.opju").exists()


def test_pair_worker_route_is_distinct_from_single_worker(monkeypatch):
    monkeypatch.setattr(pair_runtime, "unavailable", lambda: "")
    workbook = verification.fixture()
    called = []

    def encode(data, module):
        assert data is workbook
        assert module == "voltlab.reporting.origin.pair_worker"
        called.append(module)
        return b"test-only worker result"

    monkeypatch.setattr(runtime, "_encode_workbook", encode)
    assert pair_runtime.encode(workbook) == b"test-only worker result"
    assert len(called) == 1
    broken = dict(workbook)
    broken.pop("Fit2")
    with pytest.raises(ValueError, match="架构无效"):
        pair_runtime.encode(broken)
    assert len(called) == 1


def test_pair_preflight_checks_actual_unverified_source_before_picker(monkeypatch):
    api, items, p = new_api("Cdl")
    from tools.verify.origin.reopen import trace

    for rate in (120, 140, 160):
        api._add(
            [
                trace(
                    "CV",
                    "E",
                    [-0.1, 0.1, 0.2, 0.1, -0.1],
                    np.array([1, 1, 0, -1, -1]) * rate * 1e-6,
                    rate=rate,
                    name=f"CV {rate}",
                )
            ]
        )
    p["ids"] = list(range(len(items) + 3))
    monkeypatch.setattr(pair_runtime, "unavailable", lambda: "")
    monkeypatch.setattr(dialogs, "select_destination", forbidden)
    monkeypatch.setattr(pair_runtime, "encode", forbidden)
    reply = api.call("exportRelatedOpju", p)
    assert not reply["ok"], reply
    assert reply["error"].startswith(origin_export.PREFLIGHT)
    assert "多栏图例" in reply["error"]


def test_distributed_pair_template_is_exact_native_verified_asset():
    assert (
        pair_runtime.TEMPLATE_SHA256 == "c1996e43790b435b6fdbb95c74f82751e2ccd5a89b078b3ece6d3e35a7d7b3f6"
    )
    assert sha256(pair_runtime.template_bytes()).hexdigest() == pair_runtime.TEMPLATE_SHA256
    assert sha256(verification.event_source().encode("ascii")).hexdigest() == pair_runtime.EVENT_SHA256
    assert sha256(pair_runtime.TEMPLATE.with_name("empty.opju").read_bytes()).hexdigest() == (
        "687239f70253153c3bd971c5c992313bbb25a001b39dd6847ecc6779da885191"
    )
