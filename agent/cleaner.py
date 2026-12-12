"""Applies approved fixes, logs every change, and can replay the session as a script.

Rules that make this safe:
  * the original DataFrame is never modified (we work on a copy);
  * NEVER_AUTOMATIC actions raise unless the caller passes confirm=True;
  * every applied step is logged with before/after examples and is re-checked by a
    fresh profile ("resolved" in the log);
  * every step also produces a pandas line, so the whole session is reproducible.
"""
from __future__ import annotations

import datetime as dt
import inspect
import re

import numpy as np
import pandas as pd

from . import quality
from .models import Action, Issue, Risk
from .profiler import profile, still_present
from .utils import coerce_numeric, norm_ws, parse_dates, set_cell

# Helper source embedded at the top of every exported script (kept self-contained).
SCRIPT_HELPERS = '''
_NUM_STRIP = re.compile(r"[,\\s₹$€£]")
_NUM_RE = re.compile(r"[-+]?\\d+(\\.\\d+)?")

def norm_ws(v):
    return re.sub(r"\\s+", " ", v.strip()) if isinstance(v, str) else v

def coerce_numeric(s):
    def f(v):
        if isinstance(v, str):
            c = _NUM_STRIP.sub("", v)
            return float(c) if _NUM_RE.fullmatch(c) else np.nan
        return v
    return pd.to_numeric(s.map(f), errors="coerce")

def parse_dates(v, dayfirst=True):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(v, errors="coerce", format="mixed", dayfirst=dayfirst)
'''


# --------------------------------------------------------------------- actions
# Each action: (df, issue, params, dayfirst) -> (new_df, code_line)
def _strip(df, issue, p, dayfirst):
    df = df.copy()
    cols = p.get("columns") or issue.columns
    for c in cols:
        df[c] = df[c].map(norm_ws)
    return df, f"for c in {list(cols)!r}:\n    df[c] = df[c].map(norm_ws)"


def _drop_empty(df, issue, p, dayfirst):
    cols = [c for c in (p.get("columns") or []) if c in df.columns]
    df = df.drop(columns=cols).dropna(how="all")
    return df, f"df = df.drop(columns={cols!r}).dropna(how='all')"


def _placeholders(df, issue, p, dayfirst):
    from .utils import is_placeholder
    df = df.copy()
    c = issue.columns[0]
    df[c] = df[c].map(lambda v: np.nan if is_placeholder(v) else v)
    return df, (f"df[{c!r}] = df[{c!r}].map(lambda v: np.nan if isinstance(v, str) and "
                f"norm_ws(v).lower() in PLACEHOLDERS else v)")


def _to_numeric(df, issue, p, dayfirst):
    df = df.copy()
    c = issue.columns[0]
    from .utils import is_placeholder
    df[c] = df[c].map(lambda v: np.nan if is_placeholder(v) else v)
    df[c] = coerce_numeric(df[c])
    return df, (f"df[{c!r}] = df[{c!r}].map(lambda v: np.nan if isinstance(v, str) and norm_ws(v).lower() in PLACEHOLDERS else v)\n"
                f"df[{c!r}] = coerce_numeric(df[{c!r}])")


def _to_dates(df, issue, p, dayfirst):
    df = df.copy()
    c = issue.columns[0]
    dfirst = p.get("dayfirst", dayfirst)
    df[c] = parse_dates(df[c], dfirst)
    return df, f"df[{c!r}] = parse_dates(df[{c!r}], dayfirst={dfirst})"


def _standardize(df, issue, p, dayfirst):
    df = df.copy()
    c = issue.columns[0]
    mapping = p["mapping"]
    df[c] = df[c].map(lambda v: mapping.get(norm_ws(v), norm_ws(v)) if isinstance(v, str) else v)
    return df, (f"_map = {mapping!r}\n"
                f"df[{c!r}] = df[{c!r}].map(lambda v: _map.get(norm_ws(v), norm_ws(v)) if isinstance(v, str) else v)")


def _fill(kind):
    def run(df, issue, p, dayfirst):
        df = df.copy()
        c = issue.columns[0]
        if kind == "median":
            val = df[c].median()
        elif kind == "mean":
            val = df[c].mean()
        elif kind == "mode":
            m = df[c].mode(dropna=True)
            if m.empty:
                return df, f"# no mode available for {c!r}; nothing filled"
            val = m.iloc[0]
        else:
            val = "Unknown"
        val = val.item() if hasattr(val, "item") else val      # plain Python number in the script
        df[c] = df[c].fillna(val)
        return df, f"df[{c!r}] = df[{c!r}].fillna({val!r})"
    return run


