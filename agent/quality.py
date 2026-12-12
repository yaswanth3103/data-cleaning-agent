"""A transparent 0-100 data quality score, so a before/after comparison is easy to show.

Four parts, each 0-100, overall = their average:
  completeness : share of cells that are NOT empty
  uniqueness   : share of rows that are NOT repeats of an earlier row
  consistency  : share of cells without formatting problems (spaces, placeholder text, numbers/dates stored
                 as text, inconsistent spellings)
  validity     : share of cells without suspicious values (impossible values, outliers, impossible date
                 order, conflicting IDs)
Counting rule for the last two: every affected row counts as one flagged cell (a deliberate approximation).
"""
from __future__ import annotations

import pandas as pd

CONSISTENCY_KINDS = {"whitespace", "placeholders", "numeric_as_text", "date_as_text", "inconsistent_categories"}
VALIDITY_KINDS = {"out_of_range", "invalid_category", "outliers", "date_order_violation", "key_duplicates"}
PARTS = ["completeness", "uniqueness", "consistency", "validity"]


def score(df: pd.DataFrame, issues: list) -> dict:
    rows, cols = df.shape
    total = max(rows * cols, 1)

    def flagged(kinds):
        cells = 0
        for i in issues:
            if i.kind in kinds:
                if i.rows:
                    cells += len(i.rows)
                else:      # whole-column problem (e.g. every value is a text number)
                    cells += sum(int(df[c].notna().sum()) for c in i.columns if c in df.columns)
        return min(cells, total)

    dups = sum(len(i.rows) for i in issues if i.kind == "duplicate_rows")
    parts = {
        "completeness": 100 * (1 - int(df.isna().sum().sum()) / total),
        "uniqueness": 100 * (1 - dups / max(rows, 1)),
        "consistency": 100 * (1 - flagged(CONSISTENCY_KINDS) / total),
        "validity": 100 * (1 - flagged(VALIDITY_KINDS) / total),
    }
    parts = {k: round(max(0.0, min(100.0, v)), 1) for k, v in parts.items()}
    parts["overall"] = round(sum(parts[p] for p in PARTS) / len(PARTS), 1)
    return parts
