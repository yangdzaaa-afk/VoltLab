import csv

import pytest

from tests.formats.test_archive import raw_record
from voltlab.formats.snapshot import read_bin, stamp
from voltlab.formats.text_export import Options
from voltlab.workflow.conversion import Batch, Document


def sample(path):
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(raw_record())
    return path


def manifest(batch):
    with (batch.folder / "转换清单.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_batch_keeps_ambiguities_and_failures_visible(tmp_path):
    a = sample(tmp_path / "one" / "曲线.bin")
    b = sample(tmp_path / "two" / "曲线.bin")
    bad = tmp_path / "=2+3.bin"
    bad.write_bytes(b"bad")
    originals = [p.read_bytes() for p in (a, b, bad)]
    job = Batch([a, bad, b, a])
    assert len(job.sources) == 3
    opts = Options(separator="csv", digits=4, interval=3)
    preview = job.preview(0, opts)
    assert preview["rows"] == 300 and preview["output"] == 100 and "Potential/V" in preview["text"]
    job.begin(tmp_path, opts)
    existing = job.folder / "曲线.csv"
    existing.write_text("protect", encoding="utf-8")
    assert job.step()["output"] == "曲线 (2).csv"
    assert job.step()["state"] == "失败"
    assert job.step()["output"] == "曲线 (3).csv"
    assert job.finish()["ok"] == 2
    assert existing.read_text(encoding="utf-8") == "protect"
    assert [p.read_bytes() for p in (a, b, bad)] == originals
    index = manifest(job)
    assert len(index) == 3 and index[1]["源文件"] == "'=2+3.bin"
    assert index[0]["导出数据行"] == "100"
    assert len(index[0]["源文件 SHA-256"]) == 64
    assert "BIN" in index[1]["说明"]
    with pytest.raises(ValueError):
        job.step()


def test_changed_or_disappeared_file(tmp_path):
    file = sample(tmp_path / "sample.bin")
    token = stamp(file)
    job = Batch([file, tmp_path / "not_here.bin"])
    file.write_bytes(file.read_bytes() + b"changed")
    with pytest.raises(OSError, match="更新"):
        read_bin(file, token)
    job.begin(tmp_path, Options())
    assert "更新" in job.step()["comment"]
    assert job.step()["state"] == "失败"
    assert job.finish()["failed"] == 2


def test_no_partial_output_after_interruption(tmp_path, monkeypatch):
    files = [sample(tmp_path / f"{i}.bin") for i in range(3)]
    job = Batch(files)
    job.begin(tmp_path, Options())
    assert job.step()["state"] == "成功"

    def failure(self):
        yield "first line"
        raise OSError("interrupted")

    monkeypatch.setattr(Document, "text", failure)
    assert job.step()["state"] == "失败"
    assert job.finish()["skipped"] == 1
    assert [p.name for p in job.folder.glob("*.txt")] == ["0.txt"]
    assert [r["状态"] for r in manifest(job)] == ["成功", "失败", "未转换"]


def test_reanalysis_is_independent_of_text_decimation(tmp_path):
    path = sample(tmp_path / "example.bin")
    batch = Batch([path])
    opts = Options(separator="csv", results=True, memo=False, parameters=False, data=False)
    batch.begin(tmp_path, opts)
    result = batch.step()
    assert result["output"].endswith(".txt")
    body = (batch.folder / result["output"]).read_text(encoding="utf-8-sig")
    assert "重新分析" in body and "搜索宽度" in body and "Potential/V" not in body
    assert manifest(batch)[0]["导出数据行"] == "0"
    assert batch.finish()["skipped"] == 0
