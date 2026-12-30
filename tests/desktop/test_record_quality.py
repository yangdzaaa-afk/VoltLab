"""History must not infer acquired sample completeness from a finished transaction."""

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.workflow import record_quality, sessions
from voltlab.workflow.live_snapshot import STAGE
from voltlab.workflow.storage.recovery import record_reader


def make_record(
    path, actual, planned, *, source="instrument", state="complete", infos=None, context=None
):
    infos = infos or [{} for _ in actual]
    items = []
    for index, (n, plan, info) in enumerate(zip(actual, planned, infos, strict=True)):
        name = TraceName(f"样品 · 通道 {index + 1}")
        name.technique = "IMP"
        name.metadata = dict(通道=f"通道 {index + 1}", 有效点数=n, **info)
        if plan is not None:
            name.metadata["计划点数"] = plan
        points = np.arange(n, dtype=float)
        items.append((name, ("Z", points + 1, points * 0.1, np.geomspace(100, 1, n))))
    options = dict(mode="raw", basis="original", shift="", paper={})
    if context:
        options["capture"] = context
    if state == "complete":
        # Imported older records may have a completed storage transaction even
        # though their recorded experiment plan was longer than the actual data.
        sessions.Session(items, options, 1, folder=path.parent, destination=path).save_analysis(
            source=source
        )
    else:
        declared = [p or n for n, p in zip(actual, planned, strict=True)]
        meta = (
            sessions.describe_items(items, planned=declared[0])
            if len(items) == 1
            else sessions.describe_items(items)
        )
        rec = sessions.Recorder(path, meta, sessions.encode(options), source)
        try:
            rec.write(
                sessions.iter_blocks(items, [0] * len(items), actual),
                state="stopped" if state == "stopped" else None,
            )
        finally:
            rec.close()
    return path


def test_completed_eis_with_fourteen_of_twenty_one_preserves_real_data_and_exit(tmp_path, monkeypatch):
    path = make_record(
        tmp_path / "14-of-21.vlt",
        [14],
        [21],
        infos=[
            {"端口关闭": True, "退出序列": "未发送", "检查设置": {"method": "IMP", "low": 1, "high": 100}}
        ],
    )
    original = path.read_bytes()
    summary = sessions.describe(path)
    assert summary["state"] == "complete" and summary["points"] == 14 and summary["expected"] == 21
    q = summary["integrity"]
    assert q["storage"] == "contiguous" and q["metadata"] == "consistent" and q["plan"] == "short"
    assert q["device"] == {"port": "closed", "exit": "unconfirmed"}
    assert summary["closed"] is True and summary["exitSent"] is False

    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    try:
        result = api.call("recordings", None)
        assert result["ok"] and result["value"] == [summary]
        loaded = api.call("restore", path.name)
        assert loaded["ok"] and loaded["value"][2] == "complete"
        assert loaded["value"][0][0][0][2] == 14
    finally:
        api._shutdown()
    assert path.read_bytes() == original


def test_all_channels_are_checked_and_device_evidence_is_independent(tmp_path):
    path = make_record(
        tmp_path / "missing-channel.vlt",
        [21, 14],
        [21, 21],
        infos=[{"端口关闭": True, "退出序列": "已发送"}, {"端口关闭": False}],
    )
    item = sessions.describe(path)
    q = item["integrity"]
    assert item["state"] == "complete" and item["points"] is None and item["expected"] == 21
    assert q["plan"] == "short" and [c["recorded"] for c in q["channels"]] == [21, 14]
    assert q["device"] == {"port": "unconfirmed", "exit": "unknown"}
    full = make_record(
        tmp_path / "all-points.vlt",
        [21, 21],
        [21, 21],
        infos=[{"端口关闭": False, "退出序列": "已发送"}, {"端口关闭": True, "退出序列": "已发送"}],
    )
    finished = sessions.describe(full)
    assert finished["integrity"]["plan"] == "matched"
    assert finished["points"] == 21 and finished["expected"] == 21
    assert finished["integrity"]["device"] == {"port": "unconfirmed", "exit": "sent"}


def test_unknown_and_variable_plans_never_use_the_observed_count_as_target(tmp_path):
    path = make_record(tmp_path / "unknown.vlt", [14], [None])
    summary = sessions.describe(path)
    assert summary["points"] == 14 and summary["expected"] is None
    assert summary["integrity"]["plan"] == "unknown"
    assert summary["integrity"]["device"] == {"port": "unknown", "exit": "unknown"}
    variable = make_record(
        tmp_path / "variable.vlt",
        [14, 5],
        [14, 5],
        context={"origin": "we1", "method": "PSA", "channel": 0},
        infos=[{"结束方式": record_quality.VARIABLE_END}, {"结束方式": record_quality.VARIABLE_END}],
    )
    summary = sessions.describe(variable)
    assert summary["points"] == 19 and summary["expected"] is None
    assert summary["integrity"]["independent"] and summary["integrity"]["plan"] == "variable"
    assert [c["planned"] for c in summary["integrity"]["channels"]] == [None, None]


