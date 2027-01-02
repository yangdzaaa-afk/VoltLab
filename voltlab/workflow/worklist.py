"""Link a planned run to an explicit recorded trace, and persist each run separately.

No device events or output commands. A sequence can mix measurement kinds,
conditions and analysis modes. The index contains no experimental arrays.
"""

import hashlib
import json
import math
import re
import sqlite3
import uuid
from copy import deepcopy
from datetime import datetime

import numpy as np

from voltlab.data.reference import reference
from voltlab.experiments.methods import CODES
from voltlab.experiments.station import validate
from voltlab.experiments.thresholds import check_limit, differences
from voltlab.workflow import coulometry, sessions


def code(row):
    return CODES.get(row["tech"], row["tech"].upper())


def key(name):
    return re.sub(
        r"\.(bin|csv|txt|tmp|vlrx)$", "", str(name).split(" · ")[0].strip(), flags=re.I
    ).casefold()


def fingerprint(item):
    """Stable across relaunch. Includes acquisition conditions and auxiliary columns."""
    n, (_, x, y, f) = item
    h = hashlib.sha256(sessions.encode(sessions.describe_items([item])).encode("utf-8"))
    for a in (x, y, f, *(getattr(n, "source", None) or {}).values()):
        if a is not None:
            h.update(np.ascontiguousarray(a, dtype="<f8").tobytes())
    return h.hexdigest()


def rate(row):
    v = row["fields"].get("slow" if row["tech"] == "tafel" else "v")
    return float(v) if v else None


def primary(name):
    return not re.search(r" · (正向|反向|同相|正交|分量 [12]|Re|Im|通道 [234]|电量|电压)$", str(name))


def allowed(item):
    n, (k, *_) = item
    m = getattr(n, "technique", None)
    modes = ["raw", *coulometry.modes(m, k)]
    if (k == "E" and m != "SSF") or k == "t":
        modes.append("autopeak")
    if k == "E" and m in ("TAFEL", "CV", "LSV"):
        modes += ["corrosion", "rp"]
    if k == "E" and m in ("CV", "LSV", "NPV", "SCV", None):
        modes.append("wave")
    if k == "Z":
        modes += ["bode", "phase", "negative", "eis"]
    if k in ("E", "t", "V", "U", "C", "Q", "ZT"):
        modes.append("window")
    return modes


def compatible(plan, item):
    if plan is None:
        return True
    n, (k, *_) = item
    known = getattr(n, "technique", None)
    if known and known != code(plan):
        return False
    method = plan["tech"]
    kinds = {
        "eis": ("Z",),
        "impt": ("ZT",),
        "impe": ("ZE",),
        "cc": ("C",),
        "ecn": ("U", "t"),
        "be": ("C", "t"),
        "ssf": ("E", "t"),
        "tpa": ("E", "t"),
        **{j: ("t", "Q", "U") for j in ("it", "ca", "step", "ipad", "dpa", "ddpa")},
        **{j: ("V", "U") for j in ("ocp", "cpcr", "istep", "psa", "cp")},
    }
    return k in kinds.get(method, ("E", "Q", "U"))


def propose(rows, items, order=False):
    """Prioritize a unique matching name and technique, then a matching rate.

    Do not assign ambiguous signals by a filename prefix or undocumented order.
    """
    validate(rows)
    choices = []
    used = set()
    for plan in rows:
        options = [j for j, it in enumerate(items) if compatible(plan, it)]
        known = [j for j in options if j not in used and getattr(items[j][0], "technique", None)]
        same = [j for j in known if key(items[j][0]) == key(plan["name"])]
        target = rate(plan)
        at_rate = [
            j
            for j in known
            if target and math.isclose(target, getattr(items[j][0], "scan", None) or -1, rel_tol=1.0e-5)
        ]
        selected = None
        reason = "待指定"
        for group, label in ((same, "文件名"), (at_rate, "扫速"), (known, "方法")):
            if not group:
                continue
            group = [j for j in group if primary(items[j][0])] or group
            if len(group) == 1 or order:
                selected = group[0]
                reason = "顺序" if len(group) > 1 else label
                used.add(selected)
            break
        choices.append(dict(ids=options, selected=selected, reason=reason))
    return dict(choices=choices, modes=[allowed(item) for item in items])


