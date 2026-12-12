"""Run with:  python tests/test_core.py   (or: pytest tests/)"""
import os
import shutil
import sys
import tempfile
import warnings

warnings.simplefilter("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pandas as pd
from openpyxl import load_workbook

from agent import CleaningSession, export_report, load_file, profile
from agent.models import Risk

SAMPLE = os.path.join(ROOT, "samples", "messy_customers.xlsx")


def _fresh():
    df, meta = load_file(SAMPLE)
    return df, meta, CleaningSession(df, meta=meta)


def test_detects_planted_problems():
    df, meta, _ = _fresh()
    kinds = {i.id for i in profile(df, meta=meta)}
    for expected in ["empty_rows_cols:*", "whitespace:name|city", "placeholders:city", "numeric_as_text:salary",
                     "date_as_text:signup_date", "inconsistent_categories:city", "missing_values:age",
                     "duplicate_rows:*", "out_of_range:age", "date_order_violation:start_date|end_date"]:
        assert expected in kinds, f"missing detection: {expected}"


def test_evidence_never_contains_raw_values():
    df, meta, _ = _fresh()
    for i in profile(df, meta=meta):
        for ex in i.examples:
            assert ex not in i.evidence, f"raw value leaked into evidence of {i.id}"


def test_original_untouched_and_gating():
    df, meta, s = _fresh()
    snapshot = df.copy(deep=True)
    issues = {i.id: i for i in s.scan()}
    try:
        s.apply(issues["duplicate_rows:*"], "drop_duplicates")          # no confirm
        raise AssertionError("never-automatic action ran without confirmation")
    except PermissionError:
        pass
    s.apply(issues["duplicate_rows:*"], "drop_duplicates", confirm=True)
    assert len(s.df) == len(df) - 6
    assert s.original.equals(snapshot) and df.equals(snapshot), "original data was modified"


def test_safe_tier_changes_no_numbers():
    df, meta, s = _fresh()
    entries = s.apply_safe()
    assert entries and all(e["risk"] == "safe" for e in entries)
    for c in ["age"]:
        assert s.df[c].dropna().equals(df.loc[s.df.index, c].dropna())
    assert not s.df["name"].dropna().str.startswith(" ").any()


def _run_full(s):
    for _ in range(6):
        pairs, confirmed = [], set()
        for i in s.scan():
            key = {"out_of_range": "set_missing"}.get(i.kind, i.recommended)
            if key not in {a.key for a in i.actions}:
                continue
            pairs.append((i, key))
            if i.get_action(key).risk is Risk.NEVER_AUTOMATIC:
                confirmed.add(i.id)
        if not pairs:
            break
        s.apply_many(pairs, confirmed=confirmed)
    return s


def test_full_session_script_and_report():
    df, meta, s = _fresh()
    _run_full(s)
    out = s.df
    assert len(out) == 300, len(out)
    assert pd.api.types.is_numeric_dtype(out["salary"])
    assert pd.api.types.is_datetime64_any_dtype(out["signup_date"])
    assert set(out["city"].dropna().unique()) <= {"Hyderabad", "Bengaluru", "Chennai", "Mumbai", "Pune"}, out["city"].unique()
    assert out["age"].between(0, 120).all() and out["age"].notna().all()
    assert all(e["resolved"] in (True, None) for e in s.log if e["action_key"] != "keep"), \
        [e for e in s.log if e["resolved"] is False]
    assert not out.duplicated().any()

    tmp = tempfile.mkdtemp()
    shutil.copy(SAMPLE, tmp)
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
        ns = {}
        exec(compile(s.to_script(), "cleaned_script", "exec"), ns)
        pd.testing.assert_frame_equal(ns["df"], out, check_dtype=False)     # script reproduces the session
        report = export_report(s, os.path.join(tmp, "report.xlsx"))
        wb = load_workbook(report)
        assert {"Summary", "Cleaned Data", "Change Log", "Issues Found", "Removed Rows"} <= set(wb.sheetnames)
        assert wb["Change Log"].max_row == len(s.log) + 1
        assert wb["Cleaned Data"].max_row == len(out) + 1
        assert any(c.fill.fgColor.rgb.endswith("FFF2CC") for row in wb["Cleaned Data"].iter_rows(min_row=2, max_row=40) for c in row)
    finally:
        os.chdir(cwd)
        shutil.rmtree(tmp, ignore_errors=True)


def test_set_cell_keeps_types_sensible():
    from agent.utils import set_cell
    import numpy as np
    df = pd.DataFrame({"i": [1, 2, 3], "f": [1.5, 2.5, 3.5], "t": ["a", "b", "c"]})
    set_cell(df, 0, "i", 7)
    assert df["i"].tolist() == [7, 2, 3] and pd.api.types.is_integer_dtype(df["i"])
    set_cell(df, 1, "i", 2.5)                                  # non-whole number -> column becomes decimal
    assert df.loc[1, "i"] == 2.5
    set_cell(df, 0, "f", None)                                 # clearing = missing
    assert np.isnan(df.loc[0, "f"])
    set_cell(df, 2, "t", "z")
    assert df.loc[2, "t"] == "z"
    try:
        set_cell(df, 0, "f", "abc")
        raise AssertionError("text accepted in a number column")
    except ValueError:
        pass


def test_manual_edits_logged_verified_and_reproducible():
    df, meta, s = _fresh()
    issue = {i.id: i for i in s.scan()}["out_of_range:age"]
    assert sorted(issue.rows) == [10, 55]

    before = s.df.copy()
    try:
        s.apply_manual_edits(issue, {(55, "age"): 25.0, (10, "age"): "abc"})
        raise AssertionError("invalid number accepted")
    except ValueError:
        pass
    assert s.df.equals(before) and not s.log, "a failed edit must change nothing (all-or-nothing)"

    e1 = s.apply_manual_edits(issue, {(55, "age"): 25.0})
    assert s.df.loc[55, "age"] == 25.0 and e1["resolved"] is False        # row 10 (-3) is still wrong
    issue2 = {i.id: i for i in s.scan()}["out_of_range:age"]
    e2 = s.apply_manual_edits(issue2, {(10, "age"): 30})
    assert e2["resolved"] is True and e2["risk"] == "human_edit" and e2["action_key"] == "manual_edit"
    assert df.loc[55, "age"] == 250, "the original data must never change"
    assert (55, "age") in s.changed_cells

    tmp = tempfile.mkdtemp()
    shutil.copy(SAMPLE, tmp)
    cwd = os.getcwd()
    os.chdir(tmp)
    try:
        ns = {}
        exec(compile(s.to_script(), "cleaned_script", "exec"), ns)
        pd.testing.assert_frame_equal(ns["df"], s.df, check_dtype=False)   # script reproduces manual edits
    finally:
        os.chdir(cwd)
        shutil.rmtree(tmp, ignore_errors=True)


def test_csv_blank_lines_keep_file_row_numbers():
    for newline in ("\n", "\r\n"):                                   # Mac/Linux and Windows line endings
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "t.csv")
        open(path, "wb").write("a,b\n1,x\n\n3,z\n".replace("\n", newline).encode())
        df, meta = load_file(path)
        assert len(df) == 3 and df.iloc[1].isna().all()
        from agent import ui_logic
        assert [ui_logic.file_row(i, meta) for i in df.index] == [2, 3, 4]
        shutil.rmtree(tmp, ignore_errors=True)


