"""One WebView and one isolated application state per project window."""

import threading

import webview

from voltlab import __version__
from voltlab.desktop.app import Api
from voltlab.desktop.assets import index_path
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import projects

CLOSE_NOTE = (
    "此窗口里有未保存的项目内容。确认直接关闭？\n如需保存，请点“取消”，再按 Ctrl+S。其他窗口不受影响。"
)


def title(api):
    mark = " *" if api._dirty else ""
    return f"{api._name}{mark}  ·  VoltLab {__version__}  ·  CHI660E"


class Windows:
    def __init__(self, *, hidden=False):
        self.hidden = hidden
        self._windows = {}
        self._counter = 0
        self._lock = threading.RLock()

    def startup(self, path):
        if path is None:
            return self.create()
        if path.suffix.lower() == ".vlt":
            return self.create(path.name, record=path)
        try:
            if path.suffix.lower() != ".vlproj":
                raise ValueError(
                    "请拖入 .vlproj 项目或 .vlt 实验记录。BIN、TXT 等数据可从“导入数据”打开。"
                )
            project = projects.load(path)
        except (ValueError, OSError) as exc:
            return self.create(problem=str(exc))
        return self.create(path.name, project)

    def create(self, name=None, project=None, *, problem=None, record=None):
        with self._lock:
            self._counter += 1
            key = self._counter
        api = Api()
        api._host = self
        api._number = key
        api._name = name or f"未命名项目 {key}"
        if record is not None:
            try:
                api._initial = open_record(api, record)
            except (OSError, ValueError, RuntimeError) as exc:
                api._initial = dict(problem=str(exc), recordError=True)
                api._name = f"未命名项目 {key}"
        if problem:
            api._initial = dict(problem=problem)
        if project is not None:
            api._items, state, summary = project
            api._initial = dict(files=api._list(), state=state, summary=summary, name=api._name)
        win = webview.create_window(
            title(api),
            str(index_path()),
            js_api=api,
            width=1300,
            height=850,
            min_size=(990, 700),
            hidden=self.hidden,
            localization={"global.quitConfirmation": CLOSE_NOTE},
        )
        if win is None:
            raise RuntimeError("无法建立项目窗口")
        api._window = win
        with self._lock:
            self._windows[key] = api

        def closed():
            self.release(key)

        def minimized():
            api._minimized = True

        def restored():
            api._minimized = False

        win.events.minimized += minimized
        win.events.maximized += restored
        win.events.restored += restored
        win.events.closed += closed
        return api

    def update(self, api):
        if not self.hidden:
            api._window.confirm_close = api._dirty
            api._window.set_title(title(api))

    def listing(self, owner):
        with self._lock:
            return [
                dict(key=k, name=api._name, active=api is owner, changed=api._dirty)
                for k, api in self._windows.items()
            ]

    def focus(self, key):
        with self._lock:
            target = self._windows.get(key)
        if not target:
            raise ValueError("该窗口已经关闭")
        if not self.hidden:
            if target._minimized:
                target._window.restore()
            target._window.show()
        return target._name

    def release(self, key):
        with self._lock:
            api = self._windows.pop(key, None)
        if api:
            api._shutdown()

    def shutdown(self):
        with self._lock:
            keys = list(self._windows)
        for key in keys:
            self.release(key)
