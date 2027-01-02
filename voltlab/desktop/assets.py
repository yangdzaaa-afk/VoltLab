"""Locate local interface files relative to the installed package, independent of the CWD."""

from html.parser import HTMLParser
from pathlib import Path


def index_path():
    return Path(__file__).resolve().parents[1] / "ui" / "index.html"


class _References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.resources = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script" and fields.get("src"):
            self.resources.append(fields["src"])
        elif tag == "link" and fields.get("rel") == "stylesheet":
            self.resources.append(fields["href"])


def validate_resources():
    """Return the exact files required by the shell. Used by build and frozen self-test."""
    index = index_path()
    parser = _References()
    parser.feed(index.read_text(encoding="utf-8"))
    parser.close()
    root = index.parent
    files = [(root / href).resolve() for href in parser.resources]
    if len(files) != len(set(files)) or not {".js", ".css"} <= {p.suffix for p in files}:
        raise RuntimeError("界面缺少脚本、样式或存在重复引用")
    for path in files:
        if not path.is_relative_to(root) or not path.is_file() or path.suffix not in (".js", ".css"):
            raise RuntimeError(f"界面资源缺失或路径错误 · {path.name}")
    return [index, *files]


def validate_bridge():
    """Check the desktop's JS bridge independently of the application's HTML assets."""
    try:
        from webview.util import get_js_dir

        directory = Path(get_js_dir())
    except (ImportError, OSError) as exc:
        raise RuntimeError("无法加载 pywebview 桌面组件，请修复本机运行环境。") from exc

    # pywebview 6 orders the bootstrap using the polyfill slot, even on Edge
    # where the polyfill itself is skipped. Omitting js/lib breaks API binding.
    names = ("api.js", "state.js", "customize.js", "finish.js", "lib/polyfill.js", "lib/dom_json.js")
    for name in names:
        try:
            with (directory / name).open("rb") as file:
                if file.read(1):
                    continue
        except OSError:
            pass
        raise RuntimeError(f"界面无法响应操作。请补齐 pywebview/js/{name} 后重新打开 VoltLab。")
