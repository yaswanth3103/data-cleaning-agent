"""Pure helper functions used by app.py. Kept separate so they can be tested without a browser."""
from __future__ import annotations

import os
import tempfile

import numpy as np
import pandas as pd
from openpyxl.utils import get_column_letter

from .report import export_report
from .models import SEVERITY_RANK
from .utils import is_id_like, is_text

SEVERITY_ICON = {"high": "🔴", "medium": "🟠", "low": "🟡"}


def empty_context_table(df: pd.DataFrame) -> pd.DataFrame:
    """The editable 'what do your columns mean' table shown in the UI."""
    n = len(df.columns)
    return pd.DataFrame({
        "column": list(df.columns),
        "description": [""] * n,
        "min": pd.Series([np.nan] * n, dtype="float64"),
        "max": pd.Series([np.nan] * n, dtype="float64"),
        "unique": [False] * n,
    })


def context_from_editor(edited: pd.DataFrame) -> dict:
    """Turn the edited table into the dict the profiler understands. Empty rows are skipped."""
    ctx = {}
    for _, r in edited.iterrows():
        c = {}
        if isinstance(r["description"], str) and r["description"].strip():
            c["description"] = r["description"].strip()
        if pd.notna(r["min"]):
            c["min"] = float(r["min"])
        if pd.notna(r["max"]):
            c["max"] = float(r["max"])
        if bool(r["unique"]):
            c["unique"] = True
        if c:
            ctx[r["column"]] = c
    return ctx


def column_overview(df: pd.DataFrame) -> pd.DataFrame:
    n = max(len(df), 1)
    return pd.DataFrame({
        "column": list(df.columns),
        "type": [str(df[c].dtype) for c in df.columns],
        "missing": [int(df[c].isna().sum()) for c in df.columns],
        "missing %": [round(100 * df[c].isna().sum() / n, 1) for c in df.columns],
        "distinct values": [int(df[c].nunique()) for c in df.columns],
    })


def missing_percent(df: pd.DataFrame) -> pd.Series:
    n = max(len(df), 1)
    return pd.Series({str(c): round(100 * df[c].isna().sum() / n, 1) for c in df.columns})


def display_safe(df: pd.DataFrame) -> pd.DataFrame:
    """Streamlit converts tables to Arrow, which fails on columns mixing text and numbers.
    For display only, show such columns as text."""
    out = df.copy()
    for c in out.columns:
        if is_text(out[c]) or out[c].dtype == object:
            out[c] = out[c].map(lambda v: v if (v is None or (not isinstance(v, str) and pd.isna(v))) else str(v))
    return out


def results_table(entries: list[dict]) -> pd.DataFrame:
    cols = ["step", "label", "action", "rows_affected", "resolved", "examples"]
    t = pd.DataFrame(entries)
    t = t[[c for c in cols if c in t.columns]].copy()
    if "resolved" in t.columns:
        t["resolved"] = t["resolved"].map({True: "yes", False: "no", None: "n/a"})
    return t


def change_log_table(log: list[dict]) -> pd.DataFrame:
    t = pd.DataFrame(log)
    return t.drop(columns=[c for c in ("code",) if c in t.columns])


def report_bytes(session) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        path = export_report(session, os.path.join(tmp, "cleaned_report.xlsx"))
        with open(path, "rb") as f:
            return f.read()


# ---------------------------------------------------------------- locating problems
# Problem types where fixing means typing a corrected value into a cell.
EDITABLE_KINDS = {"whitespace", "placeholders", "numeric_as_text", "date_as_text", "inconsistent_categories",
                  "missing_values", "out_of_range", "invalid_category", "outliers", "date_order_violation",
                  "key_duplicates"}


def file_row(label, meta: dict) -> int:
    """Row number as you would see it in Excel / a text editor: data row 0 sits right under the header."""
    try:
        return int(label) + int(meta.get("header_row", 0)) + 2
    except (TypeError, ValueError):
        return -1


def column_name_with_letter(columns, name) -> str:
    cols = list(columns)
    return f"{name} (column {get_column_letter(cols.index(name) + 1)})" if name in cols else str(name)


def describe_location(issue, original_columns, meta: dict, max_rows: int = 12) -> str:
    """One readable sentence: which column(s) and which file rows."""
    cols = [column_name_with_letter(original_columns, c) for c in issue.columns]
    rows = sorted(r for r in (file_row(x, meta) for x in issue.rows) if r > 0)
    col_txt = ", ".join(f"**{c}**" for c in cols)
    if not rows:
        return f"Affects the whole column {col_txt}. No single cell is broken." if cols else ""
    shown = ", ".join(map(str, rows[:max_rows])) + (f" and {len(rows) - max_rows} more" if len(rows) > max_rows else "")
    if not cols:
        return f"Whole rows at file row(s): **{shown}**."
    return f"Column {col_txt}, at file row(s): **{shown}**."


def editable_columns(issue, df: pd.DataFrame) -> list[str]:
    if issue.kind not in EDITABLE_KINDS:
        return []
    return [c for c in issue.columns if c in df.columns]


