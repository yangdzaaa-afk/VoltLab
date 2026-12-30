"""Persist only the most recently explicitly confirmed experiment conditions.

This preference is never an imported record's metadata. It contains no
waveform fields, samples, file paths, analysis options or device actions.
"""

import json
import os
import uuid
from datetime import datetime

from voltlab.data.reference import value
from voltlab.experiments.station import reference_offset
from voltlab.workflow import sessions

REF_FIELDS = ("kind", "offset", "ph", "temp")
PREFERENCE_NAME = "experiment-conditions.json"


def _number_text(entered, label):
    if entered is None:
        return ""
    if isinstance(entered, bool) or not isinstance(entered, (str, int, float)):
        raise ValueError(f"{label} 需要有效数字")
    text = str(entered).strip()
    if len(text) > 64:
        raise ValueError(f"{label} 输入过长")
    return text


def normalize(data):
    """Validate the user's condition snapshot without inferring absent values."""
    if not isinstance(data, dict) or set(data) != {"ref", "area", "basis"}:
        raise ValueError("请确认实验参比、面积和输入标度")
    basis = data["basis"]
    if basis not in ("raw", "rhe"):
        raise ValueError("实验输入只能选择原始参比或 RHE")
    supplied = data["ref"]
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict) or set(supplied) - set(REF_FIELDS):
        raise ValueError("实验参比设置无效")
    kind = supplied.get("kind")
    if kind is None:
        kind = ""
    if not isinstance(kind, str):
        raise ValueError("实验参比类型无效")
    ref = dict(kind=kind)
    for k in REF_FIELDS[1:]:
        # Hidden offset text from a previously selected electrode is not an
        # active condition for a table reference or an unspecified reference.
        ref[k] = (
            "" if k == "offset" and kind not in ("total", "she") else _number_text(supplied.get(k), k)
        )
    area = _number_text(data["area"], "面积")
    # An explicitly raw setup may lack the required conversion inputs.
    # An RHE setup must have a real offset; never borrow an older value.
    reference_offset(dict(basis=basis, ref=ref))
    if area:
        if value(dict(area=area), "area", 0) <= 0:
            raise ValueError("电极面积须为正数，未知时请留空")
    # pH/T can remain useful metadata even when a measured total offset
    # is supplied; confirm a provided value, but don't require it.
    for key, bounds in (("ph", (-5, 20)), ("temp", (-273.14, 500)), ("offset", (-10, 10))):
        if ref[key]:
            try:
                value(ref, key, *bounds)
            except OverflowError:
                raise ValueError("实验条件需要有限数值") from None
    return dict(ref=ref, area=area, basis=basis)


def _path():
    # Same per-user managed root as the plot preference, independent file.
    return sessions.home() / PREFERENCE_NAME


def read():
    path = _path()
    if not path.exists() and not path.is_symlink():
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            raise ValueError("条件文件不是有效的小型设置")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(raw, dict)
            or set(raw) != {"version", "confirmedAt", "ref", "area", "basis"}
            or type(raw["version"]) is not int
            or raw["version"] != 1
            or not isinstance(raw["confirmedAt"], str)
        ):
            raise ValueError("条件文件结构无效")
        # Ensure the display timestamp itself is a real date/time, not arbitrary
        # content imported into the preference.
        datetime.fromisoformat(raw["confirmedAt"])
        return dict(
            **normalize({k: raw[k] for k in ("ref", "area", "basis")}),
            confirmedAt=raw["confirmedAt"],
        )
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("无法读取上次已确认的实验条件；原设置文件保持不变") from exc


def confirm(data):
    normalized = normalize(data)
    snapshot = dict(version=1, confirmedAt=datetime.now().isoformat(timespec="seconds"), **normalized)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.stem + "-" + uuid.uuid4().hex + ".temp")
    try:
        with pending.open("x", encoding="utf-8") as handle:
            json.dump(snapshot, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    return dict(**normalized, confirmedAt=snapshot["confirmedAt"])
