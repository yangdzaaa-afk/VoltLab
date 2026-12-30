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
            "3f7ff916ebeffef1de50573acc14b90025e0500840998f10becc7fa34899600c",
            "8278fa4df5bd9bd293442b4c5253b505460998b8726d9276d7b5332082f4c1b3",
        ),
        (
            "single-base",
            "9b3707d2abc328a8298d23476a52ab47e50af322580241f3ed6f63426414a75e",
            "dd4182922fe8cfaab1beec81e86040613b20edba7df8cf34d3ced83ee2d991c3",
        ),
        (
            "single-eis",
            "751af36736bc902e7cf47103f223b9ef79c7111a3a81d13db58b2798e2b6cc40",
            "01d7c9402fdb59db021e35d6a82e058a5239d7dda8508be3ace29da89471069f",
        ),
        (
            "single-tafel",
            "f53317795fe0bf418bd91aa791bd6614813550731bb791240d5bd7d9b4fe77b4",
            "93d90107a7e3f6f6cb36f30c7a59661eea6298d5b06532f6f391025a6e7c2487",
        ),
        (
            "single-cdl",
            "321324f3d4af0108f68a2557d908c423bda518a5dc27e5e871ffe8d714b24e42",
            "dc91b224c28f64404f2e8f59b7e4b97b916a31f8ccef0dbe1b43bd9d9a85e99c",
        ),
    ),
    "multicolumn": (
        (
            "multi-base",
            "89fcce162cfd6df58366a3ccf94910bf94d8c94956309702cebcd3dd90997bf5",
            "4f1c766a8f4df3a1e2b9f5aeaade18c21e55b7dcdd9f8981385af000d8cc63b0",
        ),
    ),
    "stage": (
        (
            "stage-it",
            "50d8451ee322f8cf0519a148a706134c615acd1209fd297c127240433fd10d79",
            "f4381da2c414207e465c0c88422267fc44fb45a4d890a64717896a2731045c9a",
        ),
    ),
    "pair": (
        (
            "pair-tafel",
            "174961c9a79889254c9d37b03872f161d2b9d6336442dd5e652208436b1f05a6",
            "37a259a206223185b8b60dd6d733ad695f7ec6a488f130f0425ffa76db6fcf29",
        ),
        (
            "pair-cdl",
            "ab8ee6109bb85022255505117c3279b4f1cef7a1b38619f148b9e46cb70e3ff4",
            "53d4e821a9c959d3f6e7fd2af09387df79b09e48d84160092806bd93ec5bbbec",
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
