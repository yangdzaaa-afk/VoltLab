"""Build the small bench CLI without any vendor resources or analysis tools."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab import __version__

ROOT = Path(__file__).resolve().parents[1]


def build(root):
    if sys.platform != "win32":
        raise SystemExit("请在 Windows 上构建")
    output = root / "outputs" / "现场验收" / f"VoltLab-LinkCheck-{__version__}.exe"
    output.parent.mkdir(parents=True, exist_ok=True)
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="link-", dir=work) as tmp:
        folder = Path(tmp)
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
                "VoltLab-LinkCheck",
                "--exclude-module",
                "tools",
                "--exclude-module",
                "numpy",
                "--exclude-module",
                "unicorn",
                "--exclude-module",
                "pefile",
                str(ROOT / "tools" / "verify" / "acquisition" / "link_check.py"),
            ],
            check=True,
            cwd=tmp,
        )
        binary = folder / "dist" / "VoltLab-LinkCheck.exe"
        result = subprocess.run([str(binary)], check=True, cwd=tmp, timeout=40, capture_output=True)
        if json.loads(result.stdout)["opened"] is not False:
            raise ValueError("无参数检查未通过")
        os.replace(binary, output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="存放 work 和 outputs 的目录")
    print(build(parser.parse_args().root.resolve()))
