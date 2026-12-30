"""Create an empty, auditable OPJU template. Requires a private Origin instance."""

import argparse
import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from voltlab.reporting.origin.sheets import SHEETS

SCRIPT = Path(__file__).with_name("ProjectEvents.ogs")
ATTACH = """#include <Origin.h>
int voltlab_attach(string filename) {
    Project.RemoveAttachedFile("ProjectEvents.ogs");
    return Project.AttachFile(filename);
}
"""


def private_session():
    """Use the host's PID-verified, hidden session guard. Never attach to existing windows."""
    scripts = Path.home() / ".codex/skills/scientific-ppt-illustration/scripts"
    if not (scripts / "origin_session.py").is_file():
        raise RuntimeError("需要本机科研绘图技能的 Origin 私有会话保护工具")
    sys.path.insert(0, str(scripts))
    from origin_session import origin_session

    return origin_session()


def _create(op, folder, *, sheet_names=SHEETS, event_source=SCRIPT):
    op.new()
    book = op.new_book()
    book.name = "VoltLab"
    book.lname = "VoltLab"
    book[0].name = sheet_names[0]
    for name in sheet_names[1:]:
        book.add_sheet(name, active=False)
    assert [sheet.name for sheet in book] == list(sheet_names)
    assert book.name == "VoltLab"
    helper = folder / "attach.c"
    helper.write_text(ATTACH, encoding="ascii")
    event = folder / "ProjectEvents.ogs"
    event.write_text(event_source.read_text(encoding="ascii"), encoding="ascii")
    op.set_lt_str("voltlabAttachSource", str(helper))
    op.set_lt_str("voltlabEventPath", str(event))
    assert op.lt_float('run.LoadOC("%(voltlabAttachSource$)",16)') == 0
    assert op.lt_float("voltlab_attach(voltlabEventPath$)") == 1
    op.lt_exec("del -v voltlabAttachSource$;del -v voltlabEventPath$;")
    assert op.save(str(folder / "empty.opju"))


def create(path):
    if path.suffix.lower() != ".opju" or path.exists():
        raise ValueError("请指定未使用的 .opju 模板路径")
    with TemporaryDirectory(prefix="voltlab-origin-template-") as temp:
        folder = Path(temp)
        with private_session() as op:
            _create(op, folder)
        data = (folder / "empty.opju").read_bytes()
        if not data.startswith(b"CPYUA "):
            raise ValueError("模板文件头异常")
        with path.open("xb") as handle:
            handle.write(data)
        print(len(data), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-host", required=True, action="store_true")
    parser.add_argument("destination", type=Path)
    create(parser.parse_args().destination)
