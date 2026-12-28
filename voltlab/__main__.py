"""Windows desktop entry point for both python -m voltlab and PyInstaller."""

import argparse
import sys

from voltlab import __version__
from voltlab.desktop.assets import validate_resources


def main(argv=None):
    parser = argparse.ArgumentParser(prog="voltlab", description="VoltLab 电化学工作站")
    parser.add_argument("--version", action="version", version=f"VoltLab {__version__}")
    parser.add_argument(
        "--check-renderers", action="store_true", help="检查界面资源和离线计算渲染，不打开设备"
    )
    args = parser.parse_args(argv)
    import matplotlib

    matplotlib.use("Agg")
    if args.check_renderers:
        try:
            from voltlab.desktop.checks import check_renderers

            validate_resources()
            check_renderers()
        except Exception:
            if getattr(sys, "frozen", False):
                return 1
            raise
        return 0

    import webview

    from voltlab.desktop.windows import Windows

    windows = Windows()
    try:
        windows.create()
        webview.start(gui="edgechromium")
    finally:
        windows.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
