"""Run with:  python tests/test_ui_logic.py"""
import os
import sys
import warnings

warnings.simplefilter("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd

from agent import ui_logic as ui


def test_context_from_editor():
    df = pd.DataFrame({"age": [1], "id": [1], "note": ["x"]})
    t = ui.empty_context_table(df)
    assert list(t["column"]) == ["age", "id", "note"]
    t.loc[0, ["min", "max"]] = [0, 120]
    t.loc[1, "unique"] = True
    t.loc[0, "description"] = "  years  "
    ctx = ui.context_from_editor(t)
    assert ctx == {"age": {"description": "years", "min": 0.0, "max": 120.0}, "id": {"unique": True}}, ctx
    assert ui.context_from_editor(ui.empty_context_table(df)) == {}


def test_display_safe_handles_mixed_columns():
    df = pd.DataFrame({"mixed": pd.Series([1, "a", None, 2.5], dtype=object), "n": [1, 2, 3, 4]})
    out = ui.display_safe(df)
    assert out["mixed"].map(lambda v: v is None or isinstance(v, str) or pd.isna(v)).all()
    assert out["n"].tolist() == [1, 2, 3, 4]
    try:                      # Streamlit sends tables as Arrow; check ours converts (only if pyarrow is installed)
        import pyarrow as pa
    except ImportError:
        return
    pa.Table.from_pandas(out)


def test_overview_helpers():
    df = pd.DataFrame({"a": [1, np.nan, 3, 4], "b": ["x", "x", None, None]})
    o = ui.column_overview(df)
    assert o.loc[o.column == "a", "missing"].item() == 1
    assert o.loc[o.column == "b", "missing %"].item() == 50.0
    assert ui.missing_percent(df)["b"] == 50.0
    assert ui.column_overview(df.iloc[0:0]).shape[0] == 2      # empty table must not crash


def test_results_table():
    t = ui.results_table([{"step": 1, "label": "x", "action": "y", "rows_affected": 2, "resolved": True, "examples": ""},
                          {"step": 2, "label": "x", "action": "keep", "rows_affected": 0, "resolved": None, "examples": ""}])
    assert t["resolved"].tolist() == ["yes", "n/a"]


def _issue(kind="out_of_range", cols=("age",), rows=(3, 7)):
    from agent.models import Issue
    return Issue(kind, list(cols), "high", rows=list(rows))


def test_file_row_and_location_text():
    meta = {"header_row": 0}
    assert ui.file_row(0, meta) == 2 and ui.file_row(5, {"header_row": 3}) == 10
    cols = ["id", "name", "age"]
    txt = ui.describe_location(_issue(), cols, meta)
    assert "age (column C)" in txt and "5, 9" in txt, txt
    many = ui.describe_location(_issue(rows=range(30)), cols, meta, max_rows=5)
    assert "and 25 more" in many
    assert "whole column" in ui.describe_location(_issue(rows=()), cols, meta)
    assert ui.describe_location(_issue("sheet_structure", cols=(), rows=()), cols, meta) == ""


def test_location_table_and_edit_detection():
    df = pd.DataFrame({"customer_id": ["C1", "C2", "C3", "C4"], "age": [20.0, 250.0, 31.0, -3.0], "city": list("abcd")})
    meta = {"header_row": 0}
    issue = _issue(rows=(1, 3))
    t = ui.location_table(issue, df, meta)
    assert list(t.columns) == ["file_row", "customer_id", "age"], list(t.columns)   # context column added
    assert t["file_row"].tolist() == [3, 5]
    assert ui.editable_columns(issue, df) == ["age"]
    assert ui.editable_columns(_issue("duplicate_rows", cols=()), df) == []

    edited = t.copy()
    edited.loc[1, "age"] = 25.0
    edited.loc[3, "age"] = np.nan                    # clearing a cell
    edits = ui.edits_from_editor(t, edited, ["age"])
    assert edits == {(1, "age"): 25.0, (3, "age"): None}, edits
    assert ui.edits_from_editor(t, t.copy(), ["age"]) == {}          # nothing typed = no edits
    edited2 = t.copy()
    edited2.loc[1, "customer_id"] = "HACK"
    assert ui.edits_from_editor(t, edited2, ["age"]) == {}           # read-only columns are ignored


def test_duplicate_rows_table_shows_which_row_is_repeated():
    from agent.models import Issue
    df = pd.DataFrame({"id": [1, 2, 3, 2], "v": list("abcb")})
    issue = Issue("duplicate_rows", [], "high", rows=[3], meta={"duplicate_of": {3: 1}})
    t = ui.location_table(issue, df, {"header_row": 0})
    assert list(t.columns)[:2] == ["file_row", "repeats_file_row"]
    assert t.iloc[0]["file_row"] == 5 and t.iloc[0]["repeats_file_row"] == 3
    conflict = Issue("key_duplicates", ["id"], "high", rows=[3, 0, 1])
    order = ui.location_table(conflict, df, {"header_row": 0})["id"].tolist()
    assert order == sorted(order), "rows with the same ID must sit next to each other"


def test_preview_and_quality_helpers():
    assert ui.preview_text({"cells_changed": 5, "rows_removed": 0, "columns_removed": []}) == "This will change **5** cell(s)."
    assert "remove **2** row(s)" in ui.preview_text({"cells_changed": 0, "rows_removed": 2, "columns_removed": []})
    assert "not change" in ui.preview_text({"cells_changed": 0, "rows_removed": 0, "columns_removed": []})
    assert "Could not" in ui.preview_text({"error": "boom"})
    p = {"examples": [{"row": 4, "column": "age", "before": 250.0, "after": float("nan")}], "removed_rows": []}
    t = ui.preview_table(p, {"header_row": 0})
    assert t.iloc[0].tolist() == [6, "age", "250.0", "(empty)"]
    removed = ui.preview_table({"examples": [], "removed_rows": [7]}, {"header_row": 0})
    assert removed.iloc[0]["after"] == "removed"
    q = {"completeness": 90, "uniqueness": 100, "consistency": 80, "validity": 95, "overall": 91}
    frame = ui.quality_chart_frame(q, {**q, "consistency": 100})
    assert list(frame.index) == ["Completeness", "Uniqueness", "Consistency", "Validity"] and frame.loc["Consistency", "After"] == 100
    a = pd.DataFrame({"x": [1, None], "y": [None, None]})
    assert ui.missing_compare_frame(a, a[["x"]]).loc["y", "After"] == 0.0      # a dropped column counts as 0% missing


def test_problem_map_colours_cells_by_severity():
    from agent.models import Issue
    df = pd.DataFrame({"id": [1, 2, 3, 4], "age": [30.0, 250.0, 31.0, -3.0], "city": list("abcd")})
    issues = [Issue("out_of_range", ["age"], "high", rows=[1, 3]),
              Issue("whitespace", ["city"], "low", rows=[1]),
              Issue("duplicate_rows", [], "medium", rows=[2])]
    cells = ui.problem_cells(issues)
    assert cells[(1, "age")] == "high" and cells[(1, "city")] == "low" and cells[(2, None)] == "medium"
    styled, shown, total = ui.problem_map(df, issues, {"header_row": 0}, df.columns)
    assert total == 3 and shown["file_row"].tolist() == [3, 4, 5]
    assert "age (B)" in shown.columns and "city (C)" in shown.columns
    html = styled.to_html()
    assert ui.SEVERITY_COLOR["high"] in html and ui.SEVERITY_COLOR["medium"] in html and ui.SEVERITY_COLOR["low"] in html
    assert ui.problem_map(df, [], {"header_row": 0}, df.columns)[1].empty
    worse = ui.problem_cells([Issue("a", ["age"], "low", rows=[1]), Issue("b", ["age"], "high", rows=[1])])
    assert worse[(1, "age")] == "high", "the most serious problem decides the colour"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
