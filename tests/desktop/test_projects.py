from types import SimpleNamespace

import pytest

from tests.fixtures.projects import sample, state
from voltlab.desktop import dialogs
from voltlab.desktop.windows import Windows


class Window:
    def __init__(self, title, url, **opts):
        self.title = title
        self.events = SimpleNamespace(**{k: [] for k in ("minimized", "maximized", "restored", "closed")})
        self.confirm_close = False
        self.focus = 0
        self.restored = 0
        self.path = None
        self.suggested = None

    def set_title(self, title):
        self.title = title

    def create_file_dialog(self, *args, **kwargs):
        self.suggested = kwargs.get("save_filename")
        return [str(self.path)] if self.path else []

    def show(self):
        self.focus += 1

    def restore(self):
        self.restored += 1


@pytest.fixture
def host(monkeypatch):
    class Event(list):
        def __iadd__(self, other):
            self.append(other)
            return self

        def fire(self):
            for fn in self:
                fn()

    def create(*args, **kwargs):
        obj = Window(*args, **kwargs)
        for key in vars(obj.events):
            setattr(obj.events, key, Event())
        return obj

    monkeypatch.setattr(dialogs.webview, "create_window", create)
    windows = Windows()
    yield windows
    windows.shutdown()


def test_window_isolation_and_dialog_owner(host, tmp_path):
    first = host.create()
    first._items = sample()
    a = first._window
    a.path = tmp_path / "一"
    a_title = a.title
    assert first.call("projectChanged", True)["ok"]
    assert "*" in a.title and a.confirm_close
    result = first.call("projectSave", state(2))
    assert result["ok"] and result["value"]["count"] == 2
    assert a.suggested == "未命名项目 1.vlproj"
    assert a.title != a_title and not a.confirm_close
    path = tmp_path / "一.vlproj"
    a.path = path
    assert first.call("projectOpen", None)["value"] == path.name
    other = host._windows[2]
    initial = other.call("projectBoot", None)["value"]
    assert initial["files"] == first._list() and initial["state"] == state(2)
    assert other.call("projectBoot", None)["value"] is None
    assert other._items[0][1][1] is not first._items[0][1][1]
    assert not other._watch and not other._session and not other._examples
    assert other._cv is not first._cv and other._batch is not first._batch
    assert other.call("clear", None)["ok"] and not other._items and len(first._items) == 2
    other._window.path = tmp_path / "二"
    assert other.call("projectSave", state())["value"]["name"] == "二.vlproj"
    assert other._window.suggested == "一 新版.vlproj"
    assert first._window.path == path
    assert first.call("projectNew", None)["value"] == "未命名项目 3"
    assert not host._windows[3]._items


def test_switch_in_both_directions_and_close_one_window(host):
    one, two, three = (host.create() for _ in range(3))
    assert one.call("projectCycle", -1)["value"] == three._name
    assert three._window.focus == 1
    assert three.call("projectCycle", 1)["value"] == one._name
    assert not two.call("projectCycle", 0)["ok"]
    two._window.events.minimized.fire()
    assert one.call("projectSwitch", two._number)["ok"] and two._window.restored == 1
    assert three.call("projectChanged", True)["ok"]
    two._window.events.closed.fire()
    assert not one.call("projectSwitch", two._number)["ok"]
    windows = one.call("projectWindows", None)["value"]
    assert [w["active"] for w in windows] == [True, False]
    assert [w["changed"] for w in windows] == [False, True]
    one._window.events.closed.fire()
    assert three.call("projectCycle", 1)["value"] is None
    assert len(host._windows) == 1


def test_cancel_open_or_save_and_corruption(host, tmp_path):
    current = host.create()
    current._items = sample()
    assert current.call("projectChanged", True)["ok"]
    assert current.call("projectSave", state(2))["value"] is None
    assert current.call("projectOpen", None)["value"] is None
    broken = tmp_path / "损坏.vlproj"
    broken.write_bytes(b"not a project")
    current._window.path = broken
    assert not current.call("projectOpen", None)["ok"]
    assert not current.call("projectSave", state(2))["ok"]
    assert broken.read_bytes() == b"not a project"
    assert len(current._items) == 2 and len(host._windows) == 1 and current._window.confirm_close


def test_cannot_save_during_live_read_or_stale_selection(host, tmp_path):
    api = host.create()
    api._window.path = tmp_path / "禁止.vlproj"
    api._capture.pending = True
    assert "接收" in api.call("projectSave", state())["error"]
    api._capture.pending = False
    assert "列表已变化" in api.call("projectSave", state(1))["error"]
    assert not api._window.path.exists()


def test_open_project_from_command_line_without_replacing_any_window(host, tmp_path):
    from voltlab.workflow import projects

    path = tmp_path / "多组 数据.VLPROJ"
    projects.save(path, sample(), state(2))
    current = host.startup(path)
    assert current._initial["state"] == state(2) and current._initial["name"] == path.name
    assert len(current._items) == 2
    assert host.startup(None)._initial is None
    other = tmp_path / "错误.bin"
    other.write_bytes(b"original")
    assert "导入数据" in host.startup(other)._initial["problem"]
    assert host.startup(tmp_path / "missing.vlproj")._initial["problem"]
    damaged = tmp_path / "截断.vlproj"
    damaged.write_bytes(b"bad")
    assert "项目" in host.startup(damaged)._initial["problem"]
    assert other.read_bytes() == b"original"
    assert current._initial["state"] == state(2)