def _drop_dupes(df, issue, p, dayfirst):
    # Same rule as the detector: ignore case/extra spaces, never count fully empty rows here.
    norm = df.apply(lambda s: s.map(lambda x: norm_ws(x).lower() if isinstance(x, str) else x))
    dup = norm.duplicated(keep="first") & ~df.isna().all(axis=1)
    return df[~dup], ("_norm = df.apply(lambda s: s.map(lambda x: norm_ws(x).lower() if isinstance(x, str) else x))\n"
                      "df = df[~(_norm.duplicated(keep='first') & ~df.isna().all(axis=1))]")


def _drop_rows_missing(df, issue, p, dayfirst):
    c = issue.columns[0]
    return df.dropna(subset=[c]), f"df = df.dropna(subset=[{c!r}])"


def _drop_column(df, issue, p, dayfirst):
    c = issue.columns[0]
    return df.drop(columns=[c]), f"df = df.drop(columns=[{c!r}])"


def _winsorize(df, issue, p, dayfirst):
    df = df.copy()
    c = issue.columns[0]
    df[c] = df[c].clip(p["lower"], p["upper"])
    return df, f"df[{c!r}] = df[{c!r}].clip({p['lower']!r}, {p['upper']!r})"


def _set_missing(df, issue, p, dayfirst):
    df = df.copy()
    c = issue.columns[0]
    rows = [r for r in issue.rows if r in df.index]
    df[c] = df[c].astype(object) if not pd.api.types.is_numeric_dtype(df[c]) else df[c]
    df.loc[rows, c] = np.nan
    return df, f"df.loc[{rows!r}, {c!r}] = np.nan"


ACTIONS = {
    "strip_whitespace": _strip, "drop_empty": _drop_empty, "placeholders_to_nan": _placeholders,
    "convert_numeric": _to_numeric, "convert_dates": _to_dates, "standardize_categories": _standardize,
    "fill_median": _fill("median"), "fill_mean": _fill("mean"), "fill_mode": _fill("mode"),
    "fill_unknown": _fill("unknown"), "drop_duplicates": _drop_dupes,
    "drop_rows_missing": _drop_rows_missing, "drop_column": _drop_column,
    "winsorize": _winsorize, "set_missing": _set_missing,
}



def _native(v):
    """numpy -> plain Python values, so they print cleanly in the exported script."""
    if isinstance(v, pd.Timestamp):
        return v
    if v is not None and not isinstance(v, str) and pd.api.types.is_scalar(v) and pd.isna(v):
        return None
    return v.item() if hasattr(v, "item") else v


def _lit(v) -> str:
    return f"pd.Timestamp({str(v)!r})" if isinstance(v, pd.Timestamp) else repr(v)


def _changed_cells(before: pd.DataFrame, after: pd.DataFrame, cap: int = 20000):
    cells, examples = set(), []
    idx = before.index.intersection(after.index)
    for c in after.columns.intersection(before.columns):
        a = before.loc[idx, c].astype(object)
        b = after.loc[idx, c].astype(object)
        diff = (a != b) & ~(a.isna() & b.isna())
        for r in idx[diff.values]:
            if len(cells) < cap:
                cells.add((r, c))
            if len(examples) < 4:
                examples.append(f"{a[r]!r} -> {b[r]!r}")
    return cells, examples


