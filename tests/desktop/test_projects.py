import threading
from types import SimpleNamespace

import pytest

from tests.fixtures.projects import sample, state
from voltlab.desktop import dialogs
from voltlab.desktop.windows import Windows


class Window:
    def __init__(self, title, url, **opts):
        self.title = title
        self.events = SimpleNamespace(
            **{k: [] for k in ("minimized", "maximized", "restored", "closing", "closed")}
        )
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
            return [fn() for fn in self]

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


def test_close_leaves_the_window_open_until_the_usb_worker_finishes(host, monkeypatch):
    from voltlab.desktop.controllers import capture

    finish, stopped = threading.Event(), threading.Event()

    class UsbWorker:
        def __init__(self):
            self.thread = threading.Thread(target=finish.wait)

        def start(self):
            self.thread.start()

        def request_stop(self):
            stopped.set()

        def close(self):
            self.request_stop()
            self.thread.join(2)

    monkeypatch.setattr(capture, "DEVICE_STREAMS", (UsbWorker,))
    api = host.create()
    run = UsbWorker()
    api._attach_session(run)
    window = api._window
    try:
        assert window.events.closing.fire() == [False]
        assert stopped.is_set() and run.thread.is_alive()
        assert api._number in host._windows and "停止采集并保存记录" in window.title
    finally:
        finish.set()
        run.thread.join(2)
    assert window.events.closing.fire() == [None]
    window.events.closed.fire()
    assert api._number not in host._windows
    with pytest.raises(ValueError, match="窗口已关闭"):
        api._attach_session(UsbWorker())


def test_close_waits_for_an_in_flight_diagnostic_and_refuses_new_usb_actions(host, monkeypatch):
    from voltlab.desktop.app import COMMANDS

    writing, finish = threading.Event(), threading.Event()
    result = []

    def diagnostic(*_):
        writing.set()
        assert finish.wait(3)
        return "退出与串口关闭已确认"

    monkeypatch.setitem(COMMANDS, "instrumentSpot", diagnostic)
    api = host.create()
    helper = threading.Thread(target=lambda: result.append(api.call("instrumentSpot", {})))
    helper.start()
    try:
        assert writing.wait(2)
        assert api._window.events.closing.fire() == [False]
        assert "工作站操作" in api._window.title
    finally:
        finish.set()
        helper.join(2)
    assert result == [dict(ok=True, value="退出与串口关闭已确认")]
    assert api._window.events.closing.fire() == [None]
    api._window.events.closed.fire()
    assert not api.call("instrumentSpot", {})["ok"]


def test_close_cannot_miss_a_worker_during_startup(host, monkeypatch):
    from voltlab.desktop.controllers import capture

    starting, allow_start, stopped = (threading.Event() for _ in range(3))
    result = []

    class UsbWorker:
        def __init__(self):
            self.thread = threading.Thread(target=stopped.wait)

        def start(self):
            starting.set()
            assert allow_start.wait(3)
            self.thread.start()

        def request_stop(self):
            stopped.set()

        def close(self):
            self.request_stop()
            self.thread.join(2)

    monkeypatch.setattr(capture, "DEVICE_STREAMS", (UsbWorker,))
    api = host.create()
    run = UsbWorker()
    start = threading.Thread(target=lambda: api._attach_session(run))
    close = threading.Thread(target=lambda: result.append(api._before_close()))
    start.start()
    try:
        assert starting.wait(2)
        close.start()
        assert not result and api._session is None
    finally:
        allow_start.set()
        start.join(2)
        close.join(2)
        stopped.set()
        if run.thread.ident is not None:
            run.thread.join(2)
    assert result == ["正在停止采集并保存记录，完成后可关闭"]
    assert api._session is run


