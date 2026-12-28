"""One offline verification command for contributors. Does not talk to an instrument."""

import shutil
import subprocess
import sys
from pathlib import Path

from voltlab.desktop.assets import validate_resources

ROOT = Path(__file__).resolve().parents[1]


def check(module, *args):
    subprocess.run([sys.executable, "-X", "utf8", "-m", module, *args], cwd=ROOT, check=True)


def main():
    packages = ("voltlab", "tools", "tests")
    check("ruff", "check", "--no-cache", *packages)
    check("ruff", "format", "--check", "--no-cache", *packages)
    files = validate_resources()
    scripts = [f for f in files if f.suffix == ".js"]
    node = shutil.which("node")
    if not node:
        raise SystemExit("检查界面脚本需要 Node.js，请先将 node 加入 PATH")
    for script in scripts:
        subprocess.run([node, "--check", str(script)], cwd=ROOT, check=True)
    print(f"已检查 {len(files)} 个界面文件，其中包含 {len(scripts)} 个 JavaScript 脚本", flush=True)
    check("pytest", "-q", "--tb=short")
    check("voltlab", "--check-renderers")
    print("代码格式、界面、测试与渲染检查通过")


if __name__ == "__main__":
    main()
