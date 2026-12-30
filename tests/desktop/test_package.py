"""Prevent resource omissions and accidental dependencies on developer tools."""

import ast
import graphlib
import os
import subprocess
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

from tools.build_windows import command
from voltlab.desktop.assets import index_path, validate_resources

ROOT = Path(__file__).resolve().parents[2]


def test_interface_tree():
    root = index_path().parent
    expected = {p for p in root.rglob("*") if p.suffix in (".html", ".css", ".js")}
    assert set(validate_resources()) == expected


def test_build_includes_each_asset_at_the_same_relative_location(tmp_path):
    args = command(tmp_path, portable=True)
    assets = [args[i + 1] for i, arg in enumerate(args) if arg == "--add-data"]
    origin_root = ROOT / "voltlab" / "reporting" / "origin"
    native_template = origin_root / "empty.opju"
    standalone_assets = {
        p
        for p in (origin_root / "standalone_assets").glob("*")
        if p.is_file()
        and not p.is_symlink()
        and (p.suffix == ".opju" or p.name.endswith(".manifest.json"))
    }
    required = [*validate_resources(), native_template, *standalone_assets]
    assert set(assets) == {f"{p}{os.pathsep}{p.parent.relative_to(ROOT)}" for p in required}
    if (origin_root / "standalone_runtime.py").is_file():
        hidden = [args[i + 1] for i, flag in enumerate(args) if flag == "--hidden-import"]
        assert "voltlab.reporting.origin.standalone_runtime" in hidden
    assert "electrodesk.json" not in " ".join(assets)


# Each layer may use its siblings and the layers listed before it. Device parsing and
# analysis can both use data, but neither should need the other to import.
LAYERS = (
    {"data"},
    {"acquisition", "analysis"},
    {"formats"},
    {"experiments"},
    {"workflow"},
    {"reporting"},
    {"desktop"},
    {"__main__"},
)
RANK = {name: i for i, layer in enumerate(LAYERS) for name in layer}


def module_imports(path, modules):
    """Track imports in function bodies as well as at module load time."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = ".".join(path.parent.relative_to(ROOT).parts)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            for a in node.names:
                candidate = base + "." + a.name
                yield candidate if candidate in modules else base


@pytest.fixture(scope="module")
def imports():
    paths = {
        ".".join(p.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"): p
        for p in (ROOT / "voltlab").rglob("*.py")
    }
    return {mod: set(module_imports(p, paths)) for mod, p in paths.items()}


def test_modules_do_not_depend_on_the_source_checkout(imports):
    forbidden = {"tools", "tests", "pytest", "unicorn", "capstone", "pefile"}
    for mod, deps in imports.items():
        for dep in deps:
            assert dep.partition(".")[0] not in forbidden, (mod, dep)


def test_no_window_dependencies_below_desktop_layer(imports):
    for mod, deps in imports.items():
        layer = mod.partition(".")[2].partition(".")[0]
        if layer not in ("desktop", "__main__"):
            for dep in deps:
                assert not (dep + ".").startswith(("webview.", "voltlab.desktop.")), (mod, dep)
        if layer not in ("desktop", "__main__", "reporting"):
            for dep in deps:
                assert dep.partition(".")[0] not in {"openpyxl", "matplotlib", "matplotlib_style"}, (
                    mod,
                    dep,
                )


def test_layer_order_and_no_module_cycles(imports):
    graph = {}
    for mod, deps in imports.items():
        graph[mod] = set()
        origin = mod.partition(".")[2].partition(".")[0]
        for dep in deps:
            if not dep.startswith("voltlab."):
                continue
            assert dep in imports, (mod, "unknown module", dep)
            dest = dep.split(".")[1]
            assert dest == origin or RANK[dest] < RANK[origin], (mod, "imports", dep)
            graph[mod].add(dep)
    # CycleError includes the complete import path, e.g. A -> B -> C -> A.
    graphlib.TopologicalSorter(graph).prepare()


def test_headless_analysis_does_not_load_gui_or_reports():
    code = """
import importlib, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import voltlab.analysis
for module in pkgutil.walk_packages(voltlab.analysis.__path__, "voltlab.analysis."):
    importlib.import_module(module.name)
for name in ("webview", "matplotlib", "openpyxl", "voltlab.desktop", "voltlab.reporting"):
    if name in sys.modules:
        raise RuntimeError("analysis loaded " + name)
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", code, str(ROOT)], check=True, timeout=60)
