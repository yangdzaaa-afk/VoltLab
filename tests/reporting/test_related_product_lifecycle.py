"""Cloud diagnostic tests; deliberately do not instantiate any native host."""

import json
from pathlib import Path

import pytest

from tools.verify.origin import pair, related_product


@pytest.mark.parametrize(
    ("opened", "reported", "reason"),
    [(False, "expected", "Load returned false"), (True, "wrong", "unexpected project directory")],
)
def test_native_open_failure_reports_load_and_actual_path_separately(
    tmp_path, capsys, opened, reported, reason
):
    path = tmp_path / "generated.opju"
    path.write_bytes(b"CPYUA synthetic")
    actual = str(tmp_path if reported == "expected" else tmp_path.parent)

    class Host:
        def open(self, requested):
            assert requested == str(path)
            return opened

        def path(self, _):
            return actual

        def get_lt_str(self, _):
            return "ActualProject"

        def pages(self, _):
            pytest.fail("Failed native open must not continue to graph checks")

    with pytest.raises(RuntimeError, match=reason):
        pair.check(Host(), path, {})
    out = capsys.readouterr().out
    assert f"Load={opened!r}" in out
    assert f"actual path={actual!r}" in out
    assert "ActualProject" in out and "SHA256" in out and "bytes" in out


@pytest.mark.parametrize("failed_stage", [None, "edit", "reopen"])
def test_cdl_reopen_only_runs_separate_jobs_and_retains_failure_evidence(
    monkeypatch, tmp_path, failed_stage
):
    stages = []

    def fake_job(action, args, log):
        stages.append(action.__name__)
        log.write_text(action.__name__, encoding="utf-8")
        if action is related_product._export_case:
            root, name = args
            assert name == "Cdl"
            folder = root / name
            folder.mkdir()
            (folder / "仅工程.opju").write_bytes(b"CPYUA original")
        elif action is related_product._edit_case:
            original, workbook, target = args
            assert original.read_bytes() == b"CPYUA original"
            assert workbook == tmp_path / "Cdl-workbook"
            target.write_bytes(b"CPYUA edited")
            if failed_stage == "edit":
                raise RuntimeError("edit process failed after save")
        elif action is related_product._reopen_case:
            target, workbook = args
            assert target.read_bytes() == b"CPYUA edited"
            assert workbook == tmp_path / "Cdl-workbook"
            if failed_stage == "reopen":
                raise RuntimeError("reopen failed")
        else:
            pytest.fail("unexpected repeated Tafel job")

    monkeypatch.setattr(related_product, "_run_job", fake_job)
    if failed_stage:
        with pytest.raises(RuntimeError, match=failed_stage):
            related_product.run_cases(tmp_path, cdl_only=True)
    else:
        related_product.run_cases(tmp_path, cdl_only=True)
    assert stages == ["_export_case", "_edit_case"] + ([] if failed_stage == "edit" else ["_reopen_case"])
    assert (tmp_path / "Cdl-export.log").is_file()
    assert (tmp_path / "Cdl-edit.log").is_file()
    assert (tmp_path / "Cdl-reopen.log").is_file() == (failed_stage != "edit")
    manifest = json.loads((tmp_path / "projects.json").read_text())
    assert set(manifest) == {"Cdl", "Cdl-edited"}
    for key, expected in (("Cdl", b"CPYUA original"), ("Cdl-edited", b"CPYUA edited")):
        file = Path(manifest[key]["path"])
        assert file.read_bytes() == expected
        assert manifest[key]["size"] == len(expected)
        assert len(manifest[key]["sha256"]) == 64