def test_project_stays_registered_while_shutdown_joins_a_diagnostic(host, monkeypatch):
    from voltlab.desktop.app import COMMANDS

    writing, finish = threading.Event(), threading.Event()
    result = []

    def diagnostic(api, *_):
        writing.set()
        assert finish.wait(3)
        result.append(api._retired)

    monkeypatch.setitem(COMMANDS, "instrumentSpot", diagnostic)
    api = host.create()
    action = threading.Thread(target=lambda: api.call("instrumentSpot", {}))
    shutdown = threading.Thread(target=lambda: host.release(api._number))
    action.start()
    try:
        assert writing.wait(2)
        shutdown.start()
        shutdown.join(0.05)
        assert shutdown.is_alive() and api._number in host._windows
    finally:
        finish.set()
        action.join(2)
        shutdown.join(2)
    assert result == [True] and api._number not in host._windows
    assert not api.call("instrumentSpot", {})["ok"]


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


def recorded(path, n):
    from voltlab.workflow import sessions

    cfg = dict(mode="raw", shift="", area="", currentSign="record", paper={})
    run = sessions.Session(sample(n)[:1], cfg, 1, folder=path.parent, destination=path)
    db = sessions.Recorder(path, run.meta, run.initial, "replay")
    try:
        run._commit(db, [n // 2])
        run.change(cfg, f"中点 {n // 2}")
        run._commit(db, [n], "complete")
    finally:
        db.close()
    return path.read_bytes()


def test_vlt_command_line_uses_the_selected_file_and_never_starts_capture(host, tmp_path, monkeypatch):
    from voltlab.desktop.controllers import capture
    from voltlab.workflow import sessions

    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "local")
    monkeypatch.setattr(capture.station, "configured", lambda: pytest.fail("unexpected SSH"))
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("unexpected USB"))
    name = "同名 空白 # 2.VLT"
    local = sessions.home() / name
    other = tmp_path / "other" / name
    recorded(local, 12)
    source = recorded(other, 18)
    opened = host.startup(other)
    boot = opened.call("projectBoot", None)["value"]
    assert boot["name"] == name and opened._session is None
    assert boot["record"][0][0][0][2] == 18 and boot["record"][2] == "complete"
    assert opened.call("projectBoot", None)["value"] is None
    files = opened.call("recordings", None)["value"]
    assert files[0]["opened"] == boot["item"]["opened"]
    assert files[0]["marks"] == 1 and "opened" not in files[1]
    ref = dict(opened=files[0]["opened"], file=name)
    assert opened.call("timeline", ref)["value"][0]["note"] == "中点 9"
    assert opened.call("timeline", name)["value"][0]["note"] == "中点 6"
    assert not host.create().call("timeline", ref)["ok"]
    assert not opened.call("restore", dict(ref, file="伪造.vlt"))["ok"]
    for _ in range(2):
        cut = opened.call("restore", dict(ref, revision=1, cut=True))["value"]
        assert cut[2] == "bookmark" and cut[0][1] == [1] and cut[0][0][1][2] == 9
        assert cut[0][0][1][0].endswith("标记 1") and opened._items[1][0].metadata["标记序号"] == 1
        assert opened.call("restore", dict(ref, revision=1))["value"][0][1] == [0]
        assert opened.call("restore", ref)["value"][0][1] == [0]
    assert len(opened._items) == 2 and source == other.read_bytes()
    opened._window.path = other
    again = opened.call("importRecord", None)["value"]
    assert again["item"]["opened"] == ref["opened"] and len(opened._items) == 2
    assert source == other.read_bytes()
    assert not tuple(other.parent.glob("*-journal"))
    opened._items.clear()
    assert opened.call("restore", ref)["value"][0][1] == [0]
    assert len(opened._items) == 1
    # Mimic replacement between selecting a row and opening its timeline.
    other.write_bytes(source + b"x")
    assert not opened.call("restore", ref)["ok"] and not opened.call("timeline", ref)["ok"]
    assert opened.call("recordings", None)["value"][0]["state"] == "unavailable"
    assert len(opened._items) == 1