def test_undo_groups_one_click_and_restores_everything():
    df, meta, s = _fresh()
    issues = {i.id: i for i in s.scan()}
    v0 = s.version
    s.apply_safe(list(issues.values()))                                   # click 1 (two steps)
    n_after_safe = len(s.log)
    cells_after_safe, removed_after_safe = set(s.changed_cells), len(s.removed)
    s.apply_many([(issues["duplicate_rows:*"], "drop_duplicates"),         # click 2 (two steps)
                  (issues["inconsistent_categories:city"], "standardize_categories")], confirmed={"duplicate_rows:*"})
    assert len(s.log) == n_after_safe + 2 and len(s.df) == 300
    undone = s.undo_last()
    assert len(undone) == 2 and len(s.log) == n_after_safe and len(s.df) == 306   # only click 2 undone
    assert s.changed_cells == cells_after_safe, "highlighted cells must be undone too"
    assert "duplicated" not in s.to_script() and len(s.removed) == removed_after_safe
    assert len(s.undo_last()) == n_after_safe and s.df.equals(s.original) and not s.can_undo
    assert s.undo_last() == [] and s.version > v0
    # after undoing, the same fix can be applied again and the script/log stay consistent
    s.apply_many([(issues["duplicate_rows:*"], "drop_duplicates")], confirmed={"duplicate_rows:*"})
    assert len(s.log) == 1 and len(s.df) == 302 and s.to_script().count("# Step") == 1
    assert s.quality_before is not None


def test_preview_shows_effect_without_changing_anything():
    df, meta, s = _fresh()
    issues = {i.id: i for i in s.scan()}
    before = s.df.copy()
    p = s.preview(issues["inconsistent_categories:city"], "standardize_categories")
    assert p["cells_changed"] > 20 and {"row", "column", "before", "after"} <= set(p["examples"][0])
    d = s.preview(issues["duplicate_rows:*"], "drop_duplicates")
    assert d["rows_removed"] == 6 and d["cells_changed"] == 0 and len(d["removed_rows"]) == 6
    assert s.preview(issues["duplicate_rows:*"], "keep")["rows_removed"] == 0
    assert s.df.equals(before) and not s.log, "a preview must never change the data"


def test_quality_score_improves_with_cleaning_and_is_bounded():
    df, meta, s = _fresh()
    issues = s.scan()
    q0 = s.quality_before
    assert all(0 <= v <= 100 for v in q0.values()) and q0["overall"] < 100
    _run_full(s)
    q1 = s.quality_now()
    assert q1["overall"] > q0["overall"] and q1["completeness"] >= q0["completeness"] - 5
    assert q1["uniqueness"] == 100 and q1["consistency"] > q0["consistency"]
    from agent import quality
    assert quality.score(pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]}), [])["overall"] == 100
    path = export_report(s, os.path.join(tempfile.mkdtemp(), "r.xlsx"))
    summary = {r[0].value: r[1].value for r in load_workbook(path)["Summary"].iter_rows(min_row=2)}
    assert "->" in str(summary["Data quality score (before -> after)"])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