def normalize(row, binding, items, group, index, total, defaults, prepare):
    idx = binding.get("id")
    if type(idx) is not int or not 0 <= idx < len(items):
        raise ValueError("请选择数据")
    item = items[idx]
    name, d = item
    k = d[0]
    if not compatible(row, item):
        raise ValueError("方法或通道不一致")
    mode = binding.get("mode", "raw")
    if mode not in allowed(item):
        raise ValueError("此数据通道不支持该分析")
    ref = row["ref"] if row else binding.get("ref", defaults.get("ref"))
    area = row.get("area", "") if row else binding.get("area", defaults.get("area", ""))
    native = (
        k in ("V", "E", "ZE") and (getattr(item[0], "metadata", None) or {}).get("未记录参比") is True
    )
    basis = binding.get("basis", "original" if native else "raw")
    current = binding.get("currentSign", "record")
    if (
        basis not in ("raw", "rhe") and not (k in ("V", "E", "ZE") and basis == "original")
    ) or current not in (
        "anodic",
        "cathodic",
        "record",
    ):
        raise ValueError("电位标度或电流方向无效")
    sample = str(binding.get("sample", "")).strip()
    if not sample or len(sample) > 160:
        raise ValueError("请输入不超过 160 个字的样品名")
    batch = dict(key=group["key"], title=group["title"], step=index + 1, total=total)
    o = dict(
        mode=mode,
        sample=sample,
        limit=100,
        basis=basis,
        currentSign=current,
        ref=ref,
        area=area,
        paper={
            k: v
            for k, v in defaults.get("paper", {}).items()
            if k in ("layout", "unit", "points", "legend", "aspect")
        },
        batch=batch,
    )
    if row:
        o["conditionsFrom"] = row
    if basis == "original":
        o.pop("ref")
    if k in ("E", "ZE", "V") and basis == "raw":
        reference(ref)
    if mode in ("rp", "wave"):
        o.update(
            mode="special",
            graphKind=mode,
            graphSegment=binding.get("segment") or 1,
            graphWidth=binding.get("graphWidth") or "30",
            graphCenter=binding.get("graphCenter", ""),
            graphLow=binding.get("graphLow", ""),
            graphHigh=binding.get("graphHigh", ""),
            peakSign="scan",
            searchWidth=".5",
            graphLog="clean",
            graphFit="on",
        )
    if mode == "window":
        o.update(
            relationship="curve",
            segment=binding.get("segment") or 1,
            polarity="auto",
            fromX=str(binding.get("fromX", "")).strip(),
            toX=str(binding.get("toX", "")).strip(),
        )
        if not o["fromX"] or not o["toX"]:
            raise ValueError("请指定测量区间的起点和终点")
    if mode == "autopeak":
        o.update(
            peakShape="method",
            peakSign="scan",
            searchWidth=".5",
            minDuration=".1",
            maxDuration="10",
            minCurrent="0",
            timeSign="up",
        )
    # Only reuse a deliberate, supported post-processing recipe. Test on the
    # complete source before allowing the first record to be created.
    recipe = binding.get("recipe") or (defaults.get("recipe") if binding.get("useRecipe") else None)
    if recipe:
        o["recipe"] = deepcopy(recipe)
    warnings = differences(name, row) if row else []
    if row and not getattr(name, "technique", None):
        warnings.append("文件未记录方法，须按通道和实验记录核实")
    if row and rate(row) and getattr(name, "scan", None):
        if not math.isclose(rate(row), float(name.scan), rel_tol=1.0e-5) and not any(
            "扫速" in w for w in warnings
        ):
            warnings.append(f"扫速 · 文件 {name.scan:g} / 方案 {rate(row):g} mV/s")
    metadata = getattr(name, "metadata", None) or {}
    for field in ("恢复提示", "恢复状态", "核验范围"):
        if metadata.get(field):
            warnings.append(str(metadata[field]))
    if metadata.get("来源") == "合成自检":
        warnings.append("合成自检数据")
    result = prepare([item], o)
    if getattr(result[1], "warning", None):
        raise ValueError(result[1].warning)
    digest = fingerprint(item)
    return dict(
        id=idx,
        sample=sample,
        plan=row,
        source=str(name),
        type=getattr(name, "technique", None) or "",
        kind=k,
        count=len(d[1]),
        digest=digest,
        settings=o,
        warnings=warnings,
        state="pending",
        file="",
        check=None,
    )


