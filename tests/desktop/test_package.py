"""Prevent resource omissions and accidental dependencies on developer tools."""
import ast
import os
from pathlib import Path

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
    assert set(assets) == {f"{p}{os.pathsep}{p.parent.relative_to(ROOT)}" for p in validate_resources()}
    assert "electrodesk.json" not in " ".join(assets)


def test_modules_do_not_depend_on_the_source_checkout():
    forbidden = {"tools", "tests", "pytest", "unicorn", "capstone", "pefile"}
    for path in (ROOT / "voltlab").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden, path
            elif isinstance(node, ast.Import):
                assert not any(alias.name.split(".")[0] in forbidden for alias in node.names), path
