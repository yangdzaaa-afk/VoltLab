"""Context help must agree with actual design previews and be safe during measurement."""

import json
from collections import Counter

import pytest

from tests.experiments.test_station import setup_row
from voltlab import __version__
from voltlab.analysis.equations import RULES, evaluate
from voltlab.desktop.app import Api
from voltlab.experiments.methods import CODES, METHODS, PAGES
from voltlab.experiments.station import program
from voltlab.workflow import sessions


def test_complete_search_index_links_and_calculations(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    topics = api._dispatch("guide", None)
    assert Counter(t["category"] for t in topics) == {"使用帮助": 14, "实验方法": 31, "公式试算": 64}
    by_id = {t["id"]: t for t in topics}
    assert len(by_id) == len(topics)
    assert __version__ in by_id["about"]["articles"][0][0]
    for item in topics:
        assert set(item["related"]) <= by_id.keys()
        assert item["id"] not in item["related"]
        if "calculator" in item:
            calc = item["calculator"]
            key = calc["key"]
            assert key in RULES and item["related"]
            args = {v["key"]: v["example"] for v in calc["fields"]}
            result = api._dispatch("estimate", dict(rule=key, values=args))
            assert result["unit"] == calc["unit"]
            assert result["value"] == evaluate(calc["key"], args)["value"]
            assert not api.call("estimate", dict(rule=key, values={}))["ok"]
        if "code" in item:
            method = item["id"].removeprefix("method-")
            assert method in METHODS
            assert item["code"] == CODES.get(method, method.upper())
            assert item["page"] == PAGES[method] and item["relation"] and item["note"]
            for link in item["related"]:
                assert item["id"] in by_id[link]["related"]
    assert api._items == [] and api._session is None and not list(tmp_path.iterdir())
    assert len(json.dumps(topics, ensure_ascii=False).encode()) < 160000


@pytest.mark.parametrize("key", METHODS)
def test_measured_timing_not_substituted_for_design(key):
    api = Api()
    row = setup_row(key)
    stable = json.dumps(row, allow_nan=False)
    help_data = api._dispatch("guideSetting", row)
    actual = program(row)
    for k in ("note", "samples", "duration", "warnings"):
        assert help_data[k] == actual[k]
    assert "x" not in help_data and "y" not in help_data
    json.dumps(help_data, allow_nan=False)
    if key in ("be", "psa", "eis", "impe"):
        assert help_data["duration"] is None
    assert json.dumps(row, allow_nan=False) == stable


def test_invalid_fields_leave_catalog_and_curve_available():
    api = Api()
    api._dispatch("receiveTest", "whole")
    before = api._list()
    row = setup_row("cv")
    row["fields"]["v"] = ""
    assert not api.call("guideSetting", row)["ok"]
    assert api._list() == before and api.call("guide", None)["ok"]