def new_group(title):
    title = str(title or "").strip()
    if not title or len(title) > 160:
        raise ValueError("请输入不超过 160 个字的组名")
    return dict(
        format=1,
        title=title,
        key=uuid.uuid4().hex,
        created=datetime.now().isoformat(timespec="seconds"),
        state="ready",
        steps=[],
    )


def review(p, items, prepare):
    rows = p.get("rows") or []
    bindings = p.get("bindings")
    if not isinstance(bindings, list) or not 1 <= len(bindings) <= 500:
        raise ValueError("每组可处理 1 至 500 项")
    if rows:
        validate(rows)
        if len(rows) != len(bindings):
            raise ValueError("方案与数据条数不一致")
    group = new_group(p.get("title"))
    seen = set()
    errors = []
    for j, binding in enumerate(bindings):
        try:
            step = normalize(
                rows[j] if rows else None,
                binding,
                items,
                group,
                j,
                len(bindings),
                p.get("defaults", {}),
                prepare,
            )
            if step["digest"] in seen:
                step["warnings"].append("同一数据已用于本组其他步骤")
            seen.add(step["digest"])
            group["steps"].append(step)
        except (
            TypeError,
            ValueError,
            IndexError,
            ArithmeticError,
            KeyError,
            np.linalg.LinAlgError,
        ) as exc:
            errors.append(f"第 {j + 1} 项 · {exc}")
    if errors:
        raise ValueError("\n".join(errors[:10]) + (" …" if len(errors) > 10 else ""))
    if p.get("parent"):
        previous = load(p["parent"])
        if previous.get("deviceQueue"):
            raise ValueError("设备序列不能作为配对回放续做")
        if previous.get("trial"):
            raise ValueError("请从连续试读继续模拟记录")
        if sum(v["state"] != "complete" for v in previous["steps"]) != len(bindings):
            raise ValueError("续做条数已经变化，请回到序列记录重新打开")
        previous_key = previous["key"]
        group["parent"] = previous_key
        pending = iter(group["steps"])
        merged = []
        for idx, step in enumerate(previous["steps"]):
            if step["state"] == "complete":
                prior(previous, step)
                step.setdefault("origin", previous_key)
                merged.append(step)
                continue
            sub = next(pending)
            sub["settings"]["batch"].update(step=idx + 1, total=len(previous["steps"]))
            merged.append(sub)
        group["steps"] = merged
    return group


