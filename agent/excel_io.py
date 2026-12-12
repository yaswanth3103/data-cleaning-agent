"""Work with the user's real Excel/CSV file: show the problems inside it, and put the cleaned data back.

Three things, from safest to most powerful:
  render_annotated(...)  an Excel copy where every problem cell is coloured and carries a note
  render_cleaned(...)    the cleaned data written back into the ORIGINAL layout (other sheets, titles,
                         formatting around the table are kept)
  save_file(...)         write that result next to your file, or over it (a backup is made first)

Nothing here ever changes the input bytes. Overwriting only happens when the caller asks for it, and the
app only offers that when it runs on the user's own computer.
"""
from __future__ import annotations

import datetime as dt
import io
import os
import shutil

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill

from .report import _val
from .ui_logic import file_row

SEVERITY_FILL = {"high": "F4B6B6", "medium": "FAD7A0", "low": "FCF3CF"}
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
CHANGED_FILL = PatternFill("solid", fgColor="FFF2CC")
EXCEL_EXT = {".xlsx", ".xlsm"}
MAX_COMMENTS = 1500


# ------------------------------------------------------------------ safety
def writeback_blockers(meta: dict) -> list[str]:
    """Reasons it is NOT safe to write cleaned values into the user's own workbook layout."""
    out = []
    if meta.get("ext") == ".xls":
        out.append("this is an old .xls file (save it as .xlsx in Excel first)")
    if meta.get("merged_ranges"):
        out.append(f"the sheet has {meta['merged_ranges']} merged cell range(s)")
    if meta.get("formula_cells"):
        out.append(f"the sheet has {meta['formula_cells']} formula cell(s) that would be replaced by plain values")
    return out


def layout_warnings(session) -> list[str]:
    """Things to know before writing back into the original layout (shown as a warning, not a block)."""
    empty = session.original.isna().all(axis=1).to_numpy()
    out = []
    if empty.any() and (~empty).any() and (empty.nonzero()[0] < (~empty).nonzero()[0].max()).any():
        out.append("The sheet has empty rows in the middle of the data. If a second table or notes sit below them, "
                   "they are treated as part of the data and will move up together with it.")
    return out


