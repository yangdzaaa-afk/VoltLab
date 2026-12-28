"""Native file pickers and exclusive file creation for the desktop."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import webview

_owner = ContextVar("dialog_owner", default=None)


@contextmanager
def owner(window):
    token = _owner.set(window)
    try:
        yield
    finally:
        _owner.reset(token)


def _window():
    return _owner.get() or webview.windows[0]


def select_destination(name):
    paths = _window().create_file_dialog(webview.FileDialog.SAVE, save_filename=name)
    if not paths:
        return None
    path = Path(paths if isinstance(paths, str) else paths[0])
    ext = Path(name).suffix
    if path.suffix.lower() != ext:
        path = Path(str(path) + ext)
    return path


def save_as(name, content):
    path = select_destination(name)
    if path is None:
        return "已取消"
    with path.open("xb") as fp:
        fp.write(content)
    return "已保存到 " + str(path)


def open_files(file_types, *, multiple=False):
    return (
        _window().create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=multiple, file_types=file_types
        )
        or ()
    )


def open_file(file_filter):
    selected = open_files((file_filter,))
    return Path(selected[0]) if selected else None


def folder():
    selected = _window().create_file_dialog(webview.FileDialog.FOLDER)
    return Path(selected[0]) if selected else None
