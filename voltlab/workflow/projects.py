"""Workspace contract. A draft may be incomplete, queued experiments must be valid."""

import json

from voltlab.experiments.methods import METHODS
from voltlab.experiments.station import validate
from voltlab.workflow.storage import project
from voltlab.workflow.storage.channels import encode

KINDS = frozenset("E t V U C Z ZE ZT index Q".split())
VIEWS = ("wave", "curve")
_LEGACY_FIELD = {"cp": "controlRange", "istep": "controlRange", "be": "sens", "ipad": "scales"}


def _form(obj):
    return isinstance(obj, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in obj.items()
    )


def _draft(draft):
    # Keep the text of an unfinished field, even if the waveform cannot yet be calculated.
    if (
        not isinstance(draft, dict)
        or draft.get("tech") not in METHODS
        or draft.get("basis") not in ("raw", "rhe")
        or not isinstance(draft.get("name"), str)
        or not isinstance(draft.get("area"), str)
        or not _form(draft.get("ref"))
        or not {"kind", "ph", "temp", "offset"} <= draft["ref"].keys()
        or draft["ref"]["kind"] not in ("", "ags", "ag3", "sce", "total", "she")
        or draft.get("currentBasis", "absolute") not in ("absolute", "density")
        or not _form(draft.get("fields"))
        or (
            set(draft["fields"]) != set(METHODS[draft["tech"]][1])
            and not (
                draft["tech"] in _LEGACY_FIELD
                and set(draft["fields"])
                == set(METHODS[draft["tech"]][1]) - {_LEGACY_FIELD[draft["tech"]]}
            )
        )
    ):
        raise ValueError("实验草稿缺少方法参数或参比标度")


def _pairs(entries):
    keys = set()
    for key, value in entries:
        if not isinstance(key, str) or key in keys or not isinstance(value, dict):
            raise ValueError("项目含有无效或重复的设置")
        keys.add(key)
        yield key, value


def _selection(ids, items):
    if (
        not isinstance(ids, list)
        or not all(type(i) is int and 0 <= i < len(items) for i in ids)
        or ids != sorted(set(ids))
        or len({items[i][1][0] for i in ids}) > 1
    ):
        raise ValueError("选中曲线的序号或坐标类型不一致")


def _layers(state, items):
    for key, entry in _pairs(state["recipes"]):
        ids = [int(v) for v in key.split(",")]
        _selection(ids, items)
        if key != ",".join(map(str, ids)) or type(entry["original"]) is not bool:
            raise ValueError("处理步骤与曲线不匹配")
        if not isinstance(entry["undo"], list) or not isinstance(entry["redo"], list):
            raise ValueError("撤销记录无效")
        for steps in [entry["steps"], *entry["undo"], *entry["redo"]]:
            if not isinstance(steps, list) or not all(
                isinstance(s, dict) and isinstance(s.get("op"), str) for s in steps
            ):
                raise ValueError("处理步骤缺少操作名")
    for key, layer in _pairs(state["annotations"]):
        ids, *_ = json.loads(key)
        _selection(ids, items)
        if not isinstance(layer["items"], list) or not all(
            isinstance(mark, dict) for mark in layer["items"]
        ):
            raise ValueError("图中标注无效")
    for key, hand in _pairs(state["manual"]):
        prefix, _, number = key.rpartition(":")
        trace = int(number)
        _selection([trace], items)
        if prefix != "signal":
            ids, _ = json.loads(prefix)
            _selection(ids, items)
            if trace not in ids:
                raise ValueError("手动基线与曲线不匹配")
        if not isinstance(hand["entries"], list) or not all(isinstance(e, dict) for e in hand["entries"]):
            raise ValueError("手动基线无效")


def _analysis_conditions(state, items):
    for key, condition in _pairs(state.get("analysisConditions", [])):
        ids = [int(v) for v in key.split(",")]
        _selection(ids, items)
        if (
            not ids
            or key != ",".join(map(str, ids))
            or condition.get("basis") not in ("original", "rhe", "raw", "recorded")
            or condition.get("conditionMode") not in ("confirmed", "saved")
            or not isinstance(condition.get("area"), str)
            or not _form(condition.get("ref"))
            or not {"kind", "ph", "temp", "offset"} <= condition["ref"].keys()
            or condition["ref"]["kind"] not in ("", "ags", "ag3", "sce", "total", "she")
        ):
            raise ValueError("分析条件必须属于明确选中的曲线和有效标度")


def _review(items, state):
    if (
        not isinstance(state, dict)
        or type(state.get("fileCount")) is not int
        or state["fileCount"] != len(items)
        or any(data[0] not in KINDS for _, data in items)
    ):
        raise ValueError("曲线列表已变化，请刷新并重新保存项目")
    _selection(state["selection"], items)
    if (
        state["view"] not in VIEWS
        or state["detail"] not in ("zoom", "full")
        or not isinstance(state["filter"], str)
        or type(state["limit"]) is not int
        or not 1 <= state["limit"] <= 100
        or not _form(state["options"])
        or not state["options"].get("mode")
        or state["options"].get("basis") not in ("rhe", "raw", "original", "recorded")
        or not all(_form(state["styles"][v]) for v in VIEWS)
        or not all(
            state["models"][k] is None or isinstance(state["models"][k], dict)
            for k in ("quant", "cvmodel", "circuit")
        )
    ):
        raise ValueError("工作区设置或绘图参数不完整")
    _draft(state["draft"])
    for tech, draft in _pairs(state["drafts"]):
        _draft(draft)
        if draft["tech"] != tech:
            raise ValueError("草稿与实验方法不一致")
    queue = state["queue"]
    edit = state["edit"]
    if not isinstance(queue, list) or type(edit) is not int or not -1 <= edit < len(queue):
        raise ValueError("实验序列或正在编辑的序号无效")
    summary = validate(queue) if queue else []
    if state["linked"] is not None:
        validate([state["linked"]])
    _layers(state, items)
    _analysis_conditions(state, items)
    return summary


def review(items, state):
    """Validate before any new desktop window can become visible."""
    try:
        encode(state)
        return _review(items, state)
    except (KeyError, TypeError, IndexError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("项目设置不完整或类型不正确") from exc


def save(path, items, state):
    review(items, state)
    project.write(path, items, state)


def load(path):
    items, state = project.read(path)
    return items, state, review(items, state)
