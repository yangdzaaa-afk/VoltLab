"""Window commands and cancellable jobs for simulation."""

import json

from voltlab.analysis.processing import derive
from voltlab.analysis.simulation import fit as cv_fit
from voltlab.analysis.simulation.chemistry import PRESETS, Network, mechanism, preset, validate
from voltlab.analysis.simulation.results import describe, evaluate, graph, prepare_data, trace
from voltlab.desktop import dialogs
from voltlab.desktop.fitting import FitJob
from voltlab.formats import cv_file
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book


class Workspace:
    def __init__(self):
        self.job = None
        self.result = None
        self.shift = 0.0

    def stop(self):
        if self.job:
            self.job.cancel.set()

    def run(self, options, data, fit, notify, cancel):
        output = evaluate(options, data, fit=fit, notify=notify, cancel=cancel)
        if not cancel.is_set():
            self.result = output
        return describe(output)

    @staticmethod
    def items(p, api):
        ids = p.get("ids", [])
        if not isinstance(ids, list) or any(type(j) != int or j < 0 or j >= len(api._items) for j in ids):
            raise ValueError("请重新选择曲线")
        items = [api._items[j] for j in ids]
        if items and p.get("recipe"):
            items = derive(items, p)
        return items

    def call(self, cmd, p, api):
        if cmd == "cvCatalog":
            return list(PRESETS)
        if cmd == "cvPreset":
            return preset(p["key"], p["system"])
        if cmd == "cvParse":
            return mechanism(p["text"], p["system"])
        if cmd == "cvRestore":
            items = self.items(p, api)
            text = (
                (getattr(items[0][0], "metadata", None) or {}).get("模拟设置")
                if len(items) == 1
                else None
            )
            return validate(json.loads(text)) if text else None
        if cmd == "cvSave":
            cfg = p["settings"]
            if p.get("format") == "sim":
                return dialogs.save_as("Mechanism.sim", cv_file.pack(cfg))
            return dialogs.save_as("Mechanism.json", cv_file.dump(cfg))
        if cmd == "cvInspect":
            cfg = validate(p["settings"])
            net = Network(cfg)
            return dict(
                settings=cfg,
                parameters=cv_fit.variables(cfg),
                derived=net.derived,
                equilibrium=net.at_equilibrium(cfg["init"]).tolist() if p.get("equilibrium") else None,
            )
        if cmd == "cvSuggest":
            shift, data = prepare_data(self.items(p, api), p)
            if not data:
                raise ValueError("请先选择曲线")
            suggestion = cv_fit.estimate(data)
            if not suggestion:
                raise ValueError("找不到两侧独立峰，请手动指定拟合范围")
            return suggestion
        if cmd == "cvStart":
            if self.job and self.job.thread.is_alive():
                raise ValueError("已有计算正在进行")
            shift, data = prepare_data(self.items(p, api), p)
            self.shift = shift
            self.result = None
            self.job = FitJob(self.run, p, data, bool(p.get("fit")))
            return True
        if cmd == "cvPoll":
            if not self.job:
                raise ValueError("没有启动模拟")
            return self.job.status(bool(p and p.get("stop")))
        if self.result is None:
            raise ValueError("请先计算")
        if cmd == "cvGraph":
            return frame(graph(self.result, p, self.shift), dict(paper=p.get("paper", {})))
        if cmd == "cvAdd":
            if self.result["source"]:
                raise ValueError("拟合请应用至分析，独立模拟才能作为新曲线")
            return api._add([trace(self.result["records"][0])])
        if cmd == "cvExport":
            out = graph(self.result, p, self.shift)
            options = dict(mode="cvmodel", cvmodel=self.result["settings"], shift=self.shift)
            ext = p["format"]
            if ext == "xlsx":
                return dialogs.save_as("CV.xlsx", book(out, [], options))
            if ext in ("png", "pdf", "svg"):
                return dialogs.save_as("CV." + ext, chart(out, ext, p.get("paper", {})))
        raise ValueError("未知的 CV 模拟操作")


def dispatch(api, cmd, p):
    return api._cv.call(cmd, p, api)


COMMANDS = dict.fromkeys(
    (
        "cvCatalog",
        "cvPreset",
        "cvParse",
        "cvRestore",
        "cvSave",
        "cvInspect",
        "cvSuggest",
        "cvStart",
        "cvPoll",
        "cvGraph",
        "cvAdd",
        "cvExport",
    ),
    dispatch,
)
