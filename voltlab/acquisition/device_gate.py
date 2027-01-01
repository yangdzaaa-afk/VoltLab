"""Keep a local Windows USB port blocked after an unconfirmed shutdown."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt


BLOCKED = "工作站正在使用，或上次退出未确认。请现场核对仪器状态后恢复空闲。"


def folder():
    return Path(os.environ["LOCALAPPDATA"]) / "VoltLab" / "DeviceState"


def _path(port):
    if not (port.startswith("COM") and port[3:].isascii() and port[3:].isdigit()):
        raise ValueError("串口名称无效")
    # COM1 through COM9 with a file extension can still be interpreted as
    # DOS device names on Windows. Never use the port name as the basename.
    return folder() / ("port-" + port + ".state")


def _legacy(path, port):
    """Address an existing old state file literally, outside DOS name parsing."""
    previous = str(path.with_name(port + ".state").absolute())
    if previous.startswith("\\\\?\\"):
        return Path(previous)
    if previous.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + previous[2:])
    return Path("\\\\?\\" + previous)


def _read_state(path):
    try:
        with path.open("rb") as f:
            return f.read(2)
    except FileNotFoundError:
        return b""
    except OSError:
        return None


def _effective_state(path, port, current):
    # An explicit release in the new file supersedes an old pending marker.
    # Unreadable or damaged data cannot authorize a start or an idle command.
    return _read_state(_legacy(path, port)) if current == b"" else current


def blocked(port):
    """Read the state without creating it, reserving the port or opening USB."""
    if sys.platform != "win32":
        return False
    path = _path(port)
    return _effective_state(path, port, _read_state(path)) not in (b"", b"0")


@contextmanager
def hold(port, trace, *, recover=False):
    if sys.platform != "win32":
        if recover:
            raise OSError("无法核对 Windows 工作站状态，未打开串口")
        yield
        return
    target = _path(port)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
    with os.fdopen(fd, "r+b", buffering=0) as f:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise IOError(BLOCKED) from exc

        def write(state):
            f.seek(0)
            if f.write(state) != 1:
                raise IOError("无法更新工作站状态，已取消连接")
            f.truncate(1)
            os.fsync(fd)

        try:
            f.seek(0)
            # The window may have observed a pending state before another
            # process finished. Recheck under the lease before opening USB.
            current = f.read(2)
            prior = _effective_state(target, port, current)
            if recover is True:
                if prior != b"1":
                    raise OSError("未确认端口仍需恢复，未打开串口。请重新检测并核对状态记录。")
            elif prior not in (b"", b"0"):
                raise IOError(BLOCKED)
            # Keep the original incident time through failed recovery attempts.
            # The exclusive lock stays held. Migrate a legacy marker before I/O.
            if current != b"1":
                write(b"1")
            try:
                yield
            finally:
                exited = trace.get("exit_sequence")
                if trace.get("closed") is True and (exited == "sent" or (not recover and exited is None)):
                    write(b"0")
        finally:
            f.seek(0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
