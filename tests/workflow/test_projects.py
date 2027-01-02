import json
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from tests.fixtures.projects import plan, sample, state
from voltlab.experiments.methods import METHODS
from voltlab.workflow import projects
from voltlab.workflow.storage import project
from voltlab.workflow.storage.channels import describe_items


def test_raw_columns_in_mixed_project(tmp_path):
    src = sample(65537)
    path = tmp_path / "同名混合通道 #1%.vlproj"
    s = state(2)
    s["selection"] = [1]
    s["limit"] = 57
    s["filter"] = "样品"
    s["styles"]["wave"]["chartTitle"] = "波形 A"
    s["styles"]["curve"] = {"xstep": "0.2", "color": "black"}
    s["manual"] = [["signal:0", dict(segment="2", entries=[{"trace": 0, "order": 1}])]]
    s["annotations"] = [[json.dumps([[1], {"mode": "raw"}]), dict(items=[{"text": "高频弧"}])]]
    s["recipes"] = [["0", dict(steps=[dict(op="reverse")], undo=[[]], redo=[], original=True)]]
    s["linked"] = plan("eis")
    s["models"]["circuit"] = {"name": "待复核", "values": [1.25, 2.5]}
    projects.save(path, src, s)
    items, state2, summary = projects.load(path)
    assert state2 == s and not summary
    assert describe_items(items) == describe_items(src)
    assert len(items) == 2
    for (name, d), (name2, d2) in zip(src, items, strict=True):
        assert d[0] == d2[0]
        arrays = [*d[1:], *(name.source or {}).values()]
        restored = [*d2[1:], *name2.source.values()]
        for before, after in zip(arrays, restored, strict=True):
            if before is None:
                assert after is None
            else:
                assert before.tobytes() == after.tobytes() or np.array_equal(before, after)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("select count(*) from chunks").fetchone()[0] == 6


def test_old_sample_drafts_keep_implicit_defaults_and_reject_missing_inputs(tmp_path):
    s = state()
    s["draft"] = plan("lsv")
    del s["draft"]["fields"]["openCircuit"]
    for code, field in (
        ("lsv", "openCircuit"),
        ("ssf", "aux"),
        ("be", "sens"),
        ("eis", "lineHz"),
        ("ipad", "scales"),
        ("cp", "controlRange"),
        ("istep", "controlRange"),
        ("psa", "psaGuard"),
    ):
        draft = plan(code)
        del draft["fields"][field]
        s["drafts"].append([code, draft])
    path = tmp_path / "old-fields.vlproj"
    projects.save(path, [], s)
    assert projects.load(path)[1] == s
    del s["draft"]["fields"]["ei"]
    with pytest.raises(ValueError, match="实验草稿"):
        projects.save(path, [], s)


def test_only_plan_and_incomplete_edit(tmp_path):
    s = state()
    s["queue"] = [plan(k) for k in METHODS]
    s["drafts"] = [[k, plan(k)] for k in METHODS]
    s["edit"] = list(METHODS).index("cv")
    s["draft"]["fields"]["v"] = "3.5e-"
    s["draft"]["name"] = " "
    s["draft"]["ref"]["ph"] = ""
    path = tmp_path / "只有方案.vlproj"
    projects.save(path, [], s)
    items, actual, summary = projects.load(path)
    assert not items and actual == s and len(summary) == len(METHODS)
    assert summary[0]["duration"] is not None


@pytest.mark.parametrize(
    "key,invalid",
    [
        ("view", "running"),
        ("fileCount", 3),
        ("edit", 0),
        ("edit", False),
        ("limit", 0),
        ("selection", [False]),
        ("selection", [-1]),
        ("selection", [1, 1]),
        ("selection", [0, 1]),
        ("selection", [3]),
        ("styles", {}),
        ("options", {"mode": "raw"}),
        ("drafts", [["eis", plan()]]),
        ("draft", {"tech": "unknown"}),
        ("queue", [{}]),
        ("recipes", [["2", {}]]),
        ("manual", [["signal:7", {}]]),
        ("annotations", [["broken", {}]]),
        ("models", dict(circuit="oops", quant=None, cvmodel=None)),
    ],
)
def test_invalid_workspace_not_published(tmp_path, key, invalid):
    s = state(2)
    s[key] = invalid
    with pytest.raises(ValueError):
        projects.save(tmp_path / "bad.vlproj", sample(), s)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "sql",
    [
        "pragma application_id=0",
        "pragma user_version=99",
        "update project set manifest=replace(manifest,'CV 01','CV 02')",
        "update project set checksum='x'",
        "update chunks set raw=zeroblob(length(raw)) where series=1",
        "delete from chunks where series=0",
        "update chunks set crc=-1",
        "insert into chunks select 29,pos,raw,crc from chunks where series=0",
        "insert into project select * from project",
        "drop table project",
    ],
)
def test_corrupt_project_stays_read_only(tmp_path, sql):
    path = tmp_path / "damage.vlproj"
    projects.save(path, sample(), state(2))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql)
    damaged = path.read_bytes()
    with pytest.raises(ValueError):
        projects.load(path)
    assert path.read_bytes() == damaged


def test_truncation(tmp_path):
    p = tmp_path / "短.vlproj"
    projects.save(p, sample(), state(2))
    p.write_bytes(p.read_bytes()[:1200])
    with pytest.raises(ValueError):
        projects.load(p)


def test_cancel_failed_write_and_existing_destination(tmp_path, monkeypatch):
    path = tmp_path / "磁盘.vlproj"
    rows = sample()
    rows[0][1][1][-1] = np.nan
    with pytest.raises(ValueError):
        projects.save(path, rows, state(2))
    assert not list(tmp_path.iterdir())

    def fail(*args):
        raise OSError("write interrupted")

    monkeypatch.setattr(project, "_publish", fail)
    with pytest.raises(OSError):
        projects.save(path, sample(), state(2))
    assert not list(tmp_path.iterdir())
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        projects.save(path, sample(), state(2))
    assert path.read_bytes() == b"original"


def test_no_overwrite_on_competing_writer(tmp_path, monkeypatch):
    path = tmp_path / "碰名.vlproj"
    publish = project._publish

    def compete(temp, destination):
        destination.write_bytes(b"other")
        publish(temp, destination)

    monkeypatch.setattr(project, "_publish", compete)
    with pytest.raises(FileExistsError):
        projects.save(path, sample(), state(2))
    assert path.read_bytes() == b"other"
    assert list(tmp_path.iterdir()) == [path]
