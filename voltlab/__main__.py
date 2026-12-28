"""Windows desktop entry point for both python -m voltlab and PyInstaller."""

import argparse
import sys

from voltlab import __version__
from voltlab.desktop.assets import index_path, validate_resources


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

    from voltlab.desktop.app import Api

    api = Api()
    try:
        webview.create_window(
            f"VoltLab {__version__}  ·  CHI660E",
            str(index_path()),
            js_api=api,
            width=1300,
            height=850,
            min_size=(990, 700),
        )
        webview.start(gui="edgechromium")
    finally:
        api._eis.stop()
        api._cv.stop()
        if api._session:
            api._session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
