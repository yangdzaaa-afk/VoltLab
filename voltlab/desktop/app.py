"""Serial pywebview bridge. Keep one workspace and route actions to their owning modules."""

import threading

from voltlab.analysis.impedance import studio as eis_studio
from voltlab.analysis.quantitation import studio as quant_studio
from voltlab.analysis.simulation import studio as cv_studio
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import conversion, files, history, monitor, planning, plotting
from voltlab.reporting.paper import get_bounds
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import worklist
from voltlab.workflow.pipeline import prepare

lock = threading.Lock()


def _routes():
    result = {}
    for module in (conversion, files, history, monitor, planning, plotting):
        duplicates = result.keys() & module.COMMANDS.keys()
        if duplicates:
            raise RuntimeError(f"Duplicate desktop commands: {sorted(duplicates)}")
        result.update(module.COMMANDS)
    return result


COMMANDS = _routes()


class Api:
    def __init__(self):
        self._items = []
        self._batch = worklist.Workspace()
        self._examples = None
        self._session = None
        self._imported_macro = None
        self._eis = eis_studio.Workspace()
        self._cv = cv_studio.Workspace()
        self._chart = None
        self._editor = None
        self._watch = None
        self._conversion = None

    def _list(self):
        return [
            (name, d[0], len(d[1]), getattr(name, "scan", None), getattr(name, "technique", None))
            for name, d in self._items
        ]

    def _add(self, items):
        n = len(self._items)
        self._items.extend(items)
        return [self._list(), list(range(n, len(self._items)))]

    def call(self, cmd, p):
        with lock:
            try:
                return dict(ok=True, value=self._dispatch(cmd, p))
            except FileExistsError:
                return dict(ok=False, error="已有同名文件，请另取名称，原件已保留")
            except Exception as e:
                return dict(ok=False, error=str(e) or type(e).__name__)

    def _dispatch(self, cmd, p):
        action = COMMANDS.get(cmd)
        if action is not None:
            return action(self, cmd, p)
        if cmd.startswith("batch"):
            return self._batch.dispatch(cmd, p, self, prepare, get_bounds, dialogs.save_as)
        if cmd.startswith("quant"):
            return quant_studio.dispatch(cmd, p, self, frame, dialogs.save_as)
        if cmd.startswith("cv"):
            return self._cv.call(cmd, p, self, frame, dialogs.save_as, book)
        if cmd.startswith("eis"):
            return self._eis.call(cmd, p, self, frame, dialogs.save_as)
        raise ValueError("未知请求")
