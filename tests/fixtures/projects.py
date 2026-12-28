"""Synthetic projects used by both the workflow and desktop contract tests."""

import numpy as np

from voltlab.data import TraceName
from voltlab.experiments.methods import FIELDS, METHODS


def plan(method="cv"):
    return dict(
        version=2,
        name=method.upper() + " 01",
        tech=method,
        basis="rhe",
        ref=dict(kind="ags", ph="7.0", temp="25", offset=""),
        area="0.196",
        fields={key: str(FIELDS[key][1]) for key in METHODS[method][1]},
    )


def state(count=0):
    return dict(
        fileCount=count,
        selection=[0] if count else [],
        view="curve" if count else "wave",
        draft=plan(),
        drafts=[],
        queue=[],
        edit=-1,
        detail="full",
        linked=None,
        limit=100,
        filter="",
        options=dict(mode="raw", basis="raw", currentSign="record"),
        styles=dict(wave={}, curve={}),
        models=dict(circuit=None, cvmodel=None, quant=None),
        recipes=[],
        annotations=[],
        manual=[],
    )


def sample(size=100):
    x = np.linspace(0, 1, size)
    a = TraceName("样品 01.bin")
    a.scan = 50.0
    a.technique = "CV"
    a.source = {"原始序号": np.arange(size), "重复时间 / s": np.floor(x * 5)}
    a.metadata = {"通道": "差值", "溢出点数": 0, "采集": {"档位": 3}}
    b = TraceName("样品 01.bin")
    b.technique = "IMP"
    b.metadata = {"频率单位": "Hz"}
    return [
        (a, ("E", x, np.sin(6 * x) * 1e-4, None)),
        (b, ("Z", x + 5, 20 * x, np.geomspace(1e4, 0.1, size))),
    ]
