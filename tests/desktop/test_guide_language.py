"""Actual help bridge and frontend replay; no hardware, preferences or user files."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.experiments.test_station import setup_row
from voltlab.analysis.equations import evaluate
from voltlab.desktop.app import Api
from voltlab.workflow import sessions

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
ZH = "zh-CN"
EN = "en-navigation-preview"


def response(api, command, data):
    result = api.call(command, data)
    assert result["ok"], result
    return result["value"]


def catalog(api, language):
    return response(api, "guide", {"language": language})


def display_strings(page):
    yield page["title"]
    for key in ("displayGroup", "note", "relation"):
        if key in page:
            yield page[key]
    yield from (x for section in page.get("articles", []) for x in section)
    if rule := page.get("calculator"):
        yield from (rule[k] for k in ("name", "condition", "result", "expression"))
        yield from (f["label"] for f in rule["fields"])


def test_all_help_topics_bilingual_with_identical_scientific_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    original = response(api, "guide", None)
    zh, en = (catalog(api, lang) for lang in (ZH, EN))
    assert len(original) == len(zh) == len(en) == 109
    assert response(api, "readUiLanguage", None)["language"] == ZH
    for obj, ch, eng in zip(original, zh, en, strict=True):
        assert {k: v for k, v in ch.items() if k != "searchAliases"} == obj
        for key in ("id", "category", "related", "code", "page", "group", "rules"):
            assert ch.get(key) == eng.get(key)
        assert ch["title"] in eng["searchAliases"] and eng["title"] in ch["searchAliases"]
        assert not any(re.search(r"[\u3400-\u9fff]", x) for x in display_strings(eng))
        if "articles" in ch:
            assert len(ch["articles"]) == len(eng["articles"])
        if "calculator" in ch:
            one, two = ch["calculator"], eng["calculator"]
            for key in ("key", "expression", "unit"):
                assert one[key] == two[key]
            fields = ("key", "unit", "example")
            assert [[f[k] for k in fields] for f in one["fields"]] == [
                [f[k] for k in fields] for f in two["fields"]
            ]
            values = {f["key"]: f["example"] for f in two["fields"]}
            result = response(api, "estimate", {"rule": two["key"], "values": values})
            assert result["unit"] == two["unit"]
            assert result["value"] == evaluate(two["key"], values)["value"]
    by_id = {t["id"]: t for t in en}
    assert "not identify a non-Faradaic region" in str(by_id["reference"]["articles"])
    assert "template-free writing or direct BIN writing" in str(by_id["tables"]["articles"])
    assert "can be saved directly as TXT" in str(by_id["tables"]["articles"])
    for topics, visible, removed in (
        (
            zh,
            ["开始样品测量", "文件 → 导入宏", "运行序列", "只读分析", "直接处理并归档"],
            ["连续试读", "逐项配对", "离线分块接收", "内置 1 kΩ"],
        ),
        (
            en,
            [
                "Start sample measurement",
                "File → Import macro",
                "Run sequence",
                "read-only",
                "Process and archive directly",
            ],
            ["Continuous trial", "Offline block reception", "built-in 1 kΩ"],
        ),
    ):
        text = " ".join(
            word
            for topic in topics
            if topic["id"] in ("start", "projects", "tables", "capture", "batch")
            for word in display_strings(topic)
        )
        assert all(phrase in text for phrase in visible)
        assert all(phrase not in text for phrase in removed)
    assert "without pausing acquisition" in str(by_id["record"]["articles"])
    assert "project events" in str(by_id["plots"]["articles"])
    assert "without Origin or OrgLab installed" in str(by_id["plots"]["articles"])
    assert "Unsupported figure or worksheet structures" in str(by_id["plots"]["articles"])
    assert "do not change security settings" in str(by_id["plots"]["articles"])
    assert "do not start another experiment" in str(by_id["capture"]["articles"])
    assert not list(tmp_path.iterdir())
    assert api._items == [] and api._session is None
    assert catalog(api, ZH) == zh  # English lookup cannot mutate Chinese presentation.
    # The guide is read-only even with the capture guard active. This is a
    # synthetic bridge state, not a hardware acquisition or device connection.
    api._capture.pending = True
    assert catalog(api, EN) == en
    assert api._capture.pending and api._session is None


@pytest.mark.parametrize(
    "candidate",
    [
        "en-navigation-preview",
        {"language": "en"},
        {"language": "zh-CN", "extra": 1},
        {"other": True},
        {"language": 0},
        {"language": []},
    ],
)
def test_invalid_language_request_cannot_create_settings(candidate, monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    assert not api.call("guide", candidate)["ok"]
    assert not list(tmp_path.iterdir())
    assert response(api, "guide", None)[0]["title"] == "从设计到分析"


@pytest.mark.skipif(not NODE, reason="Node.js is required for the real help controller replay")
def test_actual_help_open_search_calculation_and_language_reopen(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "settings")
    api = Api()
    row = setup_row("cv")
    payload = {lang: catalog(api, lang) for lang in (ZH, EN)}
    payload["row"] = row
    payload["summary"] = response(api, "guideSetting", row)
    calc = next(t["calculator"] for t in payload[EN] if t["id"] == "calc-ac")
    payload["estimate"] = response(
        api, "estimate", {"rule": calc["key"], "values": {f["key"]: f["example"] for f in calc["fields"]}}
    )
    reverse = next(t["calculator"] for t in payload[ZH] if t["id"] == "calc-reverse")
    payload["reverse"] = response(
        api,
        "estimate",
        {"rule": "reverse", "values": {f["key"]: f["example"] for f in reverse["fields"]}},
    )
    fixture = tmp_path / "help.json"
    fixture.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    subprocess.run(
        [NODE, str(Path(__file__).with_name("guide_language_replay.js")), str(ROOT), str(fixture)],
        check=True,
        timeout=20,
    )
    assert api._session is None and api._items == [] and not (tmp_path / "settings").exists()
