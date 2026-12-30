"""Windows desktop entry point for both python -m voltlab and PyInstaller."""

import argparse
import sys
from pathlib import Path

from voltlab import __version__
from voltlab.desktop.assets import validate_resources


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("--local-we1", "--local-bench"):
        import matplotlib

        matplotlib.use("Agg")
        if argv[0] == "--local-bench":
            from voltlab.desktop.local_bench import local_bench

            return local_bench(argv[1:])
        from voltlab.desktop.local_we1 import local_we1

        return local_we1(argv[1:])
    parser = argparse.ArgumentParser(
        prog="voltlab", description="VoltLab 电化学工作站", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"VoltLab {__version__}")
    verify = parser.add_mutually_exclusive_group()
    verify.add_argument(
        "--check-station", action="store_true", help="检查指定实验电脑的端口状态，不打开串口"
    )
    verify.add_argument(
        "--check-renderers", action="store_true", help="检查界面资源和离线计算渲染，不打开设备"
    )
    verify.add_argument(
        "--check-local", metavar="新报告.json", type=Path, help="检查本机安装和 USB 枚举，不打开串口"
    )
    verify.add_argument(
        "--check-standalone-opju",
        metavar="空目录",
        type=Path,
        help="仅在指定空目录核验独立 OPJU 模板及合成导出，不接触设备或 Origin",
    )
    parser.add_argument("project", nargs="?", type=Path, help="打开项目、记录或 CHI 实验数据")
    parser.add_argument("more", nargs="*", type=Path, help="多份 BIN、TXT 或 CSV 可一起打开")
    args = parser.parse_args(argv)
    if args.check_standalone_opju:
        from voltlab.desktop.standalone_check import check

        return 2 if args.project is not None or args.more else check(args.check_standalone_opju)
    if args.check_local:
        from voltlab.desktop.readiness import check

        return 2 if args.project is not None else check(args.check_local)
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
                paths = (args.project, *args.more)
                if args.more or args.project.suffix.lower() not in (".vlproj", ".vlt"):
                    from voltlab.desktop.controllers.files import read_signals

                    items, errors = read_signals(paths)
                    if errors or not items:
                        raise ValueError("\n".join(errors) or "没有数据")
                elif args.project.suffix.lower() == ".vlt":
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
        windows.startup(args.project, args.more)
        webview.start(gui="edgechromium")
    finally:
        windows.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
