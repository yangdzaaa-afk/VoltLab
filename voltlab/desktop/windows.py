"""One WebView and one isolated application state per project window."""

import threading

import webview

from voltlab import __version__
from voltlab.desktop.app import Api
from voltlab.desktop.assets import index_path
from voltlab.desktop.controllers.files import DATA_TYPES, read_signals
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import projects, sessions
from voltlab.workflow.storage import retention

CLOSE_NOTE = "此窗口里有未保存的项目内容。确认直接关闭？\n如需保存，请点“取消”，再按 Ctrl+S。临时恢复文件仍保留，其他窗口不受影响。"


def title(api):
    mark = " *" if api._dirty else ""
    role = "  ·  历史分析（不连接仪器）" if api._history_of is not None else ""
    return f"{api._name}{mark}{role}  ·  VoltLab {__version__}  ·  CHI660E"


class Windows:
    def __init__(self, *, hidden=False, sample_binding=None):
        self.hidden = hidden
        self._sample_binding = sample_binding
        self._windows = {}
        self._discard_on_close = set()
        self._counter = 0
        self._lock = threading.RLock()

    def open_selected(self, path, others=()):
        suffix = path.suffix.lower()
        if others and any(p.suffix.lower() in (".vlt", ".vlproj") for p in (path, *others)):
            raise ValueError("请单独打开项目或实验记录。多份 BIN、TXT 和 CSV 可以一起拖入。")
        if suffix == ".vlt":
            return self.create(path.name, record=path)
        if suffix == ".vlproj":
            return self.create(path.name, projects.load(path))
        if suffix not in DATA_TYPES and not others:
            raise ValueError("请打开 VoltLab 项目、记录或使用“导入数据”支持的文件。")
        items, errors = read_signals((path, *others))
        if not items:
            raise ValueError("无法导入数据。\n" + "\n".join(errors))
        name = path.name if not others else f"数据对照 · {len(others) + 1 - len(errors)} 份"
        return self.create(name, signals=(items, errors))

    def startup(self, path, others=()):
        if path is None:
            return self.create()
        try:
            return self.open_selected(path, others)
        except (ValueError, OSError) as exc:
            return self.create(problem=str(exc))

    def open_history(self, owner):
        """Open or focus one offline analysis window for the active project."""
        with self._lock:
            existing = next(
                (
                    key
                    for key, api in self._windows.items()
                    if api._history_of == owner._number and not api._retired
                ),
                None,
            )
        if existing is not None:
            return self.focus(existing)
        return self.create(history_of=owner._number)._name

    def create(
        self, name=None, project=None, *, problem=None, record=None, signals=None, history_of=None
    ):
        with self._lock:
            self._counter += 1
            key = self._counter
        api = Api(sample_binding=self._sample_binding if history_of is None else None)
        api._host = self
        api._number = key
        api._history_of = history_of
        api._name = name or (f"历史分析 {key}" if history_of is not None else f"未命名项目 {key}")
        if history_of is not None:
            api._initial = dict(historyAnalysis=True, name=api._name)
        if record is not None:
            try:
                api._initial = open_record(api, record)
            except (OSError, ValueError, RuntimeError) as exc:
                api._initial = dict(problem=str(exc), recordError=True)
                api._name = f"未命名项目 {key}"
        if problem:
            api._initial = dict(problem=problem)
        if signals is not None:
            api._items, errors = signals
            api._initial = dict(signals=api._list(), errors=errors, name=api._name)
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

        def closing():
            note = api._before_close()
            if note:
                if not self.hidden:
                    win.set_title(f"{note}  ·  {title(api)}")
                return False
            if not self.hidden:
                win.set_title(title(api))

        def minimized():
            api._minimized = True

        def restored():
            api._minimized = False

        win.events.minimized += minimized
        win.events.maximized += restored
        win.events.restored += restored
        win.events.closing += closing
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

    def protected_records(self, owner):
        """Do not discard a file held by another project/history window."""
        with self._lock:
            return {
                path.absolute()
                for other in self._windows.values()
                if other is not owner
                for path, _ in (
                    *list(other._opened_records.values()),
                    *list(other._record_directory.entries.values()),
                )
            }

    def close_discard(self, api, plan):
        # The explicit command holds the serialized desktop bridge until the
        # native closed event and cleanup. Other history windows cannot open
        # a new reference midway through deletion. No authorization remains
        # armed for a subsequent X/system close or a cancelled native close.
        with api._lifecycle:
            run = api._session
            if api._device_action or (run is not None and run.thread.is_alive()):
                raise ValueError("请先结束当前采集，已接收的数据保留")
        key, win = api._number, api._window
        with self._lock:
            event = getattr(win.events.closed, "is_set", None)
            if (
                self._windows.get(key) is not api
                or key in self._discard_on_close
                or (event is not None and event())
            ):
                raise ValueError("本窗口已关闭或正在关闭")
            self._discard_on_close.add(key)
        prior = win.confirm_close
        win.confirm_close = False  # The explicit browser warning included unsaved project changes.
        closed = False
        try:
            win.destroy()
            event = getattr(win.events.closed, "is_set", None)
            with self._lock:
                closed = event() if event is not None else key not in self._windows
            if not closed:
                raise ValueError("窗口未关闭，临时记录仍保留")
            protected = self.protected_records(api)
            for record_id, (path, identity) in plan.items():
                if path.absolute() not in protected:
                    retention.discard_owned(path, sessions.home(), record_id, identity)
        finally:
            with self._lock:
                self._discard_on_close.discard(key)
            if not closed:
                win.confirm_close = prior
        return dict(closing=True)

    def release(self, key):
        with self._lock:
            api = self._windows.get(key)
        if api:
            api._shutdown()
            # A close event is asynchronous. Keep the project registered
            # until its worker is joined so final application shutdown can
            # still find it and wait for the same durable record.
            with self._lock:
                self._windows.pop(key, None)

    def shutdown(self):
        with self._lock:
            keys = list(self._windows)
        for key in keys:
            self.release(key)
