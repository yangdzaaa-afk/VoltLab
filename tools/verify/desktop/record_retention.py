"""Check real Windows close events using only disposable synthetic VLT records.

No instrument, SSH, user settings or user data are opened. Every acquisition
and preference lives inside this tool's own TemporaryDirectory.
"""

import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

from tools.check_desktop import controls
from voltlab.acquisition.rx_capture import demo
from voltlab.acquisition.source import Source
from voltlab.desktop.controllers import capture, files, planning
from voltlab.desktop.windows import Windows
from voltlab.workflow import sessions
from voltlab.workflow.storage import retention
from voltlab.workflow.streaming import Stream


def call(api, command, options=None):
    result = api.call(command, options)
    if not result["ok"]:
        raise AssertionError(result)
    return result.get("value")


def recording(api, *, truncated=False):
    run = Stream(Source(data=demo(truncated)), {"mode": "raw"})
    api._attach_session(run)
    run.thread.join(10)
    assert not run.thread.is_alive()
    data, _, state = sessions.load(run.path)
    assert len(data[0][1][1]) == (750 if truncated else 1000)
    assert state == ("stopped" if truncated else "complete")
    if truncated:
        assert data[0][0].metadata["接收状态"] == "异常截断"
        assert data[0][0].metadata["恢复提示"]
    return run


def loaded(api):
    evaluate, until, click = controls(api._window)
    until("view==='wave' && $('plot').naturalWidth>0", "原生窗口加载")
    return evaluate, until, click


def discard_button():
    return "[...$('body').querySelectorAll('button')].find(b=>b.textContent.startsWith('关闭窗口并放弃'))"


def exercise(host, keeper, root):
    ev, until, _ = loaded(keeper)
    assert call(keeper, "recordRetention")["autoKeep"]
    normal_archive = recording(keeper)
    assert normal_archive.temporary_id is None

    ev("recordRetentionSettings();true")
    until("$('title').textContent==='记录与恢复设置'", "记录设置入口")
    ev("""
        $('body').querySelector('input[type=checkbox]').checked=false
        ;[...$('body').querySelectorAll('button')].find(b=>b.textContent==='保存全局设置').click()
        true
    """)
    until("$('status').textContent.includes('已关闭自动保留')", "通过真实表单关闭自动保留")
    assert retention.profile(root)["autoKeep"] is False

    cancelled = host.create()
    read, wait, _ = loaded(cancelled)
    kept = recording(cancelled)
    assert kept.temporary_id
    before = kept.path.read_bytes()
    read("recordRetentionSettings();true")
    wait(discard_button(), "本窗口临时记录清理入口")
    read("window.confirm=()=>false;" + discard_button() + ".click();true")
    assert kept.path.read_bytes() == before and cancelled._number in host._windows

    # A native close veto is distinct from the browser's confirmation dialog.
    # It must consume the explicit intent without arming any later X close.
    def veto():
        return False

    cancelled._window.events.closing += veto
    read("window.confirm=()=>true;" + discard_button() + ".click();true")
    wait("$('status').textContent.includes('窗口未关闭')", "原生关闭被否决后保留数据")
    assert kept.path.read_bytes() == before and cancelled._number in host._windows
    cancelled._window.events.closing -= veto
    cancelled._window.destroy()
    assert cancelled._window.events.closed.wait(10)
    assert kept.path.read_bytes() == before

    owner = host.create()
    loaded(owner)
    protected = recording(owner)
    protected_bytes = protected.path.read_bytes()
    viewer = host.create(record=protected.path)
    view, view_wait, _ = controls(viewer._window)
    view_wait("view==='curve' && files.length===1", "另一真实窗口打开临时记录")
    overview = call(owner, "temporaryRecords")
    assert not overview["records"] and overview["retained"] == 1
    viewer._window.destroy()
    assert viewer._window.events.closed.wait(10)
    assert len(call(owner, "temporaryRecords")["records"]) == 1
    owner._window.destroy()
    assert owner._window.events.closed.wait(10)
    assert protected.path.read_bytes() == protected_bytes

    accepted = host.create()
    read, wait, _ = loaded(accepted)
    disposable = recording(accepted)
    failed = recording(accepted, truncated=True)
    failed_bytes = failed.path.read_bytes()
    read("recordRetentionSettings();true")
    wait(discard_button(), "仅列出正常完成且由本窗口拥有的临时记录")
    assert read("$('body').textContent.includes(" + repr(disposable.path.name) + ")")
    read("window.confirm=()=>true;" + discard_button() + ".click();true")
    assert accepted._window.events.closed.wait(10)
    # The closed event precedes the bridge's final scoped cleanup. Wait for
    # that command to finish before checking the filesystem from this thread.
    call(keeper, "recordRetention")
    assert not disposable.path.exists()
    assert failed.path.read_bytes() == failed_bytes
    assert normal_archive.path.exists() and kept.path.read_bytes() == before

    restarted = host.create()
    loaded(restarted)
    assert not call(restarted, "recordRetention")["autoKeep"]
    assert not call(restarted, "temporaryRecords")["records"]
    listed = {entry["file"] for entry in call(restarted, "recordings")}
    assert {kept.path.name, protected.path.name, failed.path.name} <= listed
    final = recording(restarted)
    final_bytes = final.path.read_bytes()
    host.shutdown()
    assert final.path.read_bytes() == final_bytes and failed.path.read_bytes() == failed_bytes
    print(
        "WebView2 记录保留通过，自动保留开关、取消确认、原生关闭否决、普通关闭、"
        "跨窗口引用、明确放弃、异常记录保留、新窗口恢复和应用退出均已核对。"
    )


def main():
    if sys.platform != "win32":
        raise SystemExit("此命令需要 Windows 和 Edge WebView2")
    import webview

    with tempfile.TemporaryDirectory(prefix="voltlab-record-retention-") as temporary:
        root = Path(temporary)
        with (
            patch.object(sessions, "home", return_value=root),
            patch.object(capture.station, "configured", side_effect=RuntimeError("禁止 SSH")),
            patch.object(capture, "candidates", return_value=[]),
            patch.object(planning, "candidates", return_value=[]),
            patch.object(planning, "probe", side_effect=RuntimeError("禁止真实端口探测")),
            patch.object(files, "example_files", return_value=[]),
        ):
            host = Windows(hidden=True)
            keeper = host.create()
            outcome = []

            def run():
                try:
                    exercise(host, keeper, root)
                    outcome.append(True)
                except Exception:
                    traceback.print_exc()
                finally:
                    host.shutdown()
                    for window in reversed(list(webview.windows)):
                        window.destroy()

            try:
                webview.start(run, gui="edgechromium", private_mode=True)
            finally:
                host.shutdown()
            if not outcome:
                raise SystemExit("记录保留原生自检未完成")


if __name__ == "__main__":
    main()
