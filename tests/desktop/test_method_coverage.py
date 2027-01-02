"""Evidence must match the original queue and never mutate a VLT or imply device access."""

import json
import shutil

from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_sample_sequence import sample as sample
from tests.desktop.test_sample_workflow_matrix import _capture
from tools.verify.acquisition import method_coverage as coverage
from tools.verify.acquisition import method_evidence as evidence


def test_read_only_evidence_counts_once_and_detects_conflicting_end(api, sample, tmp_path):
    path, _ = _capture(api, sample, "cv")
    raw = path.read_bytes()
    backup = tmp_path / "copied"
    backup.mkdir()
    shutil.copyfile(path, backup / path.name)
    (tmp_path / "bad.vlt").write_bytes(b"not a recording")
    report = evidence.collect([tmp_path])
    assert report.rows == {"cv": {"complete": 1}} and report.ignored == report.duplicate == 1
    [index] = (tmp_path / "Sequences").glob("*.json")
    group = json.loads(index.read_text(encoding="utf-8"))
    group["steps"][0]["state"] = "recording"
    index.write_text(json.dumps(group), encoding="utf-8")
    assert evidence.inspect(path) == ("cv", "mismatch")
    index.unlink()
    assert evidence.inspect(path) == ("cv", "unpaired")
    assert raw == path.read_bytes()
    assert str(tmp_path) not in coverage.report(report)


def test_local_evidence_never_enters_generated_file(tmp_path):
    import pytest

    with pytest.raises(SystemExit):
        coverage.main(["--write", "--records", str(tmp_path)])


def test_probe_distinguishes_unsupported_options_from_compatible_combinations():
    def state(tech, field, choice):
        return next(x for k, v, _, x in coverage.switches(tech) if (k, v) == (field, choice))

    assert state("cv", "auto", "on") == "primary"
    assert state("cp", "aux", "on") == "calibration"
    assert state("cp", "aux", "current") == "calibration"
    assert state("ssf", "aux", "on") == "primary"
    assert state("ecn", "signal", "i") == "primary"
    assert state("eis", "impedance", "single") == "primary"
    assert "多频" in state("eis", "impedance", "multisine")
    assert "恒流" in state("eis", "impedance", "galv")
    assert "断开" in state("step", "electrode", "off")


def test_controls_ledger_separates_representative_plan_and_physical_evidence():
    import pytest

    with pytest.raises(SystemExit):
        coverage.main(["--bindings", "--write"])
    rows = json.loads(coverage._json(None))
    assert len(rows) == 31 and sum(len(row["controls"]) for row in rows.values()) == 379
    assert all(row["selectedRecordResults"] is None for row in rows.values())
    cv = {c["id"]: c for c in rows["CV"]["controls"]}
    assert cv[138]["native"] == ["float", 0.1, 64]
    assert cv[138]["editor"][2] == 64
    assert cv[1461]["operand"] == "endSwitch" and cv[1461]["editor"] is None
    assert cv[134]["comparison"] == "电位边界"
    assert rows["CV"]["nativeConditions"]["reverse"] == "附加条件"
    bands = [c for c in rows["IMP"]["controls"] if c["key"] in {"ppd", "avgHigh", "avgLow"}]
    assert len(bands) == 17 and all(c["native"] == c["editor"] for c in bands)
    current = [c for c in rows["ISTEP"]["controls"] if c["operand"] == "current"]
    assert len(current) == 12 and all(c["editor"] == ["float", -400, 400] for c in current)
    assert all(c["native"] == ["float", -2000, 2000] for c in current)
    assert all(c["comparison"] == "初检差异" for c in current)
