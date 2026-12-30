"""Isolated, synthetic standalone OPJU package and public export smoke check.

No hardware discovery, serial port, Origin application, SDK or COM worker is
called. Source checks explicitly deny the Orglab route; frozen builds must
naturally deny it and load the approved assets from their own bundle.
"""

import hashlib
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def output_root(path):
    """Create a single explicit empty directory, never overwrite any contents."""
    path = Path(path).absolute()
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError("OPJU check output directory cannot be a link")
    if path.exists():
        if not path.is_dir() or any(path.iterdir()):
            raise ValueError("OPJU check requires a new or empty output directory")
    else:
        path.mkdir()
    return path.resolve(strict=True)


@contextmanager
def replace(obj, name, value):
    previous = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, previous)


@contextmanager
def environment(root):
    settings = {"LOCALAPPDATA": str(root / "profile"), "MPLCONFIGDIR": str(root / "mpl")}
    previous = {key: os.environ.get(key) for key in settings}
    os.environ.update(settings)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def call(api, command, payload=None):
    result = api.call(command, payload)
    require(result["ok"], f"{command}: {result.get('error', 'failed')}")
    return result["value"]


def trace(technique, kind, x, y, *, name, rate=None):
    import numpy as np

    from voltlab.data import TraceName

    title = TraceName(name)
    title.technique, title.scan = technique, rate
    title.metadata = {"来源": "合成封装核验", "技术": technique}
    return title, (kind, np.asarray(x, dtype=float), np.asarray(y, dtype=float), None)


def ordinary(count):
    import numpy as np

    items = []
    for i, n in enumerate((21, 35, 119, 237)[:count]):
        x = np.linspace(-0.42, 0.57, n)
        y = (np.sin(x * (2 + i)) + i / 4 - 0.012) * 1e-3
        item = trace("LSV", "E", x, y, name=("电催化 A µA", "样品 B Ω", "control C", "参比 D — β")[i])
        if i == 2:
            item[0].gap_indices = np.array([55], np.intp)
        items.append(item)
    return items, dict(mode="raw", basis="original", paper=dict(legend="on", legendPos="upper right"))


def related(mode):
    import numpy as np

    if mode == "tafel":
        items = [trace("LSV", "E", [-0.06, -0.12, -0.18], [-0.0005, -0.005, -0.05], name="LSV")]
        options = dict(mode="tafel", basis="original", area="0.5", low=-0.19, high=-0.05, eq=0)
    else:
        require(mode == "cap", "unexpected pair smoke mode")
        items = [
            trace(
                "CV",
                "E",
                [-0.1, 0.1, 0.2, 0.1, -0.1],
                np.array([1, 1, 0, -1, -1]) * rate * 1e-6,
                name=f"CV {rate}",
                rate=rate,
            )
            for rate in (20, 40, 60, 80, 100)
        ]
        options = dict(mode="cap", basis="original", target=0, area="0.5", cs=40)
    return items, options


def selected_export(root, name, items, options, command, kind):
    from voltlab.desktop import dialogs
    from voltlab.desktop.app import Api
    from voltlab.reporting.origin import runtime

    api = Api()
    api._add(items)
    path = root / (name + ".opju")
    plans = []
    encode = runtime.encode_prepared

    def checked(plan):
        require(plan.kind == kind, f"{name} did not select the requested standalone variant")
        plans.append(plan)
        return encode(plan)

    with (
        replace(dialogs, "select_destination", lambda _: path),
        replace(runtime, "encode_prepared", checked),
    ):
        call(api, command, {"ids": list(range(len(items))), "o": options})
    require(len(plans) == 1, "standalone writer was not called exactly once")
    return evidence(path, plans[0])


