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
        # Check the frozen worker's numerical imports and argument parser.
        # Never acknowledge the hello event, so no port can be opened.
        args = "--port COM999 --baud 115200 --isolated --internal FTACV --ft 2 256 2 -15 --stream --points 8192 --interval 0.001953125".split()
        stopped = subprocess.run(
            [str(binary), *args], check=True, cwd=tmp, timeout=40, input=b"S", capture_output=True
        )
        hello, end = map(json.loads, stopped.stdout.splitlines())
        if (
            hello.get("event") != "hello"
            or hello.get("version") != __version__
            or hello.get("interval") != 1 / 512
            or hello.get("internal", {}).get("up") is not False
            or end.get("count") != 0
            or end.get("state") != "cancelled"
            or end.get("reason") != "operator"
            or end.get("exit_sequence") is not None
        ):
            raise ValueError("FTACV 启动前取消检查未通过")
        base = [str(binary), "--port", "COM999", "--baud", "115200", "--we1", "HMV", "--stream"]
        blocked = subprocess.run(base, cwd=tmp, timeout=40, capture_output=True)
        if blocked.returncode != 2 or blocked.stdout:
            raise ValueError("冻结程序未拒绝缺少接线确认的 WE1 请求")
        stopped = subprocess.run(
            base + ["--we1-connected", "--rde-disconnected"],
            check=True,
            cwd=tmp,
            timeout=40,
            input=b"S",
            capture_output=True,
        )
        hello, end = map(json.loads, stopped.stdout.splitlines())
        if (
            hello.get("event") != "hello"
            or hello.get("format") != "voltlab.we1-stream/1"
            or hello.get("config", {}).get("rde_disconnected") is not True
            or end.get("event") != "done"
            or end.get("trace") != dict(opened=False, closed=True)
            or end.get("count") != dict(point=0, monitor=0)
            or end.get("stopped") is not True
        ):
            raise ValueError("WE1 启动前取消检查未通过")
        os.replace(binary, output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="存放 work 和 outputs 的目录")
    print(build(parser.parse_args().root.resolve()))
