"""Load CSV / Excel files without silently hiding problems.

Important: pandas normally converts text like "N/A" or "null" into real missing
values while reading. That would hide exactly the kind of problem this agent is
meant to surface, so we switch that off and let the profiler report it.
"""
from __future__ import annotations

import csv
import os
from collections import Counter

import pandas as pd

CSV_EXT = {".csv", ".tsv", ".txt"}
EXCEL_EXT = {".xlsx", ".xlsm", ".xls"}


def _rewind(src):
    if hasattr(src, "seek"):
        src.seek(0)


def _detect_header_row(raw: pd.DataFrame, max_scan: int = 15) -> int:
    """First row that looks like a header: mostly filled and mostly text."""
    if raw.empty:
        return 0
    width = raw.notna().sum(axis=1).max()
    for i in range(min(max_scan, len(raw))):
        row = raw.iloc[i]
        filled = row.notna().sum()
        if filled >= 0.6 * width and filled >= 2:
            texts = sum(isinstance(x, str) for x in row.dropna())
            if texts >= 0.8 * filled:
                return i
    return 0


def _read_head(source, nbytes: int = 65536) -> bytes:
    if isinstance(source, str):
        with open(source, "rb") as f:
            return f.read(nbytes)
    _rewind(source)
    data = source.read(nbytes)
    _rewind(source)
    return data if isinstance(data, bytes) else data.encode("utf-8")


def _sniff_csv(source, enc: str):
    """Find the delimiter and the real header line. Real files often start with a comment or title line.
    Returns (delimiter or None, header_line_index). Falls back to (None, 0) if anything looks unclear."""
    try:
        lines = _read_head(source).decode(enc, errors="replace").splitlines()[:40]
        filled = [(i, l) for i, l in enumerate(lines) if l.strip()]
        best = None
        for d in [",", ";", "\t", "|"]:
            counts = Counter(l.count(d) for _, l in filled if l.count(d) > 0)
            if counts:
                mode, support = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
                if best is None or (support, mode) > best[:2]:
                    best = (support, mode, d)
        if best is None:
            return None, 0
        d = best[2]
        rows = [(i, next(csv.reader([l], delimiter=d))) for i, l in filled]
        width = Counter(len(r) for _, r in rows).most_common(1)[0][0]
        for i, fields in rows:
            if len(fields) == width:
                texts = sum(1 for f in fields if f.strip() and not _is_number(f))
                return d, (i if texts >= 0.8 * width else 0)
        return d, 0
    except Exception:
        return None, 0


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", ""))
        return True
    except ValueError:
        return False


def _sheet_meta(src, sheet) -> dict:
    """Merged cells and formula counts (xlsx only; best effort)."""
    meta = {"merged_ranges": 0, "formula_cells": 0}
    try:
        from openpyxl import load_workbook
        _rewind(src)
        wb = load_workbook(src, data_only=False)
        ws = wb[sheet] if sheet in wb.sheetnames else wb.active
        meta["merged_ranges"] = len(ws.merged_cells.ranges)
        meta["formula_cells"] = sum(
            1 for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=")
        )
    except Exception:
        pass
    return meta


def load_file(source, name: str | None = None, sheet: str | int | None = None):
    """Return (DataFrame, meta). `source` is a path or an uploaded file object."""
    name = name or (source if isinstance(source, str) else getattr(source, "name", "data.csv"))
    ext = os.path.splitext(str(name))[1].lower()
    meta = {"source_name": os.path.basename(str(name)), "ext": ext, "header_row": 0, "sheet": None}

    if ext in CSV_EXT:
        last_err = None
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                sep, hdr = _sniff_csv(source, enc)
                _rewind(source)
                df = pd.read_csv(source, encoding=enc, sep=sep, engine="python",
                                 skiprows=hdr or None, keep_default_na=False, na_values=[""],
                                 skip_blank_lines=False)      # keeps row numbers equal to the real file
                meta["encoding"], meta["header_row"], meta["sep"] = enc, hdr, sep
                break
            except UnicodeDecodeError as e:
                last_err = e
        else:
            raise ValueError(f"Could not decode the file: {last_err}")
    elif ext in EXCEL_EXT:
        _rewind(source)
        xl = pd.ExcelFile(source)
        meta["sheets"] = xl.sheet_names
        sheet = sheet if sheet is not None else xl.sheet_names[0]
        meta["sheet"] = sheet
        raw = pd.read_excel(xl, sheet_name=sheet, header=None,
                            keep_default_na=False, na_values=[""])
        hdr = _detect_header_row(raw)
        meta["header_row"] = hdr
        df = pd.read_excel(xl, sheet_name=sheet, header=hdr,
                           keep_default_na=False, na_values=[""])
        xl.close()                       # release the file (Windows will not let you replace a file that is still open)
        if ext != ".xls":
            meta.update(_sheet_meta(source, sheet))
    else:
        raise ValueError(f"Unsupported file type '{ext}'. Use CSV or Excel.")

    df.columns = [str(c) for c in df.columns]
    return df, meta
