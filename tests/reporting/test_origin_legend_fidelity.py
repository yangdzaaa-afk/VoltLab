"""Cloud legend order and transparent source placement; not native host evidence."""

import re

import numpy as np

from tools.verify.origin import multicolumn
from voltlab.reporting.origin import schema, sheets


def test_row_order_keeps_each_plot_link_and_ragged_columns():
    entries = [rf"\l({i}) %({i},@L)" for i in range(1, 10)]
    ordered = multicolumn.legend_rows(entries, 2)
    assert ordered == [entries[i - 1] for i in (1, 6, 2, 7, 3, 8, 4, 9, 5)]
    assert sorted(ordered) == sorted(entries)


def test_candidate_reorders_only_linked_legend_entries_not_plot_data_or_position(monkeypatch):
    original = multicolumn.candidate_book
    books = []

    def record(spec):
        reference = sheets.sheets(spec)
        candidate = original(spec)
        for sheet in reference:
            for i, (old, new) in enumerate(zip(reference[sheet], candidate[sheet], strict=True)):
                assert old[:3] == new[:3]
                if (sheet, i) == ("Text", 0):
                    assert old[3][:4] == new[3][:4]
                    assert sorted(old[3][4].splitlines()) == sorted(new[3][4].splitlines())
                else:
                    np.testing.assert_array_equal(old[3], new[3])
        books.append((reference, candidate))
        return candidate

    monkeypatch.setattr(multicolumn, "candidate_book", record)
    for count, position, expected in (
        (8, "upper left", [1, 5, 2, 6, 3, 7, 4, 8]),
        (15, "upper left", [1, 6, 11, 2, 7, 12, 3, 8, 13, 4, 9, 14, 5, 10, 15]),
        (8, None, [1, 5, 2, 6, 3, 7, 4, 8]),
    ):
        data, png = multicolumn.fixture(count, position=position, return_preview=True)
        assert png.startswith(b"\x89PNG")
        legend = data["Text"][0][3][4]
        assert list(map(int, re.findall(r"\\l\((\d+)\)", legend))) == expected
        assert list(map(int, re.findall(r"%\((\d+),@L\)", legend))) == expected
    fixed, best = books[0][1], books[2][1]
    start = schema.ROWS["legendLeft"] - 1
    assert not np.array_equal(
        fixed["View"][0][3][start : start + 4], best["View"][0][3][start : start + 4]
    )
    # Fixed and best retain the actual source-selected bounding box; the event
    # retains intentional transparent background and never forces a new position.
    event = multicolumn.event_source()
    assert "legend.background = 0;" in event
    assert "legend.left = min(" in event and "legend.top = min(" in event
