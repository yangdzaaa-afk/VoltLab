"""One offline verification command for contributors. Does not talk to an instrument."""

import argparse
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from time import perf_counter

from voltlab.desktop.assets import validate_resources

ROOT = Path(__file__).resolve().parents[1]


def check(module, *args):
    start = perf_counter()
    # -X applies only to this interpreter. Child interpreters started by
    # xdist also need UTF-8 for the CLI and Node.js subprocess pipes on Windows.
    env = dict(os.environ, PYTHONUTF8="1") if module == "pytest" and "-n" in args else None
    subprocess.run([sys.executable, "-X", "utf8", "-m", module, *args], cwd=ROOT, check=True, env=env)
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


# Tests sharing an encoder/decoder run as one family. The keys select tests
# only; hardware capabilities always come from the application.
FAMILIES = {
    "it": ("route", "charge", "voltage", "adc_stop", "auxiliary", "operator_stop", "pause"),
    "cv lsv": ("scan", "sweep_levels", "adc_stop", "auxiliary", "cv_reverse", "pause"),
    "scv tafel": ("linear",),
    "ca cc step": ("steps", "step_levels", "auxiliary", "adc_stop"),
    "dpv npv dnpv swv": ("pulse",),
    "dpa ddpa tpa": ("chrono_pulse",),
    "acv shacv": ("sine",),
    "ftacv": ("fourier",),
    "ipad": ("integrated",),
    "cp cpcr istep": ("current",),
    "eis impe impt": ("impedance", "window_log"),
    "ocp": ("ocp",),
    "be": ("be", "phase_stop", "operator_stop"),
    "ssf": ("ssf",),
    "hmv": ("hmv",),
    "psa": ("psa", "phase_stop"),
    "ecn": ("ecn",),
}
# A method change must still exercise real controller boundaries, current
# trips, interrupted reads, exit interlocks and refusal of altered ADC data.
PROTECTIONS = (
    "tests/desktop/test_sample_entry_ui.py",
    "tests/desktop/test_sample_boundary.py::test_rejected_samples_never_switch_target_or_reuse_previous_token",
    "tests/desktop/test_sample_sequence.py::test_abort_never_advances",
    "tests/desktop/test_sample_sequence.py::test_changed_adc_column_cannot_authorize_next_step",
    "tests/desktop/test_real_device_boundary.py",
    "tests/acquisition/test_device_gate.py",
    "tests/acquisition/test_trailer.py",
    "tests/desktop/test_check_scopes.py",
    "tests/desktop/test_method_dialogs.py",
)
SHARED = (
    "tests/desktop/test_sample_boundary.py",
    "tests/desktop/test_sample_route.py",
    "tests/desktop/test_sample_sequence.py",
    "tests/desktop/test_sample_quiet.py",
    "tests/desktop/test_sample_setup.py",
    "tests/desktop/test_sample_startup.py",
    "tests/desktop/test_sample_preparation.py",
    "tests/desktop/test_record_quality.py",
    "tests/desktop/test_live_readout.py",
    "tests/desktop/test_plan_status.py",
    "tests/desktop/test_device_sequence_ui.py",
    "tests/experiments/test_sample_plan.py",
    "tests/experiments/test_sample_preparation.py",
)


def sample_selection(methods=(), *, shared=False):
    """Select whole test modules, never a substring of a pytest name."""
    groups = {key: group for group in FAMILIES for key in group.split()}
    aliases = {"i-t": "it", "imp": "eis", "ocpt": "ocp"}
    selected = list(PROTECTIONS)
    if not methods and not shared:
        selected.extend(sample_tests())
        selected.extend(("tests/desktop/test_device_sequence.py", "tests/desktop/test_package.py"))
    if shared or not methods:
        selected.extend(SHARED)
    for raw in methods:
        key = raw.lower()
        key = aliases.get(key, key)
        if key not in groups:
            raise ValueError(f"没有已登记的方法专项 {raw}，请指定方法代码或执行完整样品回归")
        group = groups[key]
        selected.extend(f"tests/desktop/test_sample_{name}.py" for name in FAMILIES[group])
        # Keep the user workflow in scope without rerunning every other family.
        selected.extend(
            "tests/desktop/test_sample_workflow_matrix.py::test_sample_to_reopened_figure[" + member + "]"
            for member in group.split()
        )
    # Pytest can run the same test twice if both a module and a node are passed.
    unique = dict.fromkeys(selected)
    return tuple(p for p in unique if "::" not in p or p.split("::", 1)[0] not in unique)


def sample_options(jobs, *, small=False):
    """Only independent, offline pytest cases. Do not change any simulated clock."""
    if jobs is None:
        # Sample tests spend most of their time waiting for simulated replies.
        # Keep headroom for the workstation and for single-method investigations.
        cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        jobs = min(3 if small else 6, max(1, cpus - 1))
        if jobs > 1 and find_spec("xdist") is None:
            print("未安装 pytest-xdist，串行执行相同测试。", flush=True)
            jobs = 1
    elif jobs > 1 and find_spec("xdist") is None:
        raise ValueError("指定多进程需要 pytest-xdist，请核对开发依赖或使用 --jobs 1")
    common = ("-q", "--tb=short", "--durations=5")
    if jobs == 1:
        return common
    return (*common, "-n", str(jobs), "--dist=load", "--maxschedchunk=1", "--max-worker-restart=0")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--focus",
        choices=("sample", "sample-core", "we1"),
        help="Only affected tests. No USB, SSH, packaging or hardware access.",
    )
    parser.add_argument(
        "--methods",
        nargs="+",
        default=(),
        metavar="METHOD",
        help="Include method families and essential protections, e.g. --focus sample --methods CV LSV",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        choices=range(1, 9),
        metavar="1..8",
        help="Local workers for offline sample checks only. Use 1 to reproduce in one process.",
    )
    args = parser.parse_args(argv)
    if args.jobs is not None and args.focus not in ("sample", "sample-core"):
        parser.error("--jobs 仅配合 --focus sample 或 --focus sample-core 使用")
    if args.methods and args.focus not in ("sample", "sample-core"):
        parser.error("--methods 仅配合 --focus sample 或 --focus sample-core 使用")
    if args.focus in ("sample", "sample-core"):
        shared = args.focus == "sample-core"
        try:
            targets = sample_selection(args.methods, shared=shared)
            opts = sample_options(args.jobs, small=not shared and len(args.methods) == 1)
        except ValueError as exc:
            parser.error(str(exc))
        title = "共享驱动" if shared else "方法专项" if args.methods else "阶段回归"
        print("普通样品", title, *args.methods, f"· {len(targets)} 个测试目标", flush=True)
        node = shutil.which("node")
        if not node:
            raise SystemExit("普通样品窗口检查需要 Node.js，不能跳过")
        files = validate_resources()
        for script in files:
            if script.name in {
                "main.js",
                "tools.js",
                "instrument.js",
                "planning.js",
                "state.js",
                "step_table.js",
                "device_queue.js",
                "stream.js",
                "current_scales.js",
            }:
                subprocess.run([node, "--check", str(script)], cwd=ROOT, check=True)
        check("pytest", *opts, *targets)
        print(f"普通样品{title}通过，未使用真实设备")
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