class CleaningSession:
    def __init__(self, df: pd.DataFrame, context=None, meta=None, dayfirst: bool = True):
        self.original = df.copy(deep=True)
        self.df = df.copy(deep=True)
        self.context = context or {}
        self.meta = meta or {}
        self.dayfirst = dayfirst
        self.log: list[dict] = []
        self.dismissed: set[str] = set()
        self.kept: list[Issue] = []
        self.snapshot: dict[str, dict] = {}   # every issue ever seen -> record + decision
        self.changed_cells: set = set()
        self.removed: list[pd.DataFrame] = []
        self.steps: list[tuple[str, str]] = []   # (comment, code)
        self._history: list[tuple[int, dict]] = []   # (batch id, state before the step) for undo
        self._batch_counter = 0
        self._open_batch = None
        self._version = 0                        # increases whenever the data changes
        self._scan_version = -1
        self._all_issues: list[Issue] = []
        self.quality_before: dict | None = None

    # ------------------------------------------------------------------ scan
    def scan(self) -> list[Issue]:
        all_issues = profile(self.df, self.context, self.meta, self.dayfirst)
        self._all_issues, self._scan_version = all_issues, self._version
        if self.quality_before is None:
            self.quality_before = quality.score(self.df, all_issues)
        issues = [i for i in all_issues if i.id not in self.dismissed]
        for i in issues:
            self.snapshot.setdefault(i.id, {**i.to_record(), "decision": "not reviewed"})
        return issues

    # ----------------------------------------------------------------- apply
    def apply(self, issue: Issue, action_key: str, approved_by: str = "human",
              confirm: bool = False) -> dict:
        action: Action = issue.get_action(action_key)
        if action.risk is Risk.NEVER_AUTOMATIC and not confirm:
            raise PermissionError(
                f"'{action.label}' deletes or blanks data and needs explicit confirmation (confirm=True).")
        self._push_state()
        entry = {
            "step": len(self.log) + 1, "time": dt.datetime.now().isoformat(timespec="seconds"),
            "issue": issue.id, "label": issue.label, "columns": ", ".join(map(str, issue.columns)),
            "action": action.label, "action_key": action.key, "risk": action.risk.value,
            "approved_by": approved_by, "why": issue.evidence,
            "rows_affected": 0, "cells_changed": 0, "examples": "", "resolved": None,
        }
        if action.key == "keep":
            self.dismissed.add(issue.id)
            if issue.rows:
                self.kept.append(issue)
            entry["examples"] = "reviewed, no change"
        else:
            before = self.df
            after, code = ACTIONS[action.key](before, issue, action.params, self.dayfirst)
            cells, ex = _changed_cells(before, after)
            gone = before.index.difference(after.index)
            if len(gone):
                dropped = before.loc[gone].copy()
                dropped.insert(0, "removed_by", action.label)
                self.removed.append(dropped)
            self.changed_cells |= cells
            self.df = after
            entry["rows_affected"] = len(gone) or len({r for r, _ in cells})
            entry["cells_changed"] = len(cells)
            entry["examples"] = "; ".join(ex) if ex else (f"{len(gone)} row(s) removed" if len(gone) else "")
            entry["code"] = code
            entry["resolved"] = not still_present(after, issue, self.context, self.meta, self.dayfirst)
            self.steps.append((f"Step {entry['step']}: {action.label} [{issue.id}] approved by {approved_by}", code))
        self.snapshot.setdefault(issue.id, {**issue.to_record()})["decision"] = action.label
        self.log.append(entry)
        self._version += 1
        return entry

    def apply_many(self, decisions: list[tuple[Issue, str]], approved_by: str = "human",
                   confirmed: set[str] | None = None) -> list[dict]:
        """Apply (issue, action_key) pairs in processing order; each step is verified as it is applied."""
        confirmed = confirmed or set()
        entries = []
        self._batch_counter += 1
        self._open_batch = self._batch_counter           # all steps of one click undo together
        try:
            for issue, key in sorted(decisions, key=lambda d: d[0].order):
                entries.append(self.apply(issue, key, approved_by, confirm=issue.id in confirmed))
        finally:
            self._open_batch = None
        return entries

    def apply_safe(self, issues: list[Issue] | None = None) -> list[dict]:
        """Apply only the SAFE recommended actions (e.g. trim spaces). Everything else stays pending.
        Pass the already-scanned `issues` to avoid scanning twice."""
        pairs = []
        for i in (issues if issues is not None else self.scan()):
            try:
                a = i.get_action(i.recommended)
            except KeyError:
                continue
            if a.risk is Risk.SAFE and a.key != "keep":
                pairs.append((i, a.key))
        return self.apply_many(pairs, approved_by="auto (safe tier)")


    # -------------------------------------------------------------------- undo
    def _push_state(self):
        """Remember how things were before a step. Actions never change a DataFrame in place, so keeping a
        reference to the old one is free."""
        bid = self._open_batch
        if bid is None:
            self._batch_counter += 1
            bid = self._batch_counter
        self._history.append((bid, {
            "df": self.df, "log_len": len(self.log), "steps_len": len(self.steps), "removed_len": len(self.removed),
            "cells": set(self.changed_cells), "dismissed": set(self.dismissed), "kept_len": len(self.kept),
            "decisions": {k: v.get("decision") for k, v in self.snapshot.items()}}))
        del self._history[:-40]                      # remember the last 40 steps

    @property
    def version(self) -> int:
        """Changes whenever the data changes (used to know when cached downloads are out of date)."""
        return self._version

    @property
    def can_undo(self) -> bool:
        return bool(self._history)

    def undo_last(self) -> list[dict]:
        """Undo the last click (all steps applied together). Returns the log entries that were undone."""
        if not self._history:
            return []
        bid = self._history[-1][0]
        earliest = None
        while self._history and self._history[-1][0] == bid:
            earliest = self._history.pop()[1]
        undone = self.log[earliest["log_len"]:]
        self.df = earliest["df"]
        del self.log[earliest["log_len"]:]
        del self.steps[earliest["steps_len"]:]
        del self.removed[earliest["removed_len"]:]
        del self.kept[earliest["kept_len"]:]
        self.changed_cells = earliest["cells"]
        self.dismissed = earliest["dismissed"]
        for k, rec in self.snapshot.items():
            rec["decision"] = earliest["decisions"].get(k, "not reviewed")
        self._version += 1
        return undone

    # ----------------------------------------------------------------- preview
    def preview(self, issue: Issue, action_key: str, limit: int = 8) -> dict:
        """Show what an action WOULD do, without doing it."""
        action = issue.get_action(action_key)
        if action.key == "keep":
            return {"cells_changed": 0, "rows_removed": 0, "examples": [], "removed_rows": [], "columns_removed": []}
        try:
            after, _ = ACTIONS[action.key](self.df, issue, action.params, self.dayfirst)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
        cells, _ = _changed_cells(self.df, after)
        gone = self.df.index.difference(after.index)
        examples = []
        for r, c in sorted(cells, key=lambda rc: (str(rc[0]), str(rc[1])))[:limit]:
            examples.append({"row": r, "column": c, "before": self.df.at[r, c], "after": after.at[r, c]})
        return {"cells_changed": len(cells), "rows_removed": len(gone), "removed_rows": list(gone[:limit]),
                "columns_removed": [c for c in self.df.columns if c not in after.columns], "examples": examples}

    # ----------------------------------------------------------------- quality
    def quality_now(self) -> dict:
        """Quality score of the current data (re-scans only if the data changed since the last scan)."""
        if self._scan_version != self._version:
            self._all_issues = profile(self.df, self.context, self.meta, self.dayfirst)
            self._scan_version = self._version
        return quality.score(self.df, self._all_issues)

    # ------------------------------------------------------------ manual edits
    def apply_manual_edits(self, issue: Issue, edits: dict, approved_by: str = "human") -> dict:
        """Apply cell-by-cell corrections typed by the user. edits = {(row_label, column): new_value}.
        All-or-nothing: if any value is invalid nothing changes. Logged like every other step."""
        if not edits:
            raise ValueError("There are no edits to apply.")
        df = self.df.copy()
        for (row, col), val in edits.items():
            if row not in df.index or col not in df.columns:
                raise KeyError(f"Cell ({row!r}, {col!r}) does not exist in the data.")
            try:
                set_cell(df, row, col, val)
            except ValueError:
                raise ValueError(f"'{val}' is not a valid number for column '{col}'.") from None
        self._push_state()
        cells, ex = _changed_cells(self.df, df)
        items = [(_native(r), c, _native(v)) for (r, c), v in edits.items()]
        code = "for _row, _col, _val in [\n" + "".join(f"    ({r!r}, {c!r}, {_lit(v)}),\n" for r, c, v in items) + \
               "]:\n    set_cell(df, _row, _col, _val)"
        entry = {
            "step": len(self.log) + 1, "time": dt.datetime.now().isoformat(timespec="seconds"),
            "issue": issue.id, "label": issue.label, "columns": ", ".join(map(str, issue.columns)),
            "action": f"Manual edit ({len(edits)} cell(s))", "action_key": "manual_edit", "risk": "human_edit",
            "approved_by": approved_by, "why": issue.evidence,
            "rows_affected": len({r for r, _ in edits}), "cells_changed": len(cells),
            "examples": "; ".join(ex), "code": code,
            "resolved": not still_present(df, issue, self.context, self.meta, self.dayfirst),
        }
        self.df = df
        self.changed_cells |= cells
        self.steps.append((f"Step {entry['step']}: manual edit of {len(edits)} cell(s) [{issue.id}] by {approved_by}", code))
        self.snapshot.setdefault(issue.id, {**issue.to_record()})["decision"] = entry["action"]
        self.log.append(entry)
        self._version += 1
        return entry

    # ---------------------------------------------------------------- export
    def to_script(self) -> str:
        m = self.meta
        src = m.get("source_name", "data.csv")
        if m.get("ext") in {".xlsx", ".xlsm", ".xls"}:
            load = (f"df = pd.read_excel({src!r}, sheet_name={m.get('sheet')!r}, header={m.get('header_row', 0)}, "
                    f"keep_default_na=False, na_values=[''])")
        else:
            load = (f"df = pd.read_csv({src!r}, encoding={m.get('encoding', 'utf-8')!r}, sep=None, engine='python', "
                    f"keep_default_na=False, na_values=[''])")
        from .utils import PLACEHOLDERS
        out = ['"""Reproducible cleaning script generated by the Data Cleaning Agent."""',
               "import re, warnings", "import numpy as np", "import pandas as pd", "",
               f"PLACEHOLDERS = {sorted(PLACEHOLDERS)!r}", SCRIPT_HELPERS.strip("\n"), "",
               inspect.getsource(set_cell).rstrip(), "",
               load, "df.columns = [str(c) for c in df.columns]", ""]
        if not self.steps:
            out.append("# No changes were applied in this session.")
        for comment, code in self.steps:
            out += [f"# {comment}", code, ""]
        out.append("df.to_excel('cleaned_output.xlsx', index=False)")
        return "\n".join(out) + "\n"
