"""Write the cleaned data plus a full audit trail into one Excel workbook.

Sheets: Summary, Cleaned Data (changed cells yellow, reviewed-but-kept cells orange),
Change Log, Issues Found, Removed Rows. The original file is never touched.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

FONT = "Arial"
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
CHANGED = PatternFill("solid", fgColor="FFF2CC")
FLAGGED = PatternFill("solid", fgColor="F8CBAD")


def _val(v):
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return None if np.isnan(v) else float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def _write_table(ws, headers, rows, widths=None, wrap_cols=()):
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for r in rows:
        ws.append([_val(x) for x in r])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name=FONT)
            if isinstance(cell.value, dt.datetime):
                cell.number_format = "yyyy-mm-dd"
            if cell.column in wrap_cols:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i, h in enumerate(headers, 1):
        w = (widths or {}).get(i) or min(max(len(str(h)) + 2, 12), 40)
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def _quality_text(session) -> str:
    if session.quality_before is None:
        return "not scanned"
    return f"{session.quality_before['overall']} -> {session.quality_now()['overall']} (out of 100)"


def _quality_parts_text(session) -> str:
    if session.quality_before is None:
        return ""
    now = session.quality_now()
    return "; ".join(f"{p} {session.quality_before[p]} -> {now[p]}" for p in ("completeness", "uniqueness", "consistency", "validity"))


def export_report(session, path: str) -> str:
    wb = Workbook()

    # ---- Summary
    ws = wb.active
    ws.title = "Summary"
    n_applied = sum(1 for e in session.log if e["action_key"] != "keep")
    n_kept = sum(1 for e in session.log if e["action_key"] == "keep")
    unresolved = [e for e in session.log if e["resolved"] is False]
    pending = [r for r in session.snapshot.values() if r.get("decision") == "not reviewed"]
    rows = [
        ("Report generated", dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Source file", session.meta.get("source_name", "")),
        ("Rows before / after", f"{len(session.original)} / {len(session.df)}"),
        ("Columns before / after", f"{session.original.shape[1]} / {session.df.shape[1]}"),
        ("Issues detected (all scans)", len(session.snapshot)),
        ("Fixes applied", n_applied),
        ("Reviewed and kept as is", n_kept),
        ("Still pending review", len(pending)),
        ("Fixes that did not fully resolve the issue", len(unresolved)),
        ("Cells changed", len(session.changed_cells)),
        ("Rows removed", sum(len(d) for d in session.removed)),
        ("Data quality score (before -> after)", _quality_text(session)),
        ("Quality parts (before -> after)", _quality_parts_text(session)),
        ("Date assumption", "day-first (DD/MM/YYYY)" if session.dayfirst else "month-first (MM/DD/YYYY)"),
        ("", ""),
        ("Legend", "Yellow cell = value changed by a fix. Orange cell = flagged, reviewed and deliberately kept."),
        ("Note", "The original file was never modified. Every change is listed in 'Change Log'."),
    ]
    _write_table(ws, ["Item", "Value"], rows, widths={1: 44, 2: 90})
    ws.freeze_panes = None

    # ---- Cleaned data
    wd = wb.create_sheet("Cleaned Data")
    df = session.df
    _write_table(wd, [str(c) for c in df.columns], df.itertuples(index=False, name=None))
    row_of = {lab: i + 2 for i, lab in enumerate(df.index)}
    col_of = {c: i + 1 for i, c in enumerate(df.columns)}
    for (r, c) in session.changed_cells:
        if r in row_of and c in col_of:
            wd.cell(row=row_of[r], column=col_of[c]).fill = CHANGED
    for issue in session.kept:
        cols = issue.columns if issue.kind in {"outliers", "out_of_range", "invalid_category", "date_order_violation",
                                                "key_duplicates", "inconsistent_categories"} else []
        for r in issue.rows:
            for c in cols:
                if r in row_of and c in col_of:
                    cell = wd.cell(row=row_of[r], column=col_of[c])
                    if cell.fill != CHANGED:
                        cell.fill = FLAGGED

    # ---- Change log
    wl = wb.create_sheet("Change Log")
    heads = ["Step", "Time", "Issue", "Columns", "Action", "Risk tier", "Approved by",
             "Rows affected", "Cells changed", "Resolved after re-scan", "Examples (before -> after)", "Why"]
    keys = ["step", "time", "label", "columns", "action", "risk", "approved_by", "rows_affected",
            "cells_changed", "resolved", "examples", "why"]
    _write_table(wl, heads, [[("yes" if e[k] is True else "no" if e[k] is False else e[k]) if k == "resolved" else e.get(k, "")
                              for k in keys] for e in session.log],
                 widths={3: 28, 4: 18, 5: 34, 11: 50, 12: 60}, wrap_cols=(11, 12))

    # ---- Issues found
    wi = wb.create_sheet("Issues Found")
    _write_table(wi, ["ID", "Type", "Columns", "Severity", "Confidence", "Rows affected", "Evidence",
                      "Possible explanations", "Decision"],
                 [[r["id"], r["label"], ", ".join(r["columns"]), r["severity"], r["confidence"], r["rows_affected"],
                   r["evidence"], " | ".join(r["explanations"]), r.get("decision", "not reviewed")]
                  for r in session.snapshot.values()],
                 widths={1: 30, 2: 30, 3: 20, 7: 60, 8: 70, 9: 34}, wrap_cols=(7, 8))

    # ---- Removed rows
    if session.removed:
        wr = wb.create_sheet("Removed Rows")
        rem = pd.concat(session.removed)
        rem.insert(0, "original_row_index", rem.index)
        _write_table(wr, [str(c) for c in rem.columns], rem.itertuples(index=False, name=None))

    wb.save(path)
    return path