def evidence(path, plan):
    data = path.read_bytes()
    require(data.startswith(b"CPYUA "), "standalone export is not an OPJU project")
    # encode_prepared only returns after the backend has independently decoded
    # and checked every cell. These counts summarize that verified workbook.
    return {
        "name": path.name,
        "variant": plan.kind,
        "worksheets": len(plan.workbook),
        "verified_cells": sum(len(col[3]) for cols in plan.workbook.values() for col in cols),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def wait(api, condition):
    until = time.monotonic() + 20
    while time.monotonic() < until:
        info = call(api, "poll")
        require(not info["error"], info["error"])
        if condition(info):
            return info
        time.sleep(0.04)
    raise RuntimeError("Synthetic stage timed out")


def stage_export(root):
    import numpy as np

    from voltlab.acquisition.examples import demo
    from voltlab.acquisition.framing import HEADER, MAGIC
    from voltlab.desktop import dialogs
    from voltlab.desktop.app import Api
    from voltlab.reporting.origin import runtime
    from voltlab.workflow import sessions

    # The exact same file-follow entry point as the workbench, using only
    # deterministic synthetic bytes written to the designated check directory.
    raw = demo()
    at = len(MAGIC) + HEADER.size + HEADER.unpack_from(raw, len(MAGIC))[0] + 65
    growing = root / "synthetic-stage.vlrx"
    with growing.open("xb") as fp:
        fp.write(raw[:at])
    remainder = raw[at:]
    api = Api()
    try:
        with replace(dialogs, "open_file", lambda *_: growing):
            desc = call(api, "captureInspect", {"source": "file"})
        require(desc["origin"] == "synthetic", "non-synthetic capture refused")
        started = call(
            api,
            "captureStart",
            dict(
                token=desc["token"],
                seconds=0,
                channel=0,
                follow=True,
                options=dict(
                    ref=dict(kind="ag3", ph=9, temp=27),
                    basis="rhe",
                    currentSign="anodic",
                    area=0.25,
                    r=76,
                    cycle=2,
                    paper=dict(width="1.2"),
                ),
            ),
        )
        wait(api, lambda s: s["points"] == 28 and s["capture"]["waiting"])
        options = dict(started["options"], area=0.2, paper={"xmin": 0.01, "xmax": 0.5, "unit": "mA"})
        call(api, "configureLive", {"ids": started["ids"], "o": options})
        shown = wait(api, lambda s: s["points"] == 28 and s["capture"]["waiting"])
        require(shown["stageFigure"]["counts"] == [28], "wrong clicked frame")
        request = dict(record=started["record"], frame=shown["stageFigure"]["token"], format="opju")
        figure = api._stage_figures[-1]
        run, cut = api._session, len(remainder) // 3
        path = root / "stage-it.opju"
        plans = []
        encode = runtime.encode_prepared

        def pick(_):
            with growing.open("ab") as fp:
                fp.write(remainder[:cut])
            wait(api, lambda s: s["points"] > 28 and s["capture"]["waiting"])
            return path

        def checked(plan):
            require(plan.kind == "stage", "stage did not use its independent carrier")
            require(len(plan.workbook["Raw"][0][3]) == 28, "clicked frame changed during picker")
            plans.append(plan)
            with growing.open("ab") as fp:
                fp.write(remainder[cut:])
            wait(api, lambda s: s["state"] == "complete")
            return encode(plan)

        with replace(dialogs, "select_destination", pick), replace(runtime, "encode_prepared", checked):
            result = call(api, "exportStageFigure", request)
        require(result["counts"] == [28] and len(plans) == 1, "wrong persisted stage frame")
        require(call(api, "poll")["points"] == 1000, "synthetic recording did not complete")
        complete = sessions.load(run.path)[0][0][1]
        for a, b in zip(figure.items[0][1][1:3], complete[1:3], strict=True):
            np.testing.assert_array_equal(a, b[:28])
        return dict(evidence(path, plans[0]), clicked_points=28, final_record_points=1000)
    finally:
        if api._session is not None:
            api._session.close()


def run(root):
    import matplotlib

    matplotlib.use("Agg")
    from voltlab.reporting.origin import runtime, standalone_runtime

    frozen = bool(getattr(sys, "frozen", False))
    bundle = None
    if frozen:
        location = getattr(sys, "_MEIPASS", None)
        require(
            isinstance(location, (str, os.PathLike)) and Path(location).is_absolute(),
            "frozen check missing explicit bundle root",
        )
        bundle = Path(location).resolve(strict=True)
    module = Path(standalone_runtime.__file__).resolve()
    asset_dir = standalone_runtime.ASSET_DIR.resolve()
    if frozen:
        require(bundle is not None and bundle.is_dir(), "frozen check missing bundle root")
        require(
            module.is_relative_to(bundle.resolve()) and asset_dir.is_relative_to(bundle.resolve()),
            "standalone module/assets are not loaded from this bundle",
        )
        require(bool(runtime.unavailable()), "frozen build unexpectedly enabled the COM worker")
    require(
        all(not standalone_runtime.unavailable(kind) for kind in ("single", "stage", "pair")),
        "one or more approved carrier variants are missing",
    )

    def forbidden(*_args, **_kw):
        raise AssertionError("standalone smoke unexpectedly selected a COM worker")

    # Source mode explicitly simulates absence of the local SDK. In the real
    # frozen build the existing COM frozen gate naturally rejects that route.
    with replace(runtime, "_encode_workbook", forbidden):
        if frozen:
            files = cases(root)
        else:
            with replace(runtime, "unavailable", lambda: "standalone source smoke, no Orglab"):
                files = cases(root)
    loaded = [name for name in ("originpro", "pythoncom", "win32com") if name in sys.modules]
    require(not loaded, f"Unexpected imported COM modules: {loaded}")
    return dict(
        frozen=frozen,
        source_forced_no_com=not frozen,
        module=str(module),
        assets=str(asset_dir),
        bundle=str(bundle) if bundle else None,
        from_bundle=frozen,
        imported_com=loaded,
        files=files,
    )


def cases(root):
    files = []
    for count in (1, 4):
        items, options = ordinary(count)
        files.append(selected_export(root, f"lsv-{count}", items, options, "opju", "single"))
    for mode in ("tafel", "cap"):
        items, options = related(mode)
        files.append(selected_export(root, f"pair-{mode}", items, options, "exportRelatedOpju", "pair"))
    files.append(stage_export(root))
    return files


def check(path):
    """Return a process exit code; always retain a report for valid output roots."""
    try:
        root = output_root(path)
    except (OSError, ValueError):
        return 2
    try:
        with environment(root):
            result = dict(ok=True, **run(root))
    except Exception as error:
        result = dict(ok=False, error=f"{type(error).__name__}: {error}")
    with (root / "report.json").open("x", encoding="utf-8") as fp:
        json.dump(result, fp, ensure_ascii=False, indent=2)
    return int(not result["ok"])