def test_opening_a_vlt_in_a_new_window_preserves_the_current_project(host, tmp_path, monkeypatch):
    from voltlab.workflow import sessions

    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    first = host.create()
    first._items = sample()
    first._window.path = tmp_path / "曲线.vlt"
    source = recorded(first._window.path, 52)
    assert first.call("projectOpen", None)["ok"]
    new = host._windows[2]
    assert len(first._items) == 2 and len(new._items) == 1
    assert len(new.call("recordings", None)["value"]) == 1
    assert first._window.path.read_bytes() == source
    bad = tmp_path / "bad.vlt"
    bad.write_bytes(b"broken")
    assert host.startup(bad)._initial["recordError"]
    assert host.startup(tmp_path / "missing.vlt")._initial["recordError"]
    assert bad.read_bytes() == b"broken"


def test_direct_raw_data_keeps_channels_and_failed_names_in_input_order(host, tmp_path):
    from tests.fixtures.chi import raw_record

    a = tmp_path / "信号 A.BIN"
    a.write_bytes(raw_record())
    b = tmp_path / "未写完.bin"
    b.write_bytes(a.read_bytes()[:-20])
    c = tmp_path / "时间.CsV"
    c.write_text("Time/sec,Current/mA\n0,1\n1,3\n", encoding="utf8")
    before = [p.read_bytes() for p in (a, b, c)]
    api = host.startup(a, [b, c])
    boot = api.call("projectBoot", None)["value"]
    assert boot["signals"] == api._list()
    assert [r[:3] for r in boot["signals"]] == [(a.name, "E", 300), (c.name, "t", 2)]
    assert boot["signals"][0][3:] == pytest.approx((100, "CV"))
    assert len(boot["errors"]) == 1 and b.name in boot["errors"][0]
    assert "2 份" in boot["name"]
    assert not api._session and not api._watch and not api._dirty
    assert api.call("projectBoot", None)["value"] is None
    assert [p.read_bytes() for p in (a, b, c)] == before
    assert "单独" in host.startup(a, [tmp_path / "另一个.vlt"])._initial["problem"]
    assert "单独" in host.startup(tmp_path / "项目.vlproj", [a])._initial["problem"]
    assert "problem" in host.startup(tmp_path / "没有.exe")._initial


def test_open_raw_in_other_window_and_save_as_project(host, tmp_path):
    from tests.fixtures.chi import raw_record

    path = tmp_path / "材料.1.bin"
    path.write_bytes(raw_record())
    api = host.create()
    api._items = sample()
    api._window.path = path
    assert api.call("projectOpen", None)["value"] == path.name
    other = host._windows[2]
    assert len(api._items) == 2 and len(other._items) == 1
    assert other._initial["signals"][0][0] == path.name
    other._window.path = tmp_path / "保存后"
    assert other.call("projectSave", state(1))["ok"]
    assert other._window.suggested == "材料.1.vlproj"
    assert host.startup(tmp_path / "保存后.vlproj")._list() == other._list()
    assert path.read_bytes() == raw_record()
    api._window.path = tmp_path / "缺失.bin"
    assert not api.call("projectOpen", None)["ok"]
    assert len(host._windows) == 3


def test_copy_record_dialog_does_not_pick_the_local_namesake(host, tmp_path, monkeypatch):
    from voltlab.workflow import sessions

    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "local")
    local = sessions.home() / "同步.vlt"
    external = tmp_path / "同步.vlt"
    recorded(local, 14)
    original = recorded(external, 24)
    api = host.startup(external)
    item = api._initial["item"]
    ref = dict(file=item["file"], opened=item["opened"])
    assert api.call("copyRecord", ref)["value"] is None
    export = tmp_path / "另存"
    api._window.path = export
    res = api.call("copyRecord", ref)
    assert res["ok"] and res["value"]["marks"] == 1
    assert api._window.suggested == "同步 整份记录.vlt"
    path = export.with_suffix(".vlt")
    assert sessions.timeline(path)[0]["points"] == 12
    assert len(sessions.load(path)[0][0][1][1]) == 24
    assert not api.call("copyRecord", ref)["ok"]
    assert external.read_bytes() == original
    assert not api.call("copyRecord", dict(ref, opened="bad"))["ok"]
    external.write_bytes(b"replaced")
    assert "重新打开" in api.call("copyRecord", ref)["error"]
