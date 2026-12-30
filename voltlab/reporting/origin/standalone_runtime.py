"""Exact, approved-carrier OPJU backend; never imports or invokes Origin."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import standalone_catalog as codec
from . import standalone_shape as shape

ASSET_DIR = Path(__file__).with_name("standalone_assets")
# Entries are admitted here only after independent native graph/worksheet
# acceptance of output generated without Origin or an SDK. This is separate
# from the candidate manifest generator.
APPROVED = {
    "single": (
        (
            "single-lsv-4",
            "67321565fbe2f84ddd77deeeb4a0a27aab3e0c60c9d77f9d37e1606819aef95d",
            "1471eff94586f4881a58c9ad1cfec9f6fd7d86d05464c3dc9d772fcbc52388b8",
        ),
        (
            "single-base",
            "820abccbff4ffb34f8c2b086ecd110ccf43132762681b955acd0e2dc28a4a08a",
            "4d6955879a804bbb14c50479334bbe443afbca65fe8ce8103e55072cd3dd1b99",
        ),
        (
            "single-eis",
            "3636177c3f170769305fc3f816200a6e300c2cb5f9de9508f38254e784fdbfb7",
            "70f9b73aeed69a7bdda85b90789f8faa1317d7f05e5b6a9628e6d0258a407ef1",
        ),
        (
            "single-tafel",
            "27b972f43f12e32502663981d07e736100c7de48c7930bebf1d4c85c4aa71f08",
            "521a26babe0b326a8bd6bf42a05ac75066f8bc7404c08513c5832e2c770cd66a",
        ),
        (
            "single-cdl",
            "de21fe758ebbab486700f883be8778776d314c6735090e1501f5277a72c4e02d",
            "eeeeb71959c7b4ece236fd1faaaffcd0ea2a756b9a5aca2c5b02b2cfd727c669",
        ),
    ),
    "multicolumn": (
        (
            "multi-base",
            "621478a9e07de3498bae86e2145dd89cd2fbb8d15308f1bac05f902663c2a501",
            "91534e210fea87598435bea4623a813ab9eea81ee1a9d925db16fef9880825cf",
        ),
    ),
    "stage": (
        (
            "stage-it",
            "b958dde9b961a08a668f2ca03c9e49a8dda00f6f2bc3a83da62618188ddd8a68",
            "7575962399b4b99ae6a41caec7b5c9e4082ac9fbc85124c87349d70a34b188a8",
        ),
    ),
    "pair": (
        (
            "pair-tafel",
            "1ad4b7cafe002e1399a7da087d94ff6addeed179a940f30822e78e268c4f5d34",
            "733bc92551f4b8294585d7b7b7dd6440642be8d799c183125eed8a0c3cd1b606",
        ),
        (
            "pair-cdl",
            "d9dd76317ab744bd40ea3e56dde01c1611fca266bc71e460b3b7deb2c01fd3d5",
            "77a4d13ffb68a82eb56b2dda06b764e473e4271479451b1d91b7d210593de5b4",
        ),
    ),
}


# Only these event families have dynamic column creation/cropping evidence.
# The selected carrier supplies the event; donors supply typed column headers.
DYNAMIC = {
    "single": ("single-base", ("single-lsv-4", "single-eis", "single-cdl")),
    "multicolumn": ("multi-base", ("single-lsv-4", "single-eis", "single-cdl")),
    "stage": ("single-base", ("single-lsv-4", "single-eis", "single-cdl", "stage-it")),
    "pair": ("pair-tafel", ("pair-tafel", "pair-cdl")),
}


def _read_checked(path, expected, limit):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > limit:
        raise ValueError("独立 OPJU 载体或校验清单缺失")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("独立 OPJU 载体或清单校验失败")
    return data


def _entry(record):
    name, manifest_sha, carrier_sha = record
    manifest = json.loads(_read_checked(ASSET_DIR / f"{name}.manifest.json", manifest_sha, 65536))
    if manifest.get("sha256") != carrier_sha:
        raise ValueError("独立 OPJU 载体清单不一致")
    raw = _read_checked(ASSET_DIR / f"{name}.opju", carrier_sha, codec.MAX_FILE_SIZE)
    build, _ = codec.layout(raw, manifest["schema"])
    if build != manifest.get("container_build") or len(raw) != manifest.get("file_bytes"):
        raise ValueError("独立 OPJU 载体结构不一致")
    return raw, manifest


def unavailable(kind: str) -> str:
    """Global capability only; exact workbook support is checked by validate."""
    if kind not in APPROVED:
        return "未知的独立 OPJU 导出类型"
    for record in APPROVED[kind]:
        try:
            _entry(record)
            return ""
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return "当前导出类型没有已实机验收的独立 OPJU 载体"


def _select(workbook, kind):
    try:
        schema = codec.schema_of(workbook)
        shape.target_schema(workbook, kind)
    except (ValueError, TypeError, IndexError, KeyError, OverflowError) as error:
        raise ValueError(f"独立 OPJU 工作簿验证失败：{error}") from error
    matched = []
    for record in APPROVED.get(kind, ()):
        try:
            raw, manifest = _entry(record)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if manifest["schema"] == schema:
            matched.append((raw, manifest))
    if len(matched) > 1:
        raise ValueError("该结构存在多个独立 OPJU 载体，拒绝不确定的选择")
    if matched:
        raw, manifest = matched[0]
        return raw, manifest, None
    dynamic = DYNAMIC.get(kind)
    if dynamic:
        # Every typed donor is pinned even when used only for its column metadata.
        registry = {item[0]: item for entries in APPROVED.values() for item in entries}
        source_name, donor_names = dynamic
        try:
            raw, manifest = _entry(registry[source_name])
            donors = [_entry(registry[name]) for name in donor_names]
            shape.validate_dynamic(raw, donors, manifest, workbook, family=kind)
            return raw, manifest, donors
        except (OSError, ValueError, TypeError, IndexError, KeyError, OverflowError) as error:
            raise ValueError(
                f"该结构没有已验证的独立 OPJU 载体：{error}；请保留 VLT 或使用其他已支持的格式"
            ) from error
    raise ValueError("该工作簿结构没有已验收的独立 OPJU 载体，请使用已安装的兼容 Origin 导出或其他格式")


def validate(workbook: dict, kind: str) -> None:
    """Check complete values, exact/finitely proven schema and pinned carrier bytes."""
    _select(workbook, kind)


def encode(workbook: dict, kind: str) -> bytes:
    """Recheck preflight, encode in memory and independently decode all output."""
    raw, manifest, donors = _select(workbook, kind)
    try:
        if donors is not None:
            return shape.encode_dynamic(raw, donors, manifest, workbook, family=kind)
        return codec.encode(raw, manifest, workbook)
    except (ValueError, TypeError, IndexError, KeyError, OverflowError) as error:
        raise ValueError(f"独立 OPJU 生成或回读校验失败：{error}") from error
