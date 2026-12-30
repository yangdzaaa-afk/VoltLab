"""Build and exercise a Windows one-file distribution. Run with python -m tools.build_windows."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab import __version__
from voltlab.desktop.assets import validate_resources

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = (
    "PyQt5",
    "pandas",
    "IPython",
    "pytest",
    "tkinter",
    "torch",
    "sympy",
    "jupyter",
    "notebook",
    "skimage",
    "sklearn",
    "tools",
    "tests",
    "unicorn",
    "capstone",
)


def command(work, portable=False):
    """Bundle exactly the local assets referenced by index.html, preserving subpaths."""
    args = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--log-level",
        "ERROR",
        "--onefile",
        "--windowed",
        "--name",
        "VoltLab",
        "--paths",
        str(ROOT),
        "--workpath",
        str(work / "build"),
        "--specpath",
        str(work),
        "--distpath",
        str(work / "dist"),
    ]
    preset = Path.home() / ".codex" / "chart-presets"
    if not portable and all((preset / n).is_file() for n in ("matplotlib_style.py", "electrodesk.json")):
        args += ["--paths", str(preset), "--add-data", f"{preset / 'electrodesk.json'}{os.pathsep}."]
    for backend in ("svg", "pdf", "agg"):
        args += ["--hidden-import", f"matplotlib.backends.backend_{backend}"]
    origin_root = ROOT / "voltlab" / "reporting" / "origin"
    origin_template = origin_root / "empty.opju"
    standalone_assets = sorted(
        path
        for pattern in ("*.opju", "*.manifest.json")
        for path in (origin_root / "standalone_assets").glob(pattern)
        if path.is_file() and not path.is_symlink()
    )
    # The standalone facade is optionally imported by name at runtime. It
    # must be discoverable by the frozen importer when present in this build.
    if (origin_root / "standalone_runtime.py").is_file():
        args += ["--hidden-import", "voltlab.reporting.origin.standalone_runtime"]
    for path in [*validate_resources(), origin_template, *standalone_assets]:
        args += ["--add-data", f"{path}{os.pathsep}{path.parent.relative_to(ROOT)}"]
    for name in EXCLUDED:
        args += ["--exclude-module", name]
    return [*args, str(ROOT / "voltlab" / "__main__.py")]


def build(root, portable=False):
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 上构建桌面版")
    root = Path(root).resolve()
    for folder in ("work", "outputs"):
        (root / folder).mkdir(exist_ok=True, parents=True)
    output = root / "outputs" / f"VoltLab Studio {__version__}.exe"
    with TemporaryDirectory(dir=root / "work", prefix="windows-") as tmp:
        work = Path(tmp)
        subprocess.run(command(work, portable), cwd=ROOT, check=True)
        exe = work / "dist" / "VoltLab.exe"
        # Run from an empty directory. Relative repository paths must never be required.
        isolated = work / "test"
        isolated.mkdir()
        subprocess.run([str(exe), "--check-renderers"], cwd=isolated, check=True, timeout=120)
        report = isolated / "local.json"
        checked = subprocess.run(
            [str(exe), "--check-local", str(report)],
            cwd=isolated,
            env=dict(os.environ, LOCALAPPDATA=str(isolated / "profile")),
            timeout=120,
        )
        data = json.loads(report.read_text(encoding="utf-8"))
        if (
            checked.returncode not in (0, 1)
            or data["version"] != __version__
            or data["connection"] != "local-usb"
            or data["device_opened"] is not False
            or data["storage_ready"] is not True
        ):
            raise RuntimeError("成品本机安装检查未通过")
        for option in ("--local-we1", "--local-bench"):
            refused = subprocess.run(
                [
                    str(exe),
                    option,
                    "--port",
                    "COM3",
                    "--method",
                    "i-t",
                    "--log",
                    str(isolated / "never.jsonl"),
                ],
                cwd=isolated,
                timeout=120,
            )
            if refused.returncode != 2 or (isolated / "never.jsonl").exists():
                raise RuntimeError(f"{option} 未拒绝缺少接线确认的调用")
        os.replace(exe, output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=ROOT, help="存放 work 和 outputs 的目录")
    parser.add_argument("--portable", action="store_true", help="只使用仓库中的绘图默认值")
    args = parser.parse_args()
    print(build(args.root, args.portable))


if __name__ == "__main__":
    main()
