"""Desktop file dialogs and progress for isolated multi-file conversion."""

from voltlab.desktop import dialogs
from voltlab.formats.text_export import Options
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


COMMANDS = {
    "convertPick": select,
    "convertPreview": convert,
    "convertBegin": convert,
    "convertStep": convert,
    "convertFinish": convert,
}
