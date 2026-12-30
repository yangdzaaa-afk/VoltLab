"""Project dialogs and window selection, never activate instruments or directory watches."""

from pathlib import Path

from voltlab.desktop import dialogs
from voltlab.desktop.controllers.files import DATA_FILTER, DATA_TYPES
from voltlab.workflow import projects, sessions
from voltlab.workflow.storage import retention


def boot(api, _cmd, _p):
    data, api._initial = api._initial, None
    return data


def report(api, _cmd, changed):
    if type(changed) is not bool:
        raise ValueError("项目状态无效")
    api._dirty = changed
    if api._host:
        api._host.update(api)


def save(api, _cmd, state):
    if api._capture.pending or (api._session and api._session.thread.is_alive()):
        raise ValueError("请先结束回放或分块接收，过程中可用“标记当前时刻”")
    suggested = api._name if api._name else "VoltLab"
    if suggested.lower().endswith(".vlproj"):
        suggested = suggested[:-7] + " 新版"
    if Path(suggested).suffix.lower() in (".vlt", *DATA_TYPES):
        suggested = Path(suggested).stem
    path = dialogs.select_destination(suggested + ".vlproj")
    if path is None:
        return None
    projects.save(path, api._items, state)
    for temporary in api._temporary_runs.values():
        retention.preserve(temporary, sessions.home())
    api._name = path.name
    report(api, None, False)
    return dict(name=path.name, path=str(path), count=len(api._items), plans=len(state["queue"]))


def window(api, cmd, p):
    host = api._host
    if not host:
        if cmd == "projectWindows":
            return []
        raise ValueError("请从桌面版打开项目窗口")
    if cmd == "projectOpen":
        path = dialogs.open_file(f"项目、记录与数据 (*.vlproj;*.vlt;{DATA_FILTER})")
        if not path:
            return
        return host.open_selected(path)._name
    if cmd == "projectNew":
        return host.create()._name
    if cmd == "projectHistory":
        return host.open_history(api)
    if cmd == "projectWindows":
        return host.listing(api)
    if cmd == "projectCycle":
        keys = [item["key"] for item in host.listing(api)]
        if len(keys) <= 1:
            return None
        if type(p) is not int or p not in (-1, 1):
            raise ValueError("请选择上一个或下一个窗口")
        p = keys[(keys.index(api._number) + p) % len(keys)]
    if type(p) is not int:
        raise ValueError("窗口号无效")
    return host.focus(p)


COMMANDS = {
    "projectBoot": boot,
    "projectChanged": report,
    "projectSave": save,
    "projectNew": window,
    "projectHistory": window,
    "projectOpen": window,
    "projectWindows": window,
    "projectSwitch": window,
    "projectCycle": window,
}
