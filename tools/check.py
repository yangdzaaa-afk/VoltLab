"""One offline verification command for contributors. Does not talk to an instrument."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from voltlab.desktop.assets import validate_resources

ROOT = Path(__file__).resolve().parents[1]


def check(module, *args):
    start = perf_counter()
    subprocess.run([sys.executable, "-X", "utf8", "-m", module, *args], cwd=ROOT, check=True)
    print(f"{module} 通过，耗时 {perf_counter() - start:.2f} 秒", flush=True)


def sample_tests():
    # Explicit paths make removal of a required boundary check fail visibly.
    required = (
        "tests/desktop/test_sample_boundary.py",
        "tests/desktop/test_sample_entry_ui.py",
        "tests/desktop/test_sample_sequence.py",
        "tests/desktop/test_sample_setup.py",
    )
    discovered = sorted(
        path.relative_to(ROOT).as_posix() for path in (ROOT / "tests/desktop").glob("test_sample_*.py")
    )
    return (*required, *(path for path in discovered if path not in required))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--focus",
        choices=("sample", "we1"),
        help="Only affected tests. No USB, SSH, packaging or hardware access.",
    )
    args = parser.parse_args(argv)
    if args.focus == "sample":
        node = shutil.which("node")
        if not node:
            raise SystemExit("普通样品窗口检查需要 Node.js，不能跳过")
        files = validate_resources()
        for script in files:
            if script.name in {"main.js", "tools.js", "instrument.js", "planning.js", "device_queue.js"}:
                subprocess.run([node, "--check", str(script)], cwd=ROOT, check=True)
        check(
            "pytest",
            "-q",
            "--tb=short",
            *sample_tests(),
            "tests/desktop/test_plan_status.py",
            "tests/desktop/test_real_device_boundary.py",
            "tests/desktop/test_device_sequence.py",
            "tests/desktop/test_device_sequence_ui.py",
            "tests/desktop/test_record_quality.py",
            "tests/desktop/test_package.py",
            "tests/acquisition/test_device_gate.py",
            "tests/experiments/test_sample_plan.py",
            "tests/experiments/test_sample_preparation.py",
        )
        print("普通样品离线专项通过，未使用真实设备")
        return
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
    tests = (
        (
            *sample_tests(),
            "tests/acquisition",
            "tests/desktop/test_instrument.py",
            "tests/desktop/test_we1_live.py",
            "tests/desktop/test_we1_plan.py",
            "tests/experiments/test_sample_plan.py",
            "tests/desktop/test_we1_history.py",
            "tests/desktop/test_legacy_potential.py",
            "tests/desktop/test_package.py",
            "tests/desktop/test_bench_methods.py",
        )
        if args.focus == "we1"
        else ()
    )
    check("pytest", "-q", "--tb=short", *tests)
    check("voltlab", "--check-renderers")
    print("代码格式、界面、测试与渲染检查通过")


if __name__ == "__main__":
    main()
