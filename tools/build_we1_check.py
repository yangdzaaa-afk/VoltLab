"""Build and gate the fixed low-amplitude WE1 dummy diagnostic."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab import __version__
from voltlab.acquisition.we1_check import DRIVER_REVISION

ROOT = Path(__file__).resolve().parents[1]


def build(root):
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 上构建")
    output = root / "outputs" / "现场验收" / f"VoltLab-WE1-{__version__}-r{DRIVER_REVISION}.exe"
    output.parent.mkdir(parents=True, exist_ok=True)
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="we1-", dir=work) as tmp:
        subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "PyInstaller",
                "--onefile",
                "--log-level",
                "ERROR",
                "--paths",
                str(ROOT),
                "--name",
                "VoltLab-WE1",
                "--exclude-module",
                "tools",
                "--exclude-module",
                "numpy",
                "--exclude-module",
                "unicorn",
                "--exclude-module",
                "pefile",
                str(ROOT / "tools" / "verify" / "acquisition" / "we1_check.py"),
            ],
            check=True,
            cwd=tmp,
        )
        binary = Path(tmp) / "dist" / "VoltLab-WE1.exe"
        no_args = subprocess.run([str(binary)], check=True, capture_output=True, timeout=30)
        if json.loads(no_args.stdout) != {"opened": False}:
            raise ValueError("空参数检查未通过")
        missing_confirmation = subprocess.run(
            [str(binary), "--port", "COM999", "--method", "i-t"],
            capture_output=True,
            timeout=30,
        )
        payload = json.loads(missing_confirmation.stdout)
        if missing_confirmation.returncode == 0 or payload.get("opened") is not False:
            raise ValueError("缺少 WE1 确认时未安全拒绝")
        suite = subprocess.run([str(binary), "--suite"], capture_output=True, timeout=30)
        if suite.returncode == 0 or json.loads(suite.stdout).get("opened") is not False:
            raise ValueError("未确认接线时整组检查未安全拒绝")
        os.replace(binary, output)
    return output


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(build(parser.parse_args().root.resolve()))
