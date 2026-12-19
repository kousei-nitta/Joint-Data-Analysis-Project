"""Opening CSV in spreadsheet software must not evaluate user-entered formulas."""

import csv
from io import StringIO

import pandas as pd

from price_viewer.exports import spreadsheet_safe_csv


def test_csv_formula_like_text_is_neutralized_without_changing_numeric_values():
    frame = pd.DataFrame(
        {
            "note": ["=SUM(1,2)", " +1+1", "\tdata", "@formula", "正常備考", "＝1+1"],
            "price_change": [-10, -20, -30, 40, 50, -60],
        }
    )
    original = frame.copy()
    rows = list(csv.DictReader(StringIO(spreadsheet_safe_csv(frame))))
    assert [row["note"] for row in rows] == [
        "'=SUM(1,2)",
        "' +1+1",
        "'\tdata",
        "'@formula",
        "正常備考",
        "'＝1+1",
    ]
    assert [row["price_change"] for row in rows] == ["-10", "-20", "-30", "40", "50", "-60"]
    pd.testing.assert_frame_equal(frame, original)
