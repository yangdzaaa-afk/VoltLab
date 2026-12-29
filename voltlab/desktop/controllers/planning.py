"""Experiment plans, reference settings, macro import and the explicit connection check."""

import json
from pathlib import Path

from voltlab.acquisition import dummy
from voltlab.acquisition.link660 import candidates, probe
from voltlab.acquisition.usb_info import port_report
from voltlab.data.reference import reference
from voltlab.desktop import dialogs
from voltlab.experiments.macro_import import parse_macro
from voltlab.experiments.methods import CODES, FIELDS, GROUPS, LABELS, METHODS, OPTIONS
from voltlab.experiments.station import rebase, upgrade_plan, validate
from voltlab.experiments.thresholds import differences
from voltlab.reporting.preview import waveform


def catalog(_api, _cmd, _p):
    checks = (
        "i-t",
        *dummy.STEPS,
        "STEP",
        "IPAD",
        "SSF",
        "FTACV",
        *dummy.SWEEPS,
        *dummy.pulses.PERIODS,
        *dummy.amperometric.MEASURED,
        *dummy.alternating.WAVE_COUNTS,
        *dummy.spectral.METHODS,
        "IMP",
    )
    return [GROUPS, METHODS, FIELDS, CODES, OPTIONS, LABELS, checks]


def change_basis(_api, _cmd, p):
    return rebase(p["row"], p["target"])


def ports(_api, _cmd, _p):
    return [port_report(), candidates()]


def probe_port(_api, _cmd, p):
    trace = {}
    summary = probe(p, trace=trace)
    return dict(summary=summary, port=p["port"], baud=p["baud"], **trace)


def preview_wave(_api, _cmd, p):
    return waveform(p)


def calculate_reference(_api, _cmd, p):
    return reference(p)


def validate_queue(_api, _cmd, p):
    return validate(p)


def save_queue(_api, _cmd, p):
    validate(p)
    return dialogs.save_as("VoltLab.json", json.dumps(p, ensure_ascii=False, indent=2).encode("utf8"))


def compare_plan(api, _cmd, p):
    return [[str(api._items[i][0]), differences(api._items[i][0], p["row"])] for i in p["ids"]]


def read_macro(api, _cmd, p):
    if not p.get("template"):
        paths = dialogs.open_files(("CHI 宏 (*.mcr;*.txt)",))
        if not paths:
            return
        source = Path(paths[0])
        if source.stat().st_size > 3 * 1024 * 1024:
            raise ValueError("请选择 MCR 或宏文本")
        api._imported_macro = (source.read_bytes(), source.name)
    if api._imported_macro is None:
        raise ValueError("请先打开宏")
    reference(p["ref"])
    return parse_macro(*api._imported_macro, p["ref"], p.get("area", ""), p.get("template"))


def load_queue(_api, _cmd, _p):
    paths = dialogs.open_files(("VoltLab (*.json)",))
    if paths:
        rows = json.loads(Path(paths[0]).read_text(encoding="utf-8-sig"))
        rows = [upgrade_plan(row) for row in rows]
        validate(rows)
        return rows
    return


COMMANDS = {
    "catalog": catalog,
    "rebase": change_basis,
    "ports": ports,
    "probe": probe_port,
    "wave": preview_wave,
    "reference": calculate_reference,
    "queue": validate_queue,
    "savequeue": save_queue,
    "comparePlan": compare_plan,
    "readMacro": read_macro,
    "load": load_queue,
}
