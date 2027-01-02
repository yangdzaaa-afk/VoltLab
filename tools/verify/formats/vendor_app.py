"""Own one isolated CHI process for offline file-format acceptance on Windows."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.inspect_chi import EXPECTED

NEW, OPEN, CLOSE, SAVE_AS, IMPORT = 0xE100, 0xE101, 0xE102, 0xE104, 0x80CB
FILE_COMMANDS = frozenset((NEW, OPEN, CLOSE, SAVE_AS, IMPORT))


def verified_program(path):
    path = Path(path).resolve(strict=True)
    if hashlib.sha256(path.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError("需要已核对的 CHI660E 21.02 原厂程序")
    return path


class VendorApp:
    """File menus only. Never adopt an existing window or send instrument commands."""

    def __init__(self, program, *, folder=None, timeout=12):
        self.source = verified_program(program)
        self.parent = folder
        self.timeout = timeout
        self.process = None
        self.temporary = None

    def __enter__(self):
        if sys.platform != "win32":
            raise OSError("原厂接收方核查需要 Windows")
        import win32con
        import win32gui
        import win32process

        from voltlab.acquisition.link660 import candidates

        if candidates():
            raise RuntimeError("离线原厂核查需在未连接 CP210x 工作站的开发电脑运行")
        self.con, self.gui, self.windows = win32con, win32gui, win32process
        self.temporary = TemporaryDirectory(prefix="voltlab-vendor-", dir=self.parent)
        self.folder = Path(self.temporary.name)
        target = self.folder / self.source.name
        shutil.copyfile(self.source, target)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_HIDE
        try:
            self.process = subprocess.Popen([str(target)], cwd=self.folder, startupinfo=startup)
            self.main = self.wait(
                lambda: next(
                    (
                        h
                        for h in self.roots()
                        if self.gui.GetClassName(h).startswith("Afx:")
                        and self.gui.GetWindowText(h).startswith(
                            "CH Instruments Electrochemical Software"
                        )
                    ),
                    None,
                ),
                "原厂主窗口",
            )
            self.wait(
                lambda: (
                    "[Untitled]" in self.gui.GetWindowText(self.main)
                    and any(
                        self.gui.GetClassName(h).startswith("AfxFrameOrView")
                        for h in self.children(self.main)
                    )
                ),
                "原厂空白文档",
            )
            return self
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def owns(self, hwnd):
        return (
            self.gui.IsWindow(hwnd) and self.windows.GetWindowThreadProcessId(hwnd)[1] == self.process.pid
        )

    def roots(self):
        result = []
        self.gui.EnumWindows(lambda h, _: result.append(h) if self.owns(h) else None, None)
        return result

    def children(self, parent):
        self.require_owned(parent)
        result = []
        self.gui.EnumChildWindows(parent, lambda h, _: result.append(h) if self.owns(h) else None, None)
        return result

    def require_owned(self, hwnd):
        if not self.owns(hwnd):
            raise ValueError("拒绝操作其它进程的窗口")

    def send(self, hwnd, message, wparam=0, lparam=0):
        self.require_owned(hwnd)
        import ctypes
        from ctypes import wintypes

        call = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
        call.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        )
        call.restype = wintypes.LPARAM
        buffer = ctypes.create_unicode_buffer(lparam) if isinstance(lparam, str) else None
        address = ctypes.addressof(buffer) if buffer is not None else lparam
        result = ctypes.c_size_t()
        if not call(
            hwnd, message, wparam, address, self.con.SMTO_ABORTIFHUNG, 5000, ctypes.byref(result)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return result.value

    def command(self, number):
        if number not in FILE_COMMANDS:
            raise ValueError("原厂离线核查只允许文件菜单")
        self.require_owned(self.main)
        self.gui.PostMessage(self.main, self.con.WM_COMMAND, number, 0)
        self.last_file_command = number

    def _window_class(self, handle):
        # The Windows file dialog can destroy a child between enumeration
        # and GetClassName. Skip only that stale handle, not a live error box.
        try:
            return self.gui.GetClassName(handle) if self.owns(handle) else ""
        except Exception as exc:
            if getattr(exc, "winerror", None) == 1400 and not self.gui.IsWindow(handle):
                return ""
            raise

    def dialogs(self):
        return [h for h in self.roots() if self._window_class(h) == "#32770"]

    def error(self, *, hide=True):
        for h in self.dialogs():
            if not self.owns(h):
                continue
            messages = []
            for c in self.children(h):
                if self._window_class(c) == "Static" and self.gui.GetDlgCtrlID(c) == 65535:
                    if text := self.gui.GetWindowText(c):
                        messages.append(text)
            if messages:
                if hide and self.owns(h):
                    self.gui.ShowWindow(h, self.con.SW_HIDE)
                return " ".join(messages)
        return ""

    def diagnostic(self):
        """Read-only bounded window/menu snapshot of this private process only.

        A hidden or disabled dialog is evidence, not permission to reveal,
        focus or interact with it. Menu state is an observed value, not proof
        that MFC has processed the posted command.
        """
        state = {
            "pid": self.process.pid,
            "lastFileCommand": (
                f"0x{self.last_file_command:04X}" if hasattr(self, "last_file_command") else None
            ),
            "windows": [],
            "fileMenuStates": {},
        }

        def safe(get, default=None):
            try:
                return get()
            except Exception as exc:
                # Preserve the original timeout even when a window disappears.
                state.setdefault("diagnosticErrors", [])
                if len(state["diagnosticErrors"]) < 12:
                    state["diagnosticErrors"].append(type(exc).__name__)
                return default

        def window(h, *, title=False):
            if not safe(lambda: self.owns(h), False):
                return None
            info = {
                "handle": h,
                "class": safe(lambda: self.gui.GetClassName(h)),
                "visible": safe(lambda: bool(self.gui.IsWindowVisible(h))),
                "enabled": safe(lambda: bool(self.gui.IsWindowEnabled(h))),
                "controlId": safe(lambda: self.gui.GetDlgCtrlID(h)),
            }
            if title:
                # These are roots of the verified temporary process, not the
                # user's existing instrument application. Redact temp paths.
                value = safe(lambda: self.gui.GetWindowText(h), "")
                info["title"] = re.sub(re.escape(str(self.folder)), "<private-temp>", value, flags=re.I)[
                    :180
                ]
            return info

        for h in safe(self.roots, [])[:20]:
            if (root := window(h, title=True)) is None:
                continue
            children = safe(lambda: self.children(h), [])
            root["childCount"] = len(children)
            # Include child classes and IDs only, never editable text. This
            # reveals whether a dialog contains file picker controls.
            root["children"] = [item for c in children[:40] if (item := window(c)) is not None]
            state["windows"].append(root)

        # Directly inspect only the file-command IDs already in our whitelist.
        # No menu initialization, simulated keystrokes or command retransmit.
        if hasattr(self, "main") and safe(lambda: self.owns(self.main), False):
            visited = set()

            def menu_states(menu, depth=0):
                if not menu or depth > 8 or menu in visited or len(visited) >= 128:
                    return
                visited.add(menu)
                count = safe(lambda: self.gui.GetMenuItemCount(menu), 0)
                for pos in range(min(count, 256)):
                    command = safe(lambda: self.gui.GetMenuItemID(menu, pos))
                    if command in FILE_COMMANDS:
                        flags = safe(lambda: self.gui.GetMenuState(menu, pos, self.con.MF_BYPOSITION))
                        state["fileMenuStates"][f"0x{command:04X}"] = {
                            "rawFlags": flags,
                            "enabled": (
                                not bool(flags & (self.con.MF_DISABLED | self.con.MF_GRAYED))
                                if flags not in (None, -1, 0xFFFFFFFF)
                                else None
                            ),
                        }
                    menu_states(safe(lambda: self.gui.GetSubMenu(menu, pos)), depth + 1)

            menu_states(safe(lambda: self.gui.GetMenu(self.main)))
        return state

    def failure_state(self):
        try:
            return json.dumps(self.diagnostic(), ensure_ascii=False, separators=(",", ":"))
        except Exception as exc:
            return json.dumps({"diagnosticUnavailable": type(exc).__name__})

    def wait(self, check, label):
        stop = time.monotonic() + self.timeout
        while time.monotonic() < stop:
            if self.process.poll() is not None:
                raise RuntimeError(f"原厂程序提前退出 {self.process.returncode}")
            if value := check():
                return value
            time.sleep(0.025)
        raise TimeoutError(f"等待{label}超时；私有原厂状态：{self.failure_state()}")

    def _dialog(self, action):
        def ready():
            if message := self.error(hide=False):
                raise RuntimeError(
                    f"原厂{action}文件名尚未提交，出现提示：{message}；私有原厂状态：{self.failure_state()}"
                )
            return next((h for h in self.dialogs() if self.gui.IsWindowVisible(h)), None)

        return self.wait(ready, f"原厂{action}文件对话框（尚未输入文件名）")

    def _automation(self, hwnd):
        self.require_owned(hwnd)
        import clr
        from System import IntPtr

        root = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "WPF"
        for name in ("UIAutomationClient", "UIAutomationTypes"):
            clr.AddReference(str(root / (name + ".dll")))
        from System.Windows.Automation import (
            AutomationElement,
            Condition,
            ElementNotAvailableException,
            TreeScope,
        )

        tree = AutomationElement.FromHandle(IntPtr(hwnd))
        if tree.Current.ProcessId != self.process.pid:
            raise ValueError("原厂文件对话框的所属进程发生变化")
        try:
            return tree.FindAll(TreeScope.Descendants, Condition.TrueCondition)
        except ElementNotAvailableException:
            # Selecting a file type rebuilds the modern dialog's descendants.
            return ()

    def _filename(self, dialog, path):
        import ctypes

        edits = [
            h
            for h in self.children(dialog)
            if self.gui.GetClassName(h) == "Edit" and self.gui.GetDlgCtrlID(h) in (1148, 1001)
        ]
        if len(edits) == 1:
            self.send(edits[0], self.con.WM_SETTEXT, 0, str(path))
            length = self.send(edits[0], self.con.WM_GETTEXTLENGTH)
            buffer = ctypes.create_unicode_buffer(length + 1)
            self.send(edits[0], self.con.WM_GETTEXT, length + 1, ctypes.addressof(buffer))
            if buffer.value != str(path):
                raise RuntimeError("原厂文件名未接受")
        else:
            edit = self.wait(
                lambda: next(
                    (
                        e
                        for e in self._automation(dialog)
                        if e.Current.AutomationId == "1001" and e.Current.ClassName == "Edit"
                    ),
                    None,
                ),
                "文件名输入框",
            )
            from System.Windows.Automation import ValuePattern

            value = edit.GetCurrentPattern(ValuePattern.Pattern)
            value.SetValue(str(path))
            if value.Current.Value != str(path):
                raise RuntimeError("原厂文件名未接受")
        button = self.gui.GetDlgItem(dialog, 1)
        self.require_owned(button)
        self.gui.ShowWindow(dialog, self.con.SW_HIDE)
        self.gui.PostMessage(button, self.con.BM_CLICK, 0, 0)

    def open(self, path, *, text=False):
        path = Path(path).resolve(strict=True)
        if path.parent != self.folder:
            raise ValueError("原厂只打开本次临时目录中的副本")
        if text:

            def views():
                return {
                    h
                    for h in self.children(self.main)
                    if self._window_class(h).startswith("AfxFrameOrView")
                }

            before = views()
            self.command(NEW)
            self.wait(lambda: views() - before and self.gui.IsWindowEnabled(self.main), "新建导入文档")
            # Do not post IMPORT during MFC's new-document initialisation.
            self.send(self.main, 0)  # WM_NULL on the private receiver only
            time.sleep(0.25)
        self.command(IMPORT if text else OPEN)
        dialog = self._dialog("导入 TXT" if text else "打开 BIN")
        self._filename(dialog, path)
        self.wait(lambda: not self.gui.IsWindow(dialog), "文件读取")
        self.wait(lambda: self.gui.IsWindowEnabled(self.main) or self.error(), "文件解析")
        if message := self.error():
            raise ValueError("原厂拒绝文件，" + message)
        if not text:
            self.wait(lambda: path.name in self.gui.GetWindowText(self.main) or self.error(), "文档标题")
            if message := self.error():
                raise ValueError("原厂拒绝文件，" + message)

    def save(self, path):
        path = Path(path).resolve()
        if path.parent != self.folder or path.exists() or path.suffix not in (".txt", ".bin"):
            raise ValueError("原厂只保存到本次临时目录的新 TXT 或 BIN")
        self.command(SAVE_AS)
        dialog = self._dialog("另存")
        label = "Data Files" if path.suffix == ".bin" else "Text Files"

        def select_type():
            elements = self._automation(dialog)
            from System.Windows.Automation import ElementNotAvailableException, SelectionItemPattern

            try:
                for element in elements:
                    if element.Current.Name.startswith(label):
                        selection = element.GetCurrentPattern(SelectionItemPattern.Pattern)
                        if not selection.Current.IsSelected:
                            selection.Select()
                        return selection.Current.IsSelected
            except ElementNotAvailableException:
                return False
            return False

        self.wait(select_type, "文件类型选择")
        self._filename(dialog, path)

        def saved():
            if message := self.error():
                raise ValueError("原厂保存失败，" + message)
            return (
                path.is_file() and not self.gui.IsWindow(dialog) and self.gui.IsWindowEnabled(self.main)
            )

        self.wait(saved, "另存文件")
        if path.stat().st_size == 0:
            raise ValueError("原厂生成了空文件")
        return path

    def close_document(self):
        if self.error():
            for h in self.dialogs():
                self.gui.PostMessage(h, self.con.WM_COMMAND, self.con.IDCANCEL, 0)
            self.wait(lambda: not self.dialogs(), "关闭错误提示")
        before = len(self.children(self.main))
        self.command(CLOSE)
        self.wait(lambda: len(self.children(self.main)) < before, "关闭文档")

    def __exit__(self, *_):
        if self.process is not None and self.process.poll() is None:
            for h in self.dialogs():
                self.gui.PostMessage(h, self.con.WM_COMMAND, self.con.IDCANCEL, 0)
            stop = time.monotonic() + 2
            while self.dialogs() and time.monotonic() < stop:
                time.sleep(0.025)
            if hasattr(self, "main") and self.owns(self.main):
                self.gui.PostMessage(self.main, self.con.WM_CLOSE, 0, 0)
            stop = time.monotonic() + self.timeout
            while self.process.poll() is None and time.monotonic() < stop:
                for h in self.dialogs():
                    # Only this private process can have unsaved synthetic documents.
                    self.gui.PostMessage(h, self.con.WM_COMMAND, self.con.IDNO, 0)
                time.sleep(0.05)
            if self.process.poll() is None:
                self.temporary._finalizer.detach()
                raise RuntimeError(f"原厂私有进程未退出，保留 PID {self.process.pid} 和 {self.folder}")
        if self.temporary is not None:
            self.temporary.cleanup()
