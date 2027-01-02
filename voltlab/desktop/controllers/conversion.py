"""Desktop file dialogs and progress for isolated multi-file conversion."""

from voltlab.desktop import dialogs
from voltlab.formats import vendor_direct, vendor_imp_template
from voltlab.formats.text_export import Options
from voltlab.formats.vendor_cv import checked
from voltlab.formats.vendor_cv_template import MAX_TEMPLATE, encode, fingerprint, selected_native
from voltlab.workflow.conversion import Batch


def select(api, _command, _payload):
    if api._conversion and api._conversion.active:
        raise ValueError("请先完成当前批次")
    files = dialogs.open_files(("CHI (*.bin)",), multiple=True)
    if not files:
        return None
    api._conversion = Batch(files)
    return [s.path.name for s in api._conversion.sources]


def convert(api, command, payload):
    batch = api._conversion
    if batch is None:
        raise ValueError("请先选择 BIN 文件")
    if command == "convertPreview":
        return batch.preview(payload["index"], Options(**payload["options"]))
    if command == "convertBegin":
        options = Options(**payload)
        parent = dialogs.folder()
        return batch.begin(parent, options) if parent else None
    if command == "convertStep":
        return batch.step()
    try:
        return batch.finish()
    finally:
        api._conversion = None


def export_chi(api, command, payload):
    """Use exactly one selected raw trace, never a provisional/live or plotted view."""
    if api._capture.pending:
        raise ValueError("请先完成采集并选中完整记录，再进行 CHI TXT 交换")
    ids = (payload or {}).get("ids")
    if (
        type(ids) is not list
        or len(ids) != 1
        or type(ids[0]) is not int
        or not 0 <= ids[0] < len(api._items)
    ):
        raise ValueError("请只选中一条完整的原始 CV、LSV、i–t 或 IMP")
    item = api._items[ids[0]]
    method = getattr(item[0], "technique", None)
    info = getattr(item[0], "metadata", None) or {}
    if method in vendor_direct.FIELDS and info.get("格式") == "VoltLab 样品 USB":
        raise ValueError(
            "这条记录来自 VoltLab 采集，尚无可核对的原厂文件头。请保存 VLT 或用原始数据表导出含条件 CSV。"
        )
    original = vendor_direct.checked_original(item)
    if original is not None:
        source = original
        warning = source.warning
    elif method == "IMP":
        source = vendor_imp_template.checked(item)
        warning = source.warning + " 仅已核对 60 点 Imp FT 布局，须提供同一原厂配套模板。"
    elif method in ("LSV", "i-t"):
        raise ValueError(
            "请重新导入完整的原厂固定量程单通道 BIN 或 TXT。缺少原始来源、扫描条件或含额外处理的记录不能直接交换，可用原始数据表导出 CSV。"
        )
    else:
        source = checked(item)
        if not selected_native(item[0]):
            raise ValueError("所选 CV 未记录已知 CHI 原厂来源，不能从模板复制实验来源与型号")
        warning = (
            source.warning + " 需要已存在且同一实验时间、扫描条件及逐点电位完全匹配的原厂 CV TXT 模板。"
        )
    token = fingerprint(item, source)
    if command == "chiExportPreview":
        return dict(
            name=str(item[0]),
            points=len(source.x),
            method=method,
            token=token,
            direct=original is not None,
            conditions=original.header.split("\r\n\r\n")[1] if original else "",
            warning=warning + " 本接口只写 TXT，不直接写 BIN。",
        )
    if payload.get("token") != token:
        raise ValueError("数据选择或原始记录已变化，请重新确认")
    if original is not None:
        return dialogs.save_as(f"VoltLab-CHI-{method}.txt", vendor_direct.encode(original))
    template = dialogs.open_file(f"CHI {method} 原厂 TXT 模板 (*.txt)")
    if template is None:
        return None
    if template.suffix.lower() != ".txt":
        raise ValueError("请选择原厂 TXT 模板")
    with template.open("rb") as stream:
        raw = stream.read(MAX_TEMPLATE + 1)
    writer = vendor_imp_template.encode if method == "IMP" else encode
    data, _ = writer(item, raw, template.name)
    return dialogs.save_as(f"VoltLab-CHI-{method}.txt", data)


COMMANDS = {
    "chiExportPreview": export_chi,
    "chiExport": export_chi,
    "convertPick": select,
    "convertPreview": convert,
    "convertBegin": convert,
    "convertStep": convert,
    "convertFinish": convert,
}
