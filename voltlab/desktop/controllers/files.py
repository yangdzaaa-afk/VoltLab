"""Import signals and models, manage curves in the current workspace."""

import io
from pathlib import Path

from voltlab.analysis.simulation.chemistry import preset
from voltlab.analysis.simulation.model import simulate
from voltlab.analysis.simulation.results import trace
from voltlab.data.conditions import DENSITY, POTENTIAL, analysis_conditions, comparison
from voltlab.desktop import dialogs
from voltlab.formats import cal_file, cv_file, imp_file
from voltlab.formats.dataio import bundle


def metadata(api, cmd, p):
    legacy = isinstance(p, list) and cmd == "metadata"
    ids = p if legacy else p["ids"]
    if (
        not isinstance(ids, list)
        or not all(type(i) is int and 0 <= i < len(api._items) for i in ids)
        or (not legacy and len(ids) != len(set(ids)))
    ):
        raise ValueError("数据列表已变化，请重新选择通道")
    if legacy:
        return [getattr(api._items[i][0], "metadata", None) or {} for i in ids]
    report = comparison([api._items[i] for i in ids])
    if cmd == "metadata":
        return report
    from voltlab.reporting.sheets.conditions import export

    return dialogs.save_as("VoltLab-采集条件对照.xlsx", export(report))


def review_overlay_conditions(api, _cmd, p):
    """Preflight explicit overlay choices without touching any raw record data."""
    from voltlab.data import bench

    ids = p["ids"]
    if (
        not isinstance(ids, list)
        or len(ids) < 2
        or any(type(i) is not int or not 0 <= i < len(api._items) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("请重新选择要叠加的曲线")
    items = [api._items[i] for i in ids]
    kind = items[0][1][0]
    if kind not in POTENTIAL | DENSITY or any(d[0] != kind for _, d in items):
        raise ValueError("请选中相同坐标类型的曲线")
    choices = p["options"]
    if not isinstance(choices, dict) or choices.get("basis") not in ("original", "raw", "rhe", "recorded"):
        raise ValueError("请明确选择电位标度")
    options = {**choices, "conditionMode": "confirmed"}
    # Device-diagnostic inputs cannot be assigned sample conversion conditions.
    if bench.guard(items, {}) or any(bench.we1(name) for name, _ in items):
        raise ValueError("台架检查数据不可套用实际样品的参比或面积")
    checks, _ = analysis_conditions(items, options)
    return checks


def example_files():
    root = Path.home() / "Desktop/chi660/chi660e"
    return [root / f"cv{i}.bin" for i in (4, 5, 6)]


def examples(api, _cmd, _p):
    if api._examples is not None:
        return api._list(), api._examples
    files = example_files()
    if files and all(f.is_file() for f in files):
        samples = [entry for f in files for entry in bundle(f)]
    else:
        samples = []
        for speed in (20, 50, 100):
            cfg = preset("E")
            cfg.update(name=f"{speed} mV/s", rate=speed / 1000)
            samples.append(trace(simulate(cfg)))
    rows, api._examples = api._add(samples)
    return rows, api._examples


def receive_test(api, _cmd, p):
    from voltlab.acquisition.examples import demonstration
    from voltlab.acquisition.rx_capture import read
    from voltlab.data import TraceName

    raw, title = demonstration(p)
    trace = read(io.BytesIO(raw), title + " 接收测试", TraceName)
    api._items.extend(trace)
    return [api._list(), []]


def preferences(_api, _cmd, _p):
    from voltlab.formats.recovery import read_preferences
    from voltlab.formats.serial_settings import PREFIX, saved_link

    paths = dialogs.open_files(("CHI660E (*.cfg)",))
    if not paths:
        return None
    file = Path(paths[0])
    with file.open("rb") as stream:
        raw = stream.read(PREFIX)
    settings = read_preferences(raw)
    try:
        settings["link"] = saved_link(raw)
    except ValueError:
        # A shorter file can still contain all direction and recovery flags.
        settings["link"] = None
    return [file.name, settings]


DATA_TYPES = (".bin", ".txt", ".csv", ".tmp", ".vlrx", ".dta")
DATA_FILTER = ";".join("*" + kind for kind in DATA_TYPES)


def read_signals(paths, *, noise=None):
    """Decode each selected file atomically, retaining successes and named errors."""
    items, errors = [], []
    for path in paths:
        file = Path(path)
        try:
            if file.suffix.lower() not in DATA_TYPES:
                raise ValueError("不支持该数据格式")
            curves = list(bundle(file, noise=noise) if noise is not None else bundle(file))
            if not curves:
                raise ValueError("文件中没有可分析的曲线")
            items.extend(curves)
        except Exception as exc:
            errors.append(file.name + " · " + str(exc))
    return items, errors


def open_data(api, cmd, p):
    kinds = f"电化学数据 ({DATA_FILTER})" if cmd == "open" else "CHI Retrieve (*.tmp)"
    paths = dialogs.open_files((kinds,), multiple=True)
    items, errors = read_signals(paths or (), noise=(p or {}).get("noise") if cmd == "retrieve" else None)
    api._items.extend(items)
    return [api._list(), errors]


def clear(api, _cmd, _p):
    api._eis.stop()
    api._cv.stop()
    api._watch = None
    api._chart = None
    api._stage_sheet = api._current_stages = None
    api._editor = None
    api._examples = None
    api._items.clear()
    api._session_received.clear()
    api._capture.ids = []
    return


def open_circuit(_api, _cmd, _p):
    path = dialogs.open_file("等效电路 (*.imp;*.json)")
    if path:
        return dict(model=imp_file.load(path), name=path.name)


def open_cv_model(_api, _cmd, _p):
    path = dialogs.open_file("CV 数字模拟 (*.sim;*.json)")
    if path:
        return dict(settings=cv_file.load(path), file=path.name)


def open_quantitation(_api, _cmd, _p):
    path = dialogs.open_file("定量与报告 (*.json;*.cal;*.sa;*.xy;*.rep;*.td)")
    if path:
        return cal_file.load(path)


COMMANDS = {
    "metadata": metadata,
    "reviewOverlayConditions": review_overlay_conditions,
    "conditionsExcel": metadata,
    "examples": examples,
    "receiveTest": receive_test,
    "preferences": preferences,
    "open": open_data,
    "retrieve": open_data,
    "clear": clear,
    "eisOpen": open_circuit,
    "cvOpen": open_cv_model,
    "quantOpen": open_quantitation,
}
