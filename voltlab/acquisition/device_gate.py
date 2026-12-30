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


def _unsafe_state(path):
    try:
        with path.open("rb") as f:
            return f.read(2) not in (b"", b"0")
    except FileNotFoundError:
        return False
    except OSError:
        return True


def blocked(port):
    """Read the state without creating it, reserving the port or opening USB."""
    if sys.platform != "win32":
        return False
    path = _path(port)
    try:
        with path.open("rb") as f:
            prior = f.read(2)
    except FileNotFoundError:
        prior = b""
    except OSError:
        return True
    return _unsafe_state(_legacy(path, port)) if not prior else prior != b"0"


@contextmanager
def hold(port, trace, *, recover=False):
    if sys.platform != "win32":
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
            prior = f.read(2)
            if recover is not True and (
                prior not in (b"", b"0") or (not prior and _unsafe_state(_legacy(target, port)))
            ):
                raise IOError(BLOCKED)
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