def location_table(issue, df: pd.DataFrame, meta: dict, limit: int = 200) -> pd.DataFrame:
    """The affected rows as a small table. First column = real file row number. One extra column of
    context (an ID or the first column) is added so you can recognise which record it is."""
    rows = [r for r in issue.rows if r in df.index][:limit]
    if not rows:
        return pd.DataFrame()
    whole_row = issue.kind in {"duplicate_rows", "key_duplicates"} or not issue.columns
    cols = list(df.columns) if whole_row else [c for c in issue.columns if c in df.columns]
    if not whole_row:
        others = [c for c in df.columns if c not in cols]
        ctx = next((c for c in others if is_id_like(c)), others[0] if others else None)
        if ctx is not None:
            cols = [ctx] + cols
    if issue.kind == "key_duplicates" and issue.columns and issue.columns[0] in df.columns:
        rows = list(df.loc[rows, issue.columns[0]].astype(str).sort_values(kind="stable").index)   # same IDs side by side
    t = display_safe(df.loc[rows, cols])
    t.insert(0, "file_row", [file_row(r, meta) for r in rows])
    first = issue.meta.get("duplicate_of") if issue.kind == "duplicate_rows" else None
    if first:
        t.insert(1, "repeats_file_row", [file_row(first[r], meta) if r in first else None for r in rows])
    return t


def _native(v):
    if v is None:
        return None
    if isinstance(v, pd.Timestamp):
        return v
    if pd.api.types.is_scalar(v) and not isinstance(v, str) and pd.isna(v):
        return None
    return v.item() if hasattr(v, "item") else v


def edits_from_editor(original: pd.DataFrame, edited: pd.DataFrame, editable: list[str]) -> dict:
    """Compare what was shown with what the user typed. Returns {(row_label, column): new_value}."""
    edits = {}
    if original.empty or edited is None:
        return edits
    for c in editable:
        if c not in original.columns or c not in edited.columns:
            continue
        a = original[c].astype(object)
        b = edited[c].reindex(original.index).astype(object)
        changed = (a != b) & ~(a.isna() & b.isna())
        for r in original.index[changed.values]:
            edits[(r, c)] = _native(b[r])
    return edits


# --------------------------------------------------------------- preview / quality
def preview_text(p: dict) -> str:
    if "error" in p:
        return f"Could not preview this action: {p['error']}"
    parts = []
    if p["cells_changed"]:
        parts.append(f"change **{p['cells_changed']}** cell(s)")
    if p["rows_removed"]:
        parts.append(f"remove **{p['rows_removed']}** row(s)")
    if p.get("columns_removed"):
        parts.append("remove column(s) " + ", ".join(f"**{c}**" for c in p["columns_removed"]))
    return "This will " + " and ".join(parts) + "." if parts else "This will not change any data."


def preview_table(p: dict, meta: dict) -> pd.DataFrame:
    """Before -> after examples, with real file row numbers."""
    rows = [{"file_row": file_row(e["row"], meta), "column": e["column"],
             "before": "(empty)" if pd.isna(e["before"]) else str(e["before"]),
             "after": "(empty)" if pd.isna(e["after"]) else str(e["after"])} for e in p.get("examples", [])]
    if not rows and p.get("removed_rows"):
        rows = [{"file_row": file_row(r, meta), "column": "(whole row)", "before": "row exists", "after": "removed"}
                for r in p["removed_rows"]]
    return pd.DataFrame(rows)


def quality_chart_frame(before: dict, after: dict) -> pd.DataFrame:
    parts = ["completeness", "uniqueness", "consistency", "validity"]
    return pd.DataFrame({"Before": [before[x] for x in parts], "After": [after[x] for x in parts]},
                        index=[x.title() for x in parts])


def missing_compare_frame(original: pd.DataFrame, current: pd.DataFrame) -> pd.DataFrame:
    before = missing_percent(original)
    after = missing_percent(current).reindex(before.index).fillna(0.0)
    return pd.DataFrame({"Before": before, "After": after})


# ------------------------------------------------------------------ dataset map
SEVERITY_COLOR = {"high": "#F4B6B6", "medium": "#FAD7A0", "low": "#FCF3CF"}


def problem_cells(issues) -> dict:
    """(row label, column or None) -> worst severity. A column of None means the whole row."""
    cells = {}
    for i in issues:
        for r in i.rows:
            for c in (i.columns or [None]):
                best = cells.get((r, c))
                if best is None or SEVERITY_RANK[i.severity] < SEVERITY_RANK[best]:
                    cells[(r, c)] = i.severity
    return cells


def problem_map(df: pd.DataFrame, issues, meta: dict, original_columns, limit: int = 300):
    """The rows that contain problems, with the problem cells coloured by severity.
    Returns (styled table, plain table, number of rows with problems)."""
    cells = problem_cells(issues)
    rows = sorted({r for r, _ in cells if r in df.index}, key=lambda r: file_row(r, meta))
    total, rows = len(rows), rows[:limit]
    if not rows:
        return None, pd.DataFrame(), 0
    letters = {c: get_column_letter(i + 1) for i, c in enumerate(original_columns)}
    nice = {c: f"{c} ({letters.get(c, '?')})" for c in df.columns}
    shown = display_safe(df.loc[rows]).rename(columns=nice)
    shown.insert(0, "file_row", [file_row(r, meta) for r in rows])

    def paint(frame):
        css = pd.DataFrame("", index=frame.index, columns=frame.columns)
        for (r, c), sev in cells.items():
            if r in css.index:
                targets = [nice[c]] if c in nice else list(css.columns[1:])
                for col in targets:
                    css.loc[r, col] = f"background-color: {SEVERITY_COLOR[sev]}; color: black"
        return css

    return shown.style.apply(paint, axis=None), shown, total
