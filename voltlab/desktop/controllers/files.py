"""Import signals and models, manage curves in the current workspace."""

import io
from pathlib import Path

from voltlab.analysis.simulation.chemistry import preset
from voltlab.analysis.simulation.model import simulate
from voltlab.analysis.simulation.results import trace
from voltlab.desktop import dialogs
from voltlab.formats import cal_file, cv_file, imp_file
from voltlab.formats.dataio import bundle


def metadata(api, _cmd, p):
    return [getattr(api._items[i][0], "metadata", None) or {} for i in p]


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
    from voltlab.acquisition.rx_capture import demo, impedance_demo, pulse_demo, read
    from voltlab.data import TraceName

    if p not in ("truncated", "whole", "swv", "imp"):
        raise ValueError("请指定自检类型")
    if p == "imp":
        raw, title = impedance_demo(), "IMP · 12 Ω + (180 Ω ∥ 80 µF)"
    elif p == "swv":
        raw, title = pulse_demo(), "SWV"
    else:
        raw, title = demo(p == "truncated"), "i-t"
    trace = read(io.BytesIO(raw), title + " 接收测试", TraceName)
    api._items.extend(trace)
    return [api._list(), []]


def preferences(_api, _cmd, _p):
    from voltlab.formats.recovery import read_preferences

    paths = dialogs.open_files(("CHI660E (*.cfg)",))
    if not paths:
        return None
    file = Path(paths[0])
    with file.open("rb") as stream:
        return [file.name, read_preferences(stream.read(520))]


def open_data(api, cmd, p):
    kinds = "CHI (*.txt;*.csv;*.bin;*.tmp;*.vlrx)" if cmd == "open" else "CHI Retrieve (*.tmp)"
    paths = dialogs.open_files((kinds,), multiple=True)
    errors = []
    for path in paths or []:
        file = Path(path)
        try:
            api._items.extend(
                bundle(file, noise=(p or {}).get("noise")) if cmd == "retrieve" else bundle(file)
            )
        except Exception as e:
            errors.append(file.name + " · " + str(e))
    return [api._list(), errors]


def clear(api, _cmd, _p):
    api._eis.stop()
    api._cv.stop()
    api._watch = None
    api._chart = None
    api._editor = None
    api._examples = None
    api._items.clear()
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
