"""Small helpers shared by the profiler and the cleaner."""
from __future__ import annotations

import re
import warnings

import numpy as np
import pandas as pd

# Text that usually means "no value" but is not a real missing value.
PLACEHOLDERS = {
    "", "n/a", "na", "n.a.", "null", "none", "nil", "-", "--", "?", "??", "missing",
    "unknown", "not available", "#n/a", "nan", "undefined", "tbd", "not applicable",
}

_NUM_STRIP = re.compile(r"[,\s₹$€£]")
_NUM_RE = re.compile(r"[-+]?\d+(\.\d+)?")
DATE_LIKE = re.compile(
    r"^\s*(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}"
    r"|\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ,]+\d{2,4}"
    r"|[A-Za-z]{3,9}\.? \d{1,2},? \d{2,4})"
    r"(\s+\d{1,2}:\d{2}(:\d{2})?)?\s*$"
)
_ID_TOKENS = {"id", "uuid", "zip", "pincode", "pin", "phone", "mobile", "contact", "account", "sku", "code", "aadhaar", "ssn"}


def is_text(s: pd.Series) -> bool:
    return pd.api.types.is_string_dtype(s) or pd.api.types.is_object_dtype(s)


def is_numeric(s: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)


def text_values(s: pd.Series) -> pd.Series:
    """Non-null values that are Python strings."""
    v = s.dropna()
    return v[v.map(lambda x: isinstance(x, str))]


def norm_ws(v):
    """Trim and collapse internal whitespace (strings only)."""
    return re.sub(r"\s+", " ", v.strip()) if isinstance(v, str) else v


def is_placeholder(v) -> bool:
    return isinstance(v, str) and norm_ws(v).lower() in PLACEHOLDERS


def is_id_like(name) -> bool:
    n = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(name))
    tokens = set(re.split(r"[^A-Za-z0-9]+", n.lower()))
    return bool(tokens & _ID_TOKENS) or str(name).lower().endswith("id")


def coerce_numeric(s: pd.Series) -> pd.Series:
    """Parse '1,200', '₹ 45000', '12.5' ... Anything unreadable becomes NaN."""
    def f(v):
        if isinstance(v, str):
            c = _NUM_STRIP.sub("", v)
            return float(c) if _NUM_RE.fullmatch(c) else np.nan
        return v
    return pd.to_numeric(s.map(f), errors="coerce")


def parse_dates(v: pd.Series, dayfirst: bool = True) -> pd.Series:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(v, errors="coerce", format="mixed", dayfirst=dayfirst)


def mask_example(v) -> str:
    return repr(v) if isinstance(v, str) else str(v)


def set_cell(df, row, col, value):
    """Set ONE cell in place and keep the column type sensible. None/NaN clears the cell (marks it missing).
    Raises ValueError when a number is expected but the value is not a number."""
    blank = value is None or value is pd.NaT or value is pd.NA or (isinstance(value, float) and np.isnan(value))
    s = df[col]
    numeric = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
    is_int = pd.api.types.is_integer_dtype(s)
    if blank:
        if is_int:                       # whole-number columns cannot hold a missing value
            df[col] = s.astype(float)
        df.loc[row, col] = np.nan
        return
    if numeric:
        v = float(value)                 # ValueError if it is not a number
        if is_int and not v.is_integer():
            df[col] = s.astype(float)
            df.loc[row, col] = v
        else:
            df.loc[row, col] = int(v) if is_int else v
        return
    try:
        df.loc[row, col] = value
    except (TypeError, ValueError):
        df[col] = df[col].astype(object)
        df.loc[row, col] = value
