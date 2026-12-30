"""Data-only bridge to the local in-process Orglab server in a short-lived worker."""

import json
from pathlib import Path

import numpy as np

PROGID = "OrgLab1040.Application"
DESIGNATIONS = {"X": 3, "Y": 0, "N": 1, "T": 1}
EVENT_SHA256 = "5df45e6c435dbb240e063aa035c6136516361aeecf1ba190b4e515caeed4eed2"
TEMPLATE_HASH = "e0e1ee6637e69261794018e21e8d6156c448a04c048c906e2b9fe568f665066c"
TEMPLATE = Path(__file__).with_name("empty.opju")


def write(folder, sheets):
    columns = {}
    number = 0
    for name, sheet in sheets.items():
        columns[name] = []
        for title, comment, kind, values in sheet:
            text = values if kind == "T" else None
            columns[name].append([title, comment, kind, text])
            if text is None:
                with (folder / f"{number}.npy").open("xb") as fp:
                    np.save(fp, values, allow_pickle=False)
                number += 1
    with (folder / "columns.json").open("x", encoding="utf-8") as fp:
        json.dump(columns, fp, ensure_ascii=False, allow_nan=False)


def read(folder):
    with (folder / "columns.json").open(encoding="utf-8") as fp:
        columns = json.load(fp)
    number = 0
    for sheet in columns.values():
        for column in sheet:
            if column[2] != "T":
                column[3] = np.load(folder / f"{number}.npy", mmap_mode="r", allow_pickle=False)
                number += 1
    return columns