# ----------------------------------------------------------- shared helpers
def _fresh_workbook(df: pd.DataFrame, header_row: int):
    """A brand-new workbook holding the data at the same coordinates a file reader would see."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    for j, c in enumerate(df.columns, 1):
        cell = ws.cell(row=header_row + 1, column=j, value=str(c))
        cell.font = Font(bold=True)
    return wb, ws


def _open(data: bytes, session):
    """(workbook, sheet, from_original, note). Falls back to a fresh workbook when writing into the
    original layout would be unsafe."""
    meta = session.meta
    reasons = writeback_blockers(meta)
    if meta.get("ext") in EXCEL_EXT and not reasons:
        wb = load_workbook(io.BytesIO(data), keep_vba=meta.get("ext") == ".xlsm")
        sheet = meta.get("sheet")
        return wb, (wb[sheet] if sheet in wb.sheetnames else wb.active), True, None
    wb, ws = _fresh_workbook(session.original, meta.get("header_row", 0))
    note = None
    if meta.get("ext") in EXCEL_EXT | {".xls"} and reasons:
        note = "A new workbook was created (your original layout was not reused) because " + "; ".join(reasons) + "."
    return wb, ws, False, note


def _write_table(ws, session, from_original: bool, highlight_changes: bool):
    """Write the cleaned rows into the table area. Returns (first_data_row, {row label -> sheet row}, {col -> sheet col})."""
    meta = session.meta
    orig_cols = list(session.original.columns)
    hdr = meta.get("header_row", 0) + 1
    first = hdr + 1
    df = session.df
    col_pos = {c: i + 1 for i, c in enumerate(orig_cols)}
    if from_original:
        for r in range(first, first + len(session.original)):          # clear the old values, keep the formatting
            for c in range(1, len(orig_cols) + 1):
                ws.cell(row=r, column=c).value = None
        for c, pos in col_pos.items():                                  # a column the user dropped loses its header
            if c not in df.columns:
                ws.cell(row=hdr, column=pos).value = None
    keep = [c for c in df.columns if c in col_pos]
    for i, row in enumerate(df[keep].itertuples(index=False, name=None)):
        for c, v in zip(keep, row):
            cell = ws.cell(row=first + i, column=col_pos[c])
            cell.value = _val(v)
            if isinstance(cell.value, dt.datetime):
                cell.number_format = "yyyy-mm-dd"
    row_of = {lab: first + i for i, lab in enumerate(df.index)}
    if highlight_changes:
        for (r, c) in session.changed_cells:
            if r in row_of and c in col_pos:
                ws.cell(row=row_of[r], column=col_pos[c]).fill = CHANGED_FILL
    return first, row_of, col_pos


def _to_bytes(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------- cleaned file
def render_cleaned_csv(data: bytes, session) -> bytes:
    meta = session.meta
    enc = meta.get("encoding", "utf-8")
    sep = meta.get("sep") or ","
    hdr = meta.get("header_row", 0)
    preface = b"".join(data.splitlines(keepends=True)[:hdr]) if hdr else b""     # keep comment / title lines
    newline = "\r\n" if b"\r\n" in data[:65536] else "\n"          # Windows files stay Windows-style, others stay as they were
    body = session.df.to_csv(index=False, sep=sep, lineterminator=newline).encode(enc, errors="replace")
    return preface + body


def render_cleaned(data: bytes, session, highlight_changes: bool = False):
    """The cleaned data as file bytes in the same format as the original. Returns (bytes, note)."""
    if session.meta.get("ext") in {".csv", ".tsv", ".txt"}:
        return render_cleaned_csv(data, session), None
    wb, ws, from_original, note = _open(data, session)
    _write_table(ws, session, from_original, highlight_changes)
    return _to_bytes(wb), note


# ------------------------------------------------------------ annotated copy
def _cell_marks(issues, session, row_of, col_pos, hdr_row):
    """(sheet row, sheet col) -> (best severity, [short texts]). Whole-column problems mark the header cell."""
    marks: dict = {}
    first_col = min(col_pos.values()) if col_pos else 1
    for issue in issues:
        text = f"{issue.label}: {issue.evidence}"
        dup_of = issue.meta.get("duplicate_of", {}) if issue.kind == "duplicate_rows" else {}
        if issue.rows:
            cols = [col_pos[c] for c in issue.columns if c in col_pos] or [first_col]
            for r in issue.rows:
                if r not in row_of:
                    continue
                note = text + (f" (repeats original file row {file_row(dup_of[r], session.meta)})" if r in dup_of else "")
                for c in cols:
                    _mark(marks, (row_of[r], c), issue.severity, note)
        else:
            for c in issue.columns:
                if c in col_pos:
                    _mark(marks, (hdr_row, col_pos[c]), issue.severity, text)
    return marks


def _mark(marks, key, severity, text):
    sev, texts = marks.get(key, (severity, []))
    if SEVERITY_RANK[severity] < SEVERITY_RANK[sev]:
        sev = severity
    if text not in texts:
        texts.append(text)
    marks[key] = (sev, texts)


def render_annotated(data: bytes, session, issues) -> tuple[bytes, str | None]:
    """Current data with every open problem coloured (red high, orange medium, yellow low) and a note on the
    cell. Adds a 'Problems (agent)' sheet that lists them all. Returns (bytes, note)."""
    wb, ws, from_original, note = _open(data, session)
    first, row_of, col_pos = _write_table(ws, session, from_original, highlight_changes=False)
    hdr = session.meta.get("header_row", 0) + 1
    marks = _cell_marks(issues, session, row_of, col_pos, hdr)
    comments = 0
    for (r, c), (sev, texts) in marks.items():
        cell = ws.cell(row=r, column=c)
        try:
            cell.fill = PatternFill("solid", fgColor=SEVERITY_FILL[sev])
            if comments < MAX_COMMENTS:
                cm = Comment("\n".join(texts[:4]), "Data Cleaning Agent")
                cm.width, cm.height = 320, 120
                cell.comment = cm
                comments += 1
        except AttributeError:          # a merged cell cannot hold a note
            pass
    legend = wb.create_sheet("Problems (agent)")
    legend.append(["Severity", "Problem", "Columns", "Rows affected", "Original file rows (first 25)", "What was found"])
    for c in legend[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3864")
    for i in issues:
        rows = sorted(file_row(r, session.meta) for r in i.rows)
        legend.append([i.severity, i.label, ", ".join(map(str, i.columns)) or "(whole rows)", len(i.rows),
                       ", ".join(map(str, rows[:25])) + (" ..." if len(rows) > 25 else ""), i.evidence])
        legend.cell(row=legend.max_row, column=1).fill = PatternFill("solid", fgColor=SEVERITY_FILL[i.severity])
    for col, w in zip("ABCDEF", (10, 34, 22, 14, 34, 90)):
        legend.column_dimensions[col].width = w
    for row in legend.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    if comments >= MAX_COMMENTS:
        note = (note + " " if note else "") + f"Cell notes are limited to the first {MAX_COMMENTS}; all problems are coloured and listed in the 'Problems (agent)' sheet."
    return _to_bytes(wb), note


# -------------------------------------------------------------- saving files
def _unique(path: str) -> str:
    base, ext = os.path.splitext(path)
    out, n = path, 2
    while os.path.exists(out):
        out, n = f"{base}_{n}{ext}", n + 1
    return out


def save_file(path: str, content: bytes, mode: str, session=None, suffix: str = "cleaned") -> dict:
    """Write `content` for the file at `path`.
       mode 'new'       -> <name>_<suffix>.<ext> next to it (never overwrites anything)
       mode 'overwrite' -> replaces the file; a backup copy is made first (once per session)
    Returns {'ok': bool, 'path': ..., 'backup': ..., 'error': ...}. Never raises for the common failures."""
    try:
        folder, fname = os.path.split(path)
        stem, ext = os.path.splitext(fname)
        if mode == "new":
            out = _unique(os.path.join(folder, f"{stem}_{suffix}{ext}"))
            with open(out, "wb") as f:
                f.write(content)
            return {"ok": True, "path": out, "backup": None, "error": None}
        if mode != "overwrite":
            raise ValueError(f"unknown mode {mode!r}")
        meta = session.meta if session is not None else {}
        backup = meta.get("backup_path")
        if not backup:
            backup = _unique(os.path.join(folder, f"{stem}.backup-{dt.datetime.now():%Y%m%d-%H%M%S}{ext}"))
            shutil.copy2(path, backup)
            meta["backup_path"] = backup
        tmp = os.path.join(folder, f".{stem}.agent-tmp{ext}")
        with open(tmp, "wb") as f:
            f.write(content)
        os.replace(tmp, path)
        return {"ok": True, "path": path, "backup": backup, "error": None}
    except PermissionError:
        return {"ok": False, "path": path, "backup": None,
                "error": "The file is locked, probably open in Excel. Close it there and try again."}
    except (OSError, ValueError) as e:
        return {"ok": False, "path": path, "backup": None, "error": f"{type(e).__name__}: {e}"}