def location(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("序列编号无效")
    return sessions.home() / "Sequences" / (key + ".json")


def save(group):
    path = location(group["key"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + "-" + uuid.uuid4().hex + ".temp")
    # Replace only our small sequence index after all bytes are durable.
    import os

    with tmp.open("x", encoding="utf-8") as f:
        try:
            f.write(sessions.encode(group))
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def record_path(step):
    fn = step["file"]
    if not isinstance(fn, str) or not re.fullmatch("[0-9]{8}-[0-9]{6}-[a-f0-9]{10}\\.vlt", fn):
        raise ValueError("序列中的文件名无效")
    return sessions.home() / fn


def _trial_integrity(status):
    """A generated trial is complete only with consistent persisted evidence.

    A lifecycle flag is not proof of valid raw bytes or matching manifests;
    prior() additionally decodes the data, verifies CRC and binds plan lengths.
    Device captures are never accepted as synthetic queue records.
    """
    evidence = status["integrity"]
    if (
        status["source"] != "capture"
        or evidence["device"] is not None
        or evidence["storage"] != "contiguous"
        or evidence["metadata"] != "consistent"
        or evidence["plan"] in ("short", "excess", "mixed")
    ):
        raise ValueError("试读记录完整性核对失败：来源、存储、元数据或计划点数不一致")


def _source(group):
    if group.get("trial"):
        return "trial"
    if group.get("deviceQueue"):
        scopes = {s.get("scope") for s in group["steps"]}
        if scopes == {"sample"}:
            return "sample"
        return "unknown" if "sample" in scopes or None in scopes else "bench"
    return "paired" if any(s.get("plan") for s in group["steps"]) else "analysis"


def _sample_history(group, step, index):
    """Only a matching VLT and verified receipt can count as a completed step."""
    from voltlab.workflow import sample_receipt, sequence_receipt

    original = step["state"]
    view = dict(indexState=original, recordState=None, receipt="invalid", canOpen=False)
    try:
        if type(step["ordinal"]) is not int or step["ordinal"] != index:
            raise ValueError("样品记录的序号与原始序列不符")
        items, settings, state, summary = sequence_receipt.read_record(group, step, record_path(step))
        view["recordState"] = state
        step["mode"] = summary["mode"]
        view["canOpen"] = True
        if state == "incomplete" and original in ("recording", "error", "incomplete"):
            # Interrupted runs retain the ordinary explicit recovery path.
            if original == "recording":
                step["state"] = "incomplete"
            return dict(view, receipt="incomplete", reviewIssue="记录尚未完成，仅保留已存数据")
        sample_receipt.inspect(group, step, items, settings, state, summary)
    except (OSError, sqlite3.Error):
        view["reviewIssue"] = "找不到或无法读取原始样品记录"
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, AttributeError) as exc:
        if isinstance(exc, sample_receipt.MissingRequest):
            view["receipt"] = "missing"
        view["reviewIssue"] = str(exc) if isinstance(exc, ValueError) else "样品记录信息不完整"
    else:
        if state == original and state in ("complete", "stopped"):
            return dict(view, receipt="verified")
        view.update(receipt="mismatch", reviewIssue="序列索引与原始记录的结束状态不一致")
    # The original index and VLT are never repaired or promoted by browsing.
    step["state"] = "error"
    group["recoveryBlocked"] = True
    return view


def _read_index(key):
    path = location(key)
    if not path.is_file() or path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("序列索引缺失或过大")
    group = json.loads(path.read_text(encoding="utf-8"))
    if group["format"] != 1 or group["key"] != key or not 1 <= len(group["steps"]) <= 500:
        raise ValueError("序列索引不完整")
    return group


def verify_sample_open(key, index, path, items, settings, state):
    """Recheck the selected VLT against its own index entry before display."""
    from voltlab.workflow import sequence_receipt

    group = _read_index(key)
    if _source(group) != "sample" or type(index) is not int or not 0 <= index < len(group["steps"]):
        raise ValueError("请从原样品序列选择一条记录")
    step = group["steps"][index]
    if type(step["ordinal"]) is not int or step["ordinal"] != index or path != record_path(step):
        raise ValueError("序列索引或文件已经变化，请重新打开序列")
    sequence_receipt.check_identity(group, step, items, settings, state, sessions.describe(path))


def load(key):
    group = _read_index(key)
    # Derive these from the VLT now. Never trust cached review flags from disk.
    group.pop("_history", None)
    group.pop("recoveryBlocked", None)
    if group.get("deviceQueue") and any(s.get("scope") == "sample" for s in group["steps"]):
        group["_history"] = dict(indexState=group["state"], steps={})
    for i, step in enumerate(group["steps"]):
        if "_history" in group and step.get("scope") == "sample":
            if step.get("file") or step["state"] == "complete":
                group["_history"]["steps"][i] = _sample_history(group, step, i)
            continue
        if step.get("file") and step["state"] in ("recording", "complete", "stopped"):
            try:
                status = sessions.describe(record_path(step))
                step["state"] = status["state"]
                if group.get("deviceQueue") and status["state"] == "complete":
                    from voltlab.workflow import sequence_receipt

                    try:
                        sequence_receipt.inspect(group, step, record_path(step))
                    except (ValueError, KeyError, TypeError) as exc:
                        step.update(state="error", error=str(exc))
                if group.get("trial") and status["state"] == "complete":
                    try:
                        _trial_integrity(status)
                    except ValueError as exc:
                        step.update(state="error", error=str(exc))
                if not group.get("trial") or "mode" not in step:
                    step["mode"] = status["mode"]
            except (OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error):
                step["state"] = "missing"
    if all(s["state"] == "complete" for s in group["steps"]) and (
        "_history" not in group or group["state"] == "complete"
    ):
        group["state"] = "complete"
    elif group["state"] != "stopped":
        group["state"] = "incomplete"
    return group


def index():
    root = sessions.home() / "Sequences"
    rows = []
    for path in root.glob("*.json"):
        try:
            group = load(path.stem)
            rows.append(
                dict(
                    key=group["key"],
                    title=group["title"],
                    created=group["created"],
                    source=_source(group),
                    state=group["state"],
                    count=len(group["steps"]),
                    **({"trial": True} if group.get("trial") else {}),
                    done=sum(s["state"] == "complete" for s in group["steps"]),
                )
            )
        except (OSError, ValueError, TypeError, IndexError, KeyError):
            rows.append(
                dict(
                    key=path.stem,
                    title="无法读取序列",
                    created="",
                    state="unavailable",
                    count=0,
                    done=0,
                    source="unknown",
                )
            )
    return sorted(rows, key=lambda a: a["created"], reverse=True)


def details(group):
    steps = []
    history = group.get("_history")
    for i, step in enumerate(group["steps"]):
        o = step["settings"]
        steps.append(
            dict(
                sample=step["sample"],
                **(history["steps"].get(i, {}) if history else {}),
                **(
                    dict(
                        **{k: step[k] for k in ("choices", "channels", "lengths", "labels")},
                        waitBefore=(step.get("plan") or {}).get("waitBefore", ""),
                        waitConfirmed=step.get("waitConfirmed"),
                    )
                    if group.get("trial")
                    else {}
                ),
                plan=(step.get("plan") or {}).get("name", ""),
                source=step["source"],
                kind=step["kind"],
                type=step["type"],
                count=step["count"],
                **(
                    {
                        "variableEndpoint": True,
                        "guardPoints": step["frozen"]["program"].get("guardPoints", step["count"]),
                        "guardSeconds": step["frozen"]["program"].get(
                            "guardSeconds", step["frozen"]["program"].get("endpointGuardSeconds")
                        ),
                        "recordedPoints": step.get("points"),
                    }
                    if group.get("deviceQueue")
                    and step.get("frozen", {}).get("ending")
                    in ("host-be-threshold", "sample-be-threshold", "device-tagged-end")
                    else {}
                ),
                **({"timedWindow": True, "guardWindows": step["count"],
                    "guardSeconds": step["frozen"]["endpointGuardSeconds"],
                    "recordedPoints": step.get("points")}
                   if group.get("deviceQueue") and step.get("frozen", {}).get("ending") == "native-timed-window"
                   else {}),
                **({"chargeEndpoint": True, "maximumSamples": step["count"],
                    "maximumDurationS": step["frozen"]["maximumDurationS"],
                    "chargeLimitC": step["frozen"]["chargeLimitC"], "recordedPoints": step.get("points")}
                   if group.get("deviceQueue") and step.get("frozen", {}).get("ending") == "host-it-charge-or-time"
                   else {}),
                mode=step.get("mode", o["mode"]),
                state=step["state"],
                file=step["file"],
                graph={
                    key: o[key]
                    for key in (
                        "graphKind",
                        "graphSegment",
                        "graphWidth",
                        "graphCenter",
                        "graphLow",
                        "graphHigh",
                    )
                    if key in o
                }
                if o["mode"] == "special"
                else None,
                check=step.get("check"),
                warnings=step["warnings"],
                error=step.get("error", ""),
                note=step.get("note", ""),
                shift=o.get("shift", ""),
                basis=o.get("basis", "raw"),
                ref=o.get("ref"),
                area=o.get("area", ""),
            )
        )
    return dict(
        key=group["key"],
        title=group["title"],
        created=group["created"],
        source=_source(group),
        **(
            dict(indexState=history["indexState"], recoveryBlocked=bool(group.get("recoveryBlocked")))
            if history
            else {}
        ),
        **({"trial": True} if group.get("trial") else {}),
        **({"transport": group["transport"]} if group.get("transport") else {}),
        **({"deviceQueue": True, "port": group["port"]} if group.get("deviceQueue") else {}),
        steps=steps,
        state=group["state"],
    )


def reopen(key, items):
    group = load(key)
    if group.get("deviceQueue"):
        raise ValueError("请重新核对当前设备序列，不要将它作为配对回放启动")
    if group.get("trial"):
        raise ValueError("请从连续试读继续模拟记录")
    candidates = {}
    for j, item in enumerate(items):
        candidates.setdefault(fingerprint(item), j)
    rows = []
    bindings = []
    for step in group["steps"]:
        if step["state"] == "complete":
            continue
        if step.get("plan"):
            rows.append(step["plan"])
        o = step["settings"]
        bindings.append(
            dict(
                id=candidates.get(step["digest"]),
                mode=o["graphKind"] if o["mode"] == "special" else o["mode"],
                sample=step["sample"],
                basis=o["basis"],
                currentSign=o.get("currentSign", "record"),
                fromX=o.get("fromX", ""),
                toX=o.get("toX", ""),
                segment=o.get("graphSegment", o.get("segment", 1)),
                graphWidth=o.get("graphWidth", ""),
                graphCenter=o.get("graphCenter", ""),
                graphLow=o.get("graphLow", ""),
                graphHigh=o.get("graphHigh", ""),
                source=step["source"],
                recipe=o.get("recipe", []),
                ref=o.get("ref"),
                area=o.get("area", ""),
            )
        )
    return dict(key=key, title=group["title"], rows=rows, bindings=bindings)


def prior(group, step):
    if group.get("deviceQueue"):
        from voltlab.workflow import sequence_receipt

        return sequence_receipt.inspect(group, step, record_path(step))
    items, o, state = sessions.load(
        record_path(step), single_input=group.get("transport") == "memory-usb"
    )
    batch = o.get("batch", {})
    if (
        batch.get("key") != step.get("origin", group["key"])
        or batch.get("step") != step["settings"]["batch"]["step"]
    ):
        raise ValueError("保存记录与序列编号不符")
    if group.get("trial"):
        capture = o.get("capture", {})
        index = capture.get("channel")
        if (
            batch.get("trial") is not True
            or capture.get("origin") != "synthetic"
            or type(index) is not int
            or not 0 <= index < len(items)
            or capture.get("method") != step["type"]
            or any((name.metadata or {}).get("试读方案") != step["plan"] for name, _ in items)
        ):
            raise ValueError("试读方案、方法或通道与记录不符")
        if group.get("transport") and (
            group["transport"] != "memory-usb"
            or batch.get("transport") != "memory-usb"
            or not step.get("frozen")
            or any(
                n.metadata.get("合成采集帧") is not True
                or n.metadata.get("核对的实验方案") != step["frozen"]
                for n, _ in items
            )
        ):
            raise ValueError("采集帧来源或冻结程序与序列不符")
        if state == "complete":
            _trial_integrity(sessions.describe(record_path(step)))
            lengths = step["lengths"]
            single = items[0][0].metadata.get("单独读数")
            if (
                len(lengths) != step["channels"]
                or len(step["labels"]) != len(lengths)
                or [len(data[1]) for _, data in items] != [length for length in lengths if length >= 2]
                or (
                    1 in lengths
                    and (not single or single.get("通道") != step["labels"][lengths.index(1)])
                )
            ):
                raise ValueError("试读通道或采样点数量不完整")
            # An interrupted window may have committed the VLT but not the
            # last index update. Bind all channels on the first verified read.
            digest = hashlib.sha256(
                "".join(fingerprint(item) for item in items).encode("ascii")
            ).hexdigest()
            if step["digest"] and step["digest"] != digest:
                raise ValueError("保存记录与原始试读数据不一致")
            step["digest"] = digest
        return items, o, state
    if state == "complete" and (len(items) != 1 or fingerprint(items[0]) != step["digest"]):
        raise ValueError("保存记录与原始文件不一致")
    return items, o, state


def analyze_saved(group, step, items, options, prepare, *, preview=False):
    try:
        return options, prepare(items, deepcopy(options), preview=preview)
    except (ValueError, ArithmeticError, IndexError, np.linalg.LinAlgError) as exc:
        if not group.get("trial"):
            raise
        from voltlab.workflow.pipeline import raw_view

        fallback = raw_view(options)
        result = prepare(items, deepcopy(fallback), preview=preview)
        step["mode"] = "raw"
        notice = f"已保留原始曲线，所选分析未完成。{exc}"
        if notice not in step["warnings"]:
            step["warnings"].append(notice)
        return fallback, result


class Workspace:
    def __init__(self):
        self.group = None
        self.current = None
        self.run = None
        self.position = 0

    def expect(self, key):
        if not self.group or self.group["key"] != key:
            raise ValueError("当前序列已变化，请重新核对")
        return self.group

    def ensure_idle(self):
        if self.group is not None and self.group["state"] == "running":
            raise ValueError("先结束当前序列")

    def review(self, p, items, prepare):
        self.ensure_idle()
        return self.accept(review(p, items, prepare))

    def accept(self, group):
        self.group = group
        self.current = self.run = None
        self.position = next(i for i, s in enumerate(group["steps"]) if s["state"] == "pending")
        return details(group)

    def start(self, p):
        group = self.expect(p["key"])
        if group["state"] != "ready":
            raise ValueError("请重新核对序列")
        if not p.get("ack") and any(
            step["warnings"] for step in group["steps"] if step["state"] == "pending"
        ):
            raise ValueError("请先核查差异或重新选择实验数据")
        group["state"] = "running"
        try:
            save(group)
        except Exception:
            group["state"] = "ready"
            raise

    def begin(self, key, sources, seconds, prepare, bounds):
        group = self.expect(key)
        if group.get("trial") or group["state"] != "running" or self.current is not None:
            raise ValueError("当前不能开始下一项")
        step = group["steps"][self.position]
        idx = step["id"]
        if idx >= len(sources) or fingerprint(sources[idx]) != step["digest"]:
            raise ValueError("回放源已变化，请重新核对")
        items = [sources[idx]]
        o = deepcopy(step["settings"])
        result = prepare(items, o)
        limits = bounds(result, o.get("paper"))
        run = sessions.Session(items, o, seconds or 1.0)
        step["file"] = run.path.name
        step["state"] = "recording"
        self.run = run
        self.current = step
        save(group)
        if seconds:
            run.start()
            answer = dict(index=self.position, id=idx, settings=o, record=run.path.name)
        else:
            run.save_analysis()
            answer = self.finish(key, prepare)
        return answer, run, limits

    def finish(self, key, prepare, stop=False):
        group = self.expect(key)
        step = self.current
        if group["state"] != "running" or not step and not stop:
            raise ValueError("没有待存档的步骤")
        if step:
            run = self.run
            if stop:
                run.close()
            elif run.state == "running":
                raise ValueError("当前记录仍在写入")
            if run.thread.ident is not None:
                run.thread.join()
            if group.get("trial") and not run.error and not run.path.exists() and stop:
                step.update(state="stopped", file="", note="未收到两个完整点，本项未生成记录")
            elif run.error or not run.path.exists():
                step["state"] = "error"
                step["error"] = run.error or "记录未能落盘"
            else:
                try:
                    items, o, state = prior(group, step)
                    if group.get("trial"):
                        if state != run.state or (state == "complete" and run.message):
                            raise ValueError("试读结束状态与已保存记录不一致")
                        if run.message and run.message != "已手动结束离线接收":
                            # Keep the actual stop cause alongside the partial
                            # record, not just on the transient live status bar.
                            step["error"] = run.message
                        channel = o["capture"]["channel"]
                        items = [items[channel]]
                        label = items[0][0].metadata.get("通道") or "通道 " + str(channel + 1)
                        kind = "合成 USB 帧" if group.get("transport") == "memory-usb" else "模拟信号"
                        step["source"] = f"{kind} · {step['type']} · {label}"
                    step.update(state=state, mode=o["mode"], points=len(items[0][1][1]))
                    n, d = items[0]
                    if group.get("transport") == "memory-usb" and len(d[1]) == 1 and state != "complete":
                        step["check"] = None
                        step["note"] = "已保留一个原始采样点，可在历史记录查看；不绘制或分析曲线"
                    else:
                        step["check"] = check_limit(n, d, step["plan"]) if step["plan"] else None
                        result = analyze_saved(
                            group, step, items, o, prepare, preview=state != "complete"
                        )[1]
                        step["note"] = " · ".join(
                            str(v) for v in result[2] if v not in getattr(result, "checks", [])
                        )[:1200]
                except Exception as exc:
                    step.update(state="error", error=str(exc) or "核对记录失败")
            self.current = None
            self.run = None
            self.position = next(
                (i for i, s in enumerate(group["steps"]) if s["state"] == "pending"), len(group["steps"])
            )
            if step["state"] != "complete":
                stop = True
        if self.position == len(group["steps"]) and all(s["state"] == "complete" for s in group["steps"]):
            group["state"] = "complete"
        elif stop:
            group["state"] = "stopped"
        if group.get("trial"):
            # Stopping an unstarted, waiting row leaves it pending for a
            # future resume. The old confirmation token must not survive.
            group.pop("waitingGate", None)
        # The index must be durably committed before another step can run.
        # In a failed write the earlier on-disk index and the raw VLT remain
        # available for explicit recovery; never continue from in-memory state.
        try:
            save(group)
        except Exception:
            group["state"] = "stopped"
            raise
        return dict(
            key=key,
            state=group["state"],
            done=sum(s["state"] == "complete" for s in group["steps"]),
            total=len(group["steps"]),
            error=step.get("error", "") if step else "",
        )
