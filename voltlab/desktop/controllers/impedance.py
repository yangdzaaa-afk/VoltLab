"""Window commands and cancellable jobs for impedance."""

from voltlab.analysis.impedance import model as impedance
from voltlab.analysis.impedance.layout import position
from voltlab.analysis.impedance.results import evaluate, generate, simulate, solve
from voltlab.desktop import dialogs
from voltlab.desktop.fitting import FitJob
from voltlab.formats import imp_file
from voltlab.reporting.preview import frame


class Workspace:
    def __init__(self):
        self.job = None

    def stop(self):
        if self.job:
            self.job.cancel.set()

    def call(self, cmd, p, api):
        if cmd == "eisCatalog":
            return impedance.catalog()
        if cmd == "eisLayout":
            return position(p["model"], p.get("mode"), p.get("direction"))
        if cmd == "eisSave":
            model = p["model"]
            if p.get("format") == "imp":
                return dialogs.save_as("Circuit.imp", imp_file.pack(model))
            return dialogs.save_as("Circuit.json", imp_file.dump(model))
        if cmd == "eisPoll":
            if self.job is None:
                raise ValueError("没有启动拟合")
            return self.job.status(bool(p and p.get("stop")))
        if cmd == "eisGenerate":
            return api._add([simulate(p["model"], p["grid"])])
        if cmd == "eisValidate":
            return impedance.Circuit(p["model"]).model
        index = p.get("id")
        if index is not None:
            index = impedance.integer(index, "数据编号", 0, len(api._items) - 1)
            item = api._items[index]
        if cmd == "eisPreview":
            o = p["circuit"]
            if index is None:
                result = generate(o["model"], p["grid"], o.get("view"))
            else:
                result = evaluate([item], o)
            return frame(
                result,
                dict(
                    paper={
                        "layout": "single",
                        "legend": "auto" if o.get("view") in ("residual", "relative") else "off",
                    }
                ),
            )
        if index is None:
            raise ValueError("请选择一条阻抗谱")
        if cmd == "eisEstimate":
            return impedance.estimate(item, p["preset"])
        if cmd == "eisStart":
            if self.job and self.job.thread.is_alive():
                raise ValueError("有拟合尚未结束")
            self.job = FitJob(solve, item, p["circuit"])
            return True
        raise ValueError("未知阻抗操作")


def dispatch(api, cmd, p):
    return api._eis.call(cmd, p, api)


COMMANDS = dict.fromkeys(
    (
        "eisCatalog",
        "eisLayout",
        "eisSave",
        "eisPoll",
        "eisGenerate",
        "eisValidate",
        "eisPreview",
        "eisEstimate",
        "eisStart",
    ),
    dispatch,
)
