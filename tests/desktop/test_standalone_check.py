"""Safe executable check interface; source acceptance is not a frozen run."""

import json
import subprocess
import sys
from pathlib import Path

from voltlab.__main__ import main
from voltlab.desktop.standalone_check import check

ROOT = Path(__file__).resolve().parents[2]


def test_check_requires_explicit_empty_directory_and_no_user_projects(tmp_path):
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    user_file = occupied / "user.txt"
    user_file.write_bytes(b"existing data")
    assert check(occupied) == 2
    assert list(occupied.iterdir()) == [user_file]
    assert user_file.read_bytes() == b"existing data"
    not_created = tmp_path / "never"
    assert main(["--check-standalone-opju", str(not_created), "sample.vlt"]) == 2
    assert not not_created.exists()


def test_actual_source_smoke_uses_production_api_and_no_com(tmp_path):
    output = tmp_path / "report"
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "voltlab", "--check-standalone-opju", str(output)],
        cwd=ROOT,
        check=False,
        timeout=120,
    )
    report = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert result.returncode == 0 and report["ok"], report
    assert not report["frozen"] and report["source_forced_no_com"] and not report["from_bundle"]
    assert report["imported_com"] == []
    files = {row["name"]: row for row in report["files"]}
    assert set(files) == {"lsv-1.opju", "lsv-4.opju", "pair-tafel.opju", "pair-cap.opju", "stage-it.opju"}
    for name, row in files.items():
        assert row["verified_cells"] > 0
        assert (output / name).read_bytes().startswith(b"CPYUA ")
    assert files["pair-tafel.opju"]["worksheets"] == files["pair-cap.opju"]["worksheets"] == 16
    assert files["stage-it.opju"]["clicked_points"] == 28
    assert files["stage-it.opju"]["final_record_points"] == 1000
