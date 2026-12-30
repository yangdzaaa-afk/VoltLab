"""Long i-t recordings use their existing exact numeric columns as the USB evidence."""

import json
import sqlite3
import zlib
from contextlib import closing

import numpy as np
import pytest

from tests.desktop import test_it_charge_endpoint as bench
from voltlab.workflow import it_columns, sessions, we1_data

api = bench.api


@pytest.mark.parametrize("stop", [False, True])
def test_terminal_column_evidence_and_corruption(api, monkeypatch, tmp_path, stop):
    monkeypatch.setattr(it_columns, "COMPACT_AT", 3)
    row = bench.design(dt=".012", duration=".12", charge=".00001")
    n = 5 if stop else 10
    wire, _ = bench.wirepoints(monkeypatch, row, [4e-6] * n, fault="stop" if stop else "")
    started = bench.start(api, bench.review(api, row))
    if stop:
        assert wire.gate.wait(4)
        bench.call(api, "end", dict(record=started["record"]))
    api._session.thread.join(8)
    live = api._session
    assert live.state == ("stopped" if stop else "complete"), live.error
    path = tmp_path / started["record"]
    [(name, (_, x, _, _))], _, state = sessions.load(path)
    assert state == live.state and len(x) == n
    assert name.metadata["WE1 原始记录"] == live.trace
    assert we1_data.digest(live.trace) == name.metadata["原始 JSON SHA-256"]
    from voltlab.data.tables import page, table_of
    from voltlab.workflow.live_readout import LiveReadout

    items, options, _ = sessions.load(path)
    sample = page(table_of(items), start=n - 2, size=2)
    assert len(sample["rows"]) == 2 and sample["total"] == n
    assert "WE1 原始记录" not in sample["meta"]
    assert sample["meta"]["原始 JSON SHA-256"] == we1_data.digest(live.trace)
    assert items[0][0].metadata["WE1 原始记录"] == live.trace
    summary = LiveReadout(path.name).values(items, options["capture"])
    charge = summary["charge"]
    assert charge["intervalIntegral"] == name.source[it_columns.INTEGRAL][-1]
    assert charge["value"] == name.source["接收累积电量 / C"][-1]
    assert charge["cutoffActive"] is True
    with closing(sqlite3.connect(path)) as db:
        original = db.execute("select meta from run").fetchone()[0]
        meta = json.loads(original)
        marker = meta[0][6]["WE1 原始记录"]["series"]["readings"]
        assert marker == dict(storage="it-columns-le-v1", width=4, count=n)
        marker["count"] += 1
        db.execute("update run set meta=?", (json.dumps(meta),))
        db.commit()
        with pytest.raises(ValueError, match="原码索引"):
            sessions.load(path)
        db.execute("update run set meta=?", (original,))
        blob = db.execute("select raw from chunks where pos=0").fetchone()[0]
        chunk = np.frombuffer(blob, dtype="<f8").copy()
        offset = 2 + meta[0][7].index("原码字节 1–4 / LE")
        for code in (1 << 32, 0.5, chunk[offset] + 1):
            chunk[offset] = code
            raw = chunk.tobytes()
            db.execute("update chunks set raw=?,crc=? where pos=0", (raw, zlib.crc32(raw)))
            db.commit()
            with pytest.raises(ValueError):
                sessions.load(path)