def test_actual_chunk_lengths_win_over_wrong_metadata_and_gap_is_not_counted(tmp_path):
    path = make_record(tmp_path / "wrong.vlt", [12], [21])
    with closing(sqlite3.connect(path)) as db, db:
        rows = json.loads(db.execute("select meta from run").fetchone()[0])
        rows[0][6]["有效点数"] = 14
        db.execute("update run set meta=?", (json.dumps(rows),))
    item = sessions.describe(path)
    assert item["points"] == 12 and item["expected"] == 21
    assert item["integrity"]["metadata"] == "conflict" and item["integrity"]["plan"] == "short"
    assert item["integrity"]["channels"][0]["reported"] == 14

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("update chunks set pos=1 where pos=0")
    damaged = sessions.describe(path)
    assert damaged["integrity"]["storage"] == "invalid" and damaged["points"] is None
    with pytest.raises(ValueError, match="不连续"):
        sessions.load(path)


def test_unfinished_writer_reads_only_indexed_tail_and_stage_is_not_terminal(tmp_path):
    path = make_record(tmp_path / "unfinished.vlt", [28], [1000], source="capture", state="incomplete")
    queries = []
    with record_reader(path) as db:
        db.set_trace_callback(queries.append)
        source, state, settings, rows = db.execute(
            "select source,state,settings,meta from run"
        ).fetchone()
        result = record_quality.summarize(db, source, state, json.loads(rows), json.loads(settings))
    assert result["points"] == 28 and result["expected"] == 1000
    assert result["integrity"]["storage"] == "prefix" and result["integrity"]["plan"] == "short"
    assert len([query for query in queries if "order by pos desc limit 1" in query.lower()]) == 1
    assert not any("order by series,pos" in query.lower() for query in queries)
    stage = make_record(
        tmp_path / "stage.vlt",
        [28],
        [1000],
        source="instrument",
        state="incomplete",
        infos=[{"阶段快照": True, "接收状态": STAGE, "端口关闭": False}],
    )
    item = sessions.describe(stage)
    assert item["state"] == "incomplete" and item["finish"] == STAGE
    assert item["integrity"]["storage"] == "contiguous" and item["integrity"]["plan"] == "short"


def test_real_history_ui_labels_never_turn_flow_complete_into_data_complete(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for real history view logic")
    short = sessions.describe(
        make_record(tmp_path / "short.vlt", [14], [21], infos=[{"端口关闭": True, "退出序列": "未发送"}])
    )
    full = sessions.describe(
        make_record(
            tmp_path / "complete.vlt", [21], [21], infos=[{"端口关闭": False, "退出序列": "已发送"}]
        )
    )
    unknown = sessions.describe(make_record(tmp_path / "unknown.vlt", [14], [None]))
    multi = sessions.describe(make_record(tmp_path / "multi.vlt", [21, 14], [21, 21]))
    stage = sessions.describe(
        make_record(
            tmp_path / "stage.vlt",
            [4],
            [100],
            state="incomplete",
            infos=[{"阶段快照": True, "接收状态": STAGE, "端口关闭": False}],
        )
    )
    short["temporaryRecovery"] = True
    base = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow"
    subprocess.run(
        [
            node,
            "-e",
            r"""
        const assert = require('node:assert/strict')
        const vm = require('node:vm')
        const fs = require('node:fs')
        const rows = JSON.parse(fs.readFileSync(0, 'utf8'))
        const ctx = vm.createContext({rows})
        for(const p of process.argv.slice(1)) vm.runInContext(fs.readFileSync(p,'utf8'),ctx)
        const check = vm.runInContext(`rows.map(item => ({
          badge: recordBrowser.badgeText(item),
          quality: recordBrowser.dataQuality(item),
          point: recordBrowser.pointCount(item),
          device: recordBrowser.deviceQuality(item),
          warning: recordBrowser.warning(item),
          status: recordBrowser.statusOf(item)
        }))`, ctx)
        assert.equal(check[0].point, '14 / 21 点')
        assert.match(check[0].badge,/流程已结束.*点数不足计划.*临时恢复/)
        assert.equal(check[0].status,'待核对')
        assert.match(check[0].device,/退出未确认.*端口已关闭/)
        assert.equal(check[0].warning,'退出未确认')
        assert.match(check[1].quality,/点数符合计划/)
        assert.match(check[1].device,/退出指令已发送.*端口关闭未确认/)
        assert.equal(check[1].status,'待核对')
        assert.equal(check[2].point,'14 点')
        assert.match(check[2].quality,/计划点数未记录/)
        assert.match(check[2].device,/未记录退出指令.*未记录端口关闭/)
        assert.match(check[3].point,/通道 1 21 \/ 21.*通道 2 14 \/ 21/)
        assert.match(check[3].badge,/点数不足计划/)
        assert.match(check[4].badge,/阶段快照 · 未完成/)
        assert.equal(check[4].warning,'')
        assert.match(check[4].device,/不代表仪器已停止/)
        for(const row of check) assert.doesNotMatch(row.badge,/已收齐/)
        """,
            str(base / "live.js"),
            str(base / "record_browser.js"),
        ],
        input=json.dumps([short, full, unknown, multi, stage], ensure_ascii=False),
        text=True,
        check=True,
        timeout=15,
    )
