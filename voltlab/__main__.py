"""Windows desktop entry point for both python -m voltlab and PyInstaller."""

import argparse
import sys
from pathlib import Path

from voltlab import __version__
from voltlab.desktop.assets import validate_resources


def main(argv=None):
    parser = argparse.ArgumentParser(prog="voltlab", description="VoltLab 电化学工作站")
    parser.add_argument("--version", action="version", version=f"VoltLab {__version__}")
    verify = parser.add_mutually_exclusive_group()
    verify.add_argument(
        "--check-station", action="store_true", help="检查指定实验电脑的端口状态，不打开串口"
    )
    verify.add_argument(
        "--check-renderers", action="store_true", help="检查界面资源和离线计算渲染，不打开设备"
    )
    parser.add_argument("project", nargs="?", type=Path, help="打开 .vlproj 项目或 .vlt 实验记录")
    args = parser.parse_args(argv)
    if args.check_station:
        from voltlab.acquisition.station import configured

        try:
            target = configured()
            if not target or args.project is not None:
                return 2
            target.check()
        except (ValueError, OSError):
            return 1
        return 0
    import matplotlib

    matplotlib.use("Agg")
    if args.check_renderers:
        try:
            from voltlab.desktop.checks import check_renderers

            if args.project is not None:
                if args.project.suffix.lower() == ".vlt":
                    from voltlab.desktop.app import Api
                    from voltlab.desktop.controllers.history import open_record

                    open_record(Api(), args.project)
                else:
                    from voltlab.workflow import projects

                    projects.load(args.project)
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
        windows.startup(args.project)
        webview.start(gui="edgechromium")
    finally:
        windows.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
