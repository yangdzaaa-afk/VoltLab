from pathlib import Path

from voltlab.desktop import app


def test_clean_profile_uses_generated_cv_without_customer_files(monkeypatch, tmp_path):
    real = Path.home
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    a = app.Api()
    rows, ids = a._dispatch("examples", None)
    assert real() != tmp_path and len(rows) == len(ids) == 3
    assert [row[3] for row in rows] == [20.0, 50.0, 100.0]
    assert all(row[0].startswith("模拟 CV") for row in rows)
    preview = a._dispatch(
        "preview",
        dict(ids=ids, o=dict(mode="autopeak", basis="raw", ref=dict(kind="ags", ph="7", temp="25"))),
    )
    assert len(preview[-1]["metrics"]) == 6
    assert a._dispatch("examples", None)[1] == ids and len(a._items) == 3
    assert not list(tmp_path.glob("*.bin"))
