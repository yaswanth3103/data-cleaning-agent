"""Rule-based detection. Code finds the problems; the AI layer only explains them.

Every check returns `Issue` records. Evidence strings contain counts and
percentages only. Raw values go in `Issue.examples` and stay on this machine.
"""
from __future__ import annotations

import difflib
import math
import re

import numpy as np
import pandas as pd

from .models import SEVERITY_RANK, Action, Issue, Risk, keep_action
from .utils import (DATE_LIKE, PLACEHOLDERS, coerce_numeric, is_id_like,
                    is_numeric, is_placeholder, is_text, mask_example, norm_ws,
                    parse_dates, text_values)

RANGE_HINTS = [
    ({"age"}, (0, 120)),
    ({"percent", "percentage", "pct"}, (0, 100)),
    ({"price", "amount", "salary", "quantity", "qty", "revenue", "cost", "income", "fee", "total"}, (0, None)),
]

DATE_PAIRS = [("start", "end"), ("begin", "end"), ("from", "to"), ("order", "ship"),
              ("order", "delivery"), ("join", "exit"), ("created", "closed"),
              ("admit", "discharge"), ("open", "close")]


def _pct(n, total):
    return f"{100 * n / total:.1f}%" if total else "0%"


def _tokens(name) -> set[str]:
    n = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(name))
    return set(re.split(r"[^A-Za-z0-9]+", n.lower()))


# ----------------------------------------------------------------- structure
def check_structure(df, ctx, meta, dayfirst):
    out = []
    empty_rows = df.index[df.isna().all(axis=1)].tolist()
    empty_cols = [c for c in df.columns if df[c].isna().all()]
    if empty_rows or empty_cols:
        parts = []
        if empty_rows:
            parts.append(f"{len(empty_rows)} completely empty rows")
        if empty_cols:
            parts.append(f"{len(empty_cols)} completely empty columns")
        expl = ["Empty rows/columns carry no information and usually come from spreadsheet formatting or exports."]
        pos = [df.index.get_loc(r) for r in empty_rows]
        if pos and min(pos) < len(df) - 1 - len(pos):
            expl.append("Empty rows in the middle of the data can mean several tables were pasted into one sheet.")
        out.append(Issue(
            "empty_rows_cols", empty_cols, "low", rows=empty_rows, evidence=" and ".join(parts) + ".",
            explanations=expl, confidence=0.95, recommended="drop_empty", order=10,
            actions=[Action("drop_empty", "Remove empty rows and columns", Risk.SAFE,
                            {"columns": empty_cols}), keep_action()]))

    notes = []
    unnamed = [c for c in df.columns if str(c).startswith("Unnamed") and not df[c].isna().all()]
    if unnamed:
        notes.append(f"{len(unnamed)} column(s) have no header, so the header row may have been detected wrongly.")
    mangled = [c for c in df.columns if re.search(r"\.\d+$", str(c)) and re.sub(r"\.\d+$", "", str(c)) in df.columns]
    if mangled:
        notes.append(f"{len(mangled)} column name(s) are duplicated in the source file.")
    if meta.get("merged_ranges"):
        notes.append(f"The sheet has {meta['merged_ranges']} merged cell range(s); values under merged cells may be missing.")
    if meta.get("formula_cells"):
        notes.append(f"The sheet has {meta['formula_cells']} formula cell(s); only their last calculated values were read.")
    if meta.get("header_row"):
        notes.append(f"The real header was found on row {meta['header_row'] + 1}; rows above it were skipped.")
    if notes:
        out.append(Issue(
            "sheet_structure", [], "medium", evidence=" ".join(notes),
            explanations=["These cannot be fixed safely by code. Check the source file and fix it there if needed."],
            confidence=0.8, order=11, actions=[keep_action()]))
    return out


# ---------------------------------------------------------------- whitespace
def check_whitespace(df, ctx, meta, dayfirst):
    cols, rows, total, ex = [], set(), 0, []
    for c in df.columns:
        if not is_text(df[c]):
            continue
        v = text_values(df[c])
        bad = v[v != v.map(norm_ws)]
        if len(bad):
            cols.append(c)
            total += len(bad)
            rows.update(bad.index)
            ex += [repr(x) for x in bad.drop_duplicates().head(2)]
    if not cols:
        return []
    return [Issue(
        "whitespace", cols, "low", rows=sorted(rows, key=str),
        evidence=f"{total} text cells in {len(cols)} column(s) have leading, trailing or repeated spaces.",
        explanations=["Invisible spaces make 'Hyderabad' and 'Hyderabad ' count as different values in grouping, joins and filters."],
        examples=ex[:6], confidence=0.97, recommended="strip_whitespace", order=20,
        actions=[Action("strip_whitespace", "Trim spaces and collapse repeated spaces", Risk.SAFE,
                        {"columns": cols}), keep_action()])]


# -------------------------------------------------------------- placeholders
def check_placeholders(df, ctx, meta, dayfirst):
    out = []
    for c in df.columns:
        if not is_text(df[c]):
            continue
        v = text_values(df[c])
        hit = v[v.map(is_placeholder)]
        if not len(hit):
            continue
        out.append(Issue(
            "placeholders", [c], "medium", rows=list(hit.index),
            evidence=f"{len(hit)} cells ({_pct(len(hit), len(df))}) hold placeholder-style text (such as N/A, null, -, unknown) instead of a real empty cell.",
            explanations=[
                "Most likely a stand-in for 'no value'. Left as text, it breaks averages, date parsing and numeric types.",
                "Sometimes it is a real answer ('None' as a category, 'Unknown' as a status). Check what the business means by it.",
            ],
            examples=[repr(x) for x in hit.drop_duplicates().head(5)],
            confidence=0.85 if ctx.get(c, {}).get("type") in {"numeric", "date"} else 0.7,
            recommended="placeholders_to_nan", order=30,
            actions=[Action("placeholders_to_nan", "Convert to real missing values", Risk.NEEDS_APPROVAL),
                     keep_action()]))
    return out


# --------------------------------------------------------------------- types
def _date_shape(x: str) -> str:
    """'19-Sep-03' -> '9-A-9', '2003-09-19' -> 'Y-9-9', '19/09/2003' -> '9/9/Y'. Same shape = same format."""
    x = re.sub(r"\d{3,4}", "Y", x.strip())
    x = re.sub(r"\d{1,2}", "9", x)
    return re.sub(r"[A-Za-z]+", "A", x)


def _date_stats(v: pd.Series, dayfirst: bool):
    s = v.astype(str)
    like = s.map(lambda x: bool(DATE_LIKE.match(x)))
    parsed = parse_dates(s[like], dayfirst)
    ok = int(parsed.notna().sum())
    shapes = s[like].map(_date_shape).value_counts()
    mixed = bool(len(shapes) > 1 and shapes.iloc[0] < 0.95 * shapes.sum())
    a = pd.to_datetime(s[like], format="%d/%m/%Y", errors="coerce")
    b = pd.to_datetime(s[like], format="%m/%d/%Y", errors="coerce")
    ambiguous = int(((a != b) & a.notna() & b.notna()).sum())
    return like.mean() if len(s) else 0, ok, mixed, ambiguous


def check_types(df, ctx, meta, dayfirst):
    out = []
    for c in df.columns:
        s = df[c]
        if not is_text(s) or is_id_like(c):
            continue
        allv = s.dropna()
        allv = allv[~allv.map(is_placeholder)]
        if len(allv) < 5 or not allv.map(lambda x: isinstance(x, str)).any():
            continue
        nums = coerce_numeric(allv)
        ratio = nums.notna().mean()
        leading_zero = allv.astype(str).str.fullmatch(r"0\d+").mean() > 0.2
        if ratio >= 0.8 and not leading_zero:
            bad = allv[nums.isna()]
            out.append(Issue(
                "numeric_as_text", [c], "high" if len(bad) else "medium", rows=list(bad.index),
                evidence=(f"{int(nums.notna().sum())} of {len(allv)} values in this column are numbers stored as text"
                          + (f"; {len(bad)} values cannot be read as numbers." if len(bad) else ".")),
                explanations=["Text numbers cannot be summed, averaged or sorted correctly.",
                              "Unreadable values (units, typos like '12O') become empty when converted, so review them first."] if len(bad) else
                             ["Text numbers cannot be summed, averaged or sorted correctly."],
                examples=[repr(x) for x in bad.drop_duplicates().head(5)],
                confidence=0.9, recommended="convert_numeric", order=40,
                actions=[Action("convert_numeric", "Convert column to numbers", Risk.NEEDS_APPROVAL), keep_action()]))
            continue
        frac_like, ok, mixed, ambiguous = _date_stats(allv, dayfirst)
        if frac_like >= 0.8 and ok >= 0.8 * len(allv):
            expl = ["Text dates cannot be sorted, filtered by period or used in date arithmetic."]
            ev = f"{ok} of {len(allv)} values look like dates stored as text."
            if mixed:
                expl.append("The column mixes several date formats, so one wrong assumption can swap day and month.")
                ev += " Several different date formats are mixed."
            if ambiguous:
                expl.append(f"{ambiguous} values (like 03/04/2024) could be day-first or month-first. Day-first is assumed ({'yes' if dayfirst else 'no'}); change this if your data is month-first.")
                ev += f" {ambiguous} values are day/month ambiguous."
            bad = allv[parse_dates(allv.astype(str), dayfirst).isna()]
            out.append(Issue(
                "date_as_text", [c], "high" if (mixed or ambiguous) else "medium", rows=list(bad.index),
                evidence=ev, explanations=expl,
                examples=[repr(x) for x in allv.drop_duplicates().head(4)],
                confidence=0.6 if ambiguous else 0.85, recommended="convert_dates", order=40,
                actions=[Action("convert_dates", "Convert column to dates", Risk.NEEDS_APPROVAL, {"dayfirst": dayfirst}),
                         keep_action()]))
    return out


# ---------------------------------------------------------------- categories
def check_categories(df, ctx, meta, dayfirst):
    out = []
    for c in df.columns:
        if not is_text(df[c]) or is_id_like(c):
            continue
        v = text_values(df[c])
        v = v[~v.map(is_placeholder)]
        if len(v) < 10:
            continue
        if coerce_numeric(v).notna().mean() >= 0.8:
            continue
        if v.nunique() > 100 or v.nunique() > 0.5 * len(v) or v.map(len).mean() > 40:
            continue
        counts = v.map(norm_ws).value_counts()
        key = lambda x: re.sub(r"[\W_]+", " ", x.lower()).strip()
        groups: dict[str, list[str]] = {}
        for val in counts.index:
            groups.setdefault(key(val), []).append(val)
        # canonical spelling of each exact-key group = its most frequent variant
        canon, gcount = {}, {}
        for k, vals in groups.items():
            canon[k] = max(vals, key=lambda x: counts[x])
            gcount[k] = sum(counts[x] for x in vals)
        fuzzy = False
        order_keys = sorted(gcount, key=lambda k: -gcount[k])
        merged_into: dict[str, str] = {}
        for i, k2 in enumerate(order_keys):
            for k1 in order_keys[:i]:
                if k1 in merged_into:
                    continue
                only_digits_differ = re.sub(r"\d", "", k1) == re.sub(r"\d", "", k2)      # 'grade 1' vs 'grade 2'
                typo = (len(k2) >= 4 and gcount[k2] <= 0.2 * gcount[k1] and not only_digits_differ
                        and difflib.SequenceMatcher(None, k1, k2).ratio() >= 0.88)
                abbr = (" " not in k2 and 3 <= len(k2) <= 4 and k1.startswith(k2) and len(k1) > len(k2)
                        and not only_digits_differ)
                if typo or abbr:
                    merged_into[k2] = k1
                    fuzzy = True
                    break
        mapping = {}
        for k, vals in groups.items():
            target = canon[merged_into.get(k, k)]
            for x in vals:
                if x != target:
                    mapping[x] = target
        if not mapping:
            continue
        rows = list(v.index[v.map(norm_ws).isin(mapping)])
        out.append(Issue(
            "inconsistent_categories", [c], "high" if len(rows) > 0.05 * len(df) else "medium", rows=rows,
            evidence=f"{len(mapping)} spelling variants of existing categories found, affecting {len(rows)} rows ({_pct(len(rows), len(df))}).",
            explanations=["The same category written differently splits counts and groupings (e.g. 'Hyderabad' vs 'hyderabad').",
                          "Some matches are guesses (typos or abbreviations). Confirm each mapping before applying."
                          if fuzzy else "Matches differ only by case, spacing or punctuation."],
            examples=[f"{k!r} -> {t!r}" for k, t in list(mapping.items())[:8]],
            confidence=0.55 if fuzzy else 0.85, recommended="standardize_categories", order=50,
            actions=[Action("standardize_categories", "Standardize to the most common spelling", Risk.NEEDS_APPROVAL,
                            {"mapping": mapping}), keep_action()]))
    return out


# ------------------------------------------------------------------- missing
def check_missing(df, ctx, meta, dayfirst):
    out = []
    df = df.dropna(how="all")      # fully empty rows are reported once, as empty_rows_cols
    n = len(df)
    for c in df.columns:
        s = df[c]
        miss = s.isna()
        k = int(miss.sum())
        if not k or k == n:
            continue
        pct = 100 * k / n
        acts = []
        if is_numeric(s):
            acts += [Action("fill_median", "Fill with the median", Risk.NEEDS_APPROVAL),
                     Action("fill_mean", "Fill with the mean", Risk.NEEDS_APPROVAL)]
        elif is_text(s):
            acts += [Action("fill_mode", "Fill with the most common value", Risk.NEEDS_APPROVAL),
                     Action("fill_unknown", "Fill with 'Unknown'", Risk.NEEDS_APPROVAL)]
        acts.append(keep_action())
        acts.append(Action("drop_rows_missing", "Delete the rows with a missing value", Risk.NEVER_AUTOMATIC))
        if pct >= 50:
            acts.append(Action("drop_column", "Delete this column", Risk.NEVER_AUTOMATIC))
        rec = "keep"
        if is_numeric(s) and pct <= 10 and not is_id_like(c):
            rec = "fill_median"
        elif is_text(s) and pct <= 5 and not is_id_like(c):
            rec = "fill_mode"
        out.append(Issue(
            "missing_values", [c], "high" if pct >= 40 else "medium" if pct >= 10 else "low",
            rows=list(s.index[miss]),
            evidence=f"{k} of {n} values ({pct:.1f}%) are missing.",
            explanations=["A data-entry gap or export failure: filling is usually reasonable if the share is small.",
                          "Missing on purpose (e.g. 'no phone' because the customer opted out): filling would invent data and hide a real signal.",
                          "Missing in a pattern (only one branch, one month): ask the data owner before touching it."],
            confidence=0.5, recommended=rec, order=60, actions=acts))
    return out


# ---------------------------------------------------------------- duplicates
def _first_occurrence(norm: pd.DataFrame, dup: pd.Series) -> dict:
    """For every repeated row: the label of the earlier row it repeats."""
    try:
        gid = norm.groupby(list(norm.columns), dropna=False, sort=False).ngroup()
        first = pd.Series(norm.index, index=norm.index).groupby(gid).transform("first")
        return {r: first[r] for r in norm.index[dup]}
    except Exception:
        return {}


def check_duplicates(df, ctx, meta, dayfirst):
    out = []
    norm = df.apply(lambda s: s.map(lambda x: norm_ws(x).lower() if isinstance(x, str) else x))
    all_empty = df.isna().all(axis=1)
    try:
        dup = norm.duplicated(keep="first") & ~all_empty
    except TypeError:
        dup = pd.Series(False, index=df.index)
    if dup.any():
        has_id = any(is_id_like(c) for c in df.columns)
        expl = ["The same record was entered or exported twice. Counts and sums will be inflated.",
                "Legitimate repeats exist (two identical purchases). Check whether the data has a unique ID or timestamp."]
        if not has_id:
            expl.insert(0, "This table has no ID column, so identical rows may be different real records "
                           "(for example two passengers with the same details). Be careful before deleting.")
        out.append(Issue(
            "duplicate_rows", [], "high" if has_id else "medium", rows=list(df.index[dup]),
            evidence=f"{int(dup.sum())} rows ({_pct(int(dup.sum()), len(df))}) repeat an earlier row exactly (ignoring case and extra spaces).",
            explanations=expl, examples=[f"row {i}" for i in list(df.index[dup])[:5]],
            confidence=0.9 if has_id else 0.4, recommended="drop_duplicates" if has_id else "keep", order=70,
            meta={"duplicate_of": _first_occurrence(norm, dup)},
            actions=[Action("drop_duplicates", "Delete repeated rows (keep the first)", Risk.NEVER_AUTOMATIC), keep_action()]))
    for c in df.columns:
        s = df[c]
        forced = ctx.get(c, {}).get("unique")
        if not (forced or is_id_like(c)):
            continue
        nn = s.dropna()
        if len(nn) < 5 or (not forced and nn.nunique() / len(nn) < 0.9):
            continue
        # same ID, but the rows are NOT exact copies of each other (those are duplicate_rows)
        kd = s.notna() & s.duplicated(keep=False) & ~norm.duplicated(keep=False)
        if kd.any():
            out.append(Issue(
                "key_duplicates", [c], "high", rows=list(s.index[kd]),
                evidence=f"{int(kd.sum())} rows share an ID in this column but differ in other columns.",
                explanations=["Two different records claim the same ID: one may be an update, a typo in the ID, or a merge of two sources.",
                              "This needs a human decision about which record is correct. The agent will not guess."],
                examples=[repr(x) for x in s[kd].drop_duplicates().head(5)],
                confidence=0.8, order=71, actions=[keep_action()]))
    return out


# ------------------------------------------------------------ ranges/outliers
def _range_for(col, ctx, s=None):
    c = ctx.get(col, {})
    if c.get("min") is not None or c.get("max") is not None:
        return c.get("min"), c.get("max"), "your context", 0.9
    toks = _tokens(col)
    for names, (lo, hi) in RANGE_HINTS:
        if toks & names:
            # A name-based guess is only trusted if the data mostly fits it (>= 95% inside).
            # Otherwise the column probably means something else (e.g. a standardized 'age').
            if s is not None and s.notna().any():
                inside = ((s.dropna() >= (lo if lo is not None else -np.inf)) &
                          (s.dropna() <= (hi if hi is not None else np.inf))).mean()
                if inside < 0.95:
                    return None
            return lo, hi, "an assumption based on the column name", 0.5
    return None


def _range_violations(df, ctx):
    res = {}
    for c in df.columns:
        if not is_numeric(df[c]):
            continue
        r = _range_for(c, ctx, df[c])
        if not r:
            continue
        lo, hi, src, conf = r
        s = df[c]
        bad = pd.Series(False, index=df.index)
        if lo is not None:
            bad |= s < lo
        if hi is not None:
            bad |= s > hi
        if bad.any():
            res[c] = (bad, lo, hi, src, conf)
    return res


def check_ranges(df, ctx, meta, dayfirst):
    out = []
    for c, (bad, lo, hi, src, conf) in _range_violations(df, ctx).items():
        rng = f"{'-inf' if lo is None else lo} to {'+inf' if hi is None else hi}"
        out.append(Issue(
            "out_of_range", [c], "high", rows=list(df.index[bad]),
            evidence=f"{int(bad.sum())} values fall outside the expected range ({rng}), based on {src}.",
            explanations=["A typo or wrong unit (e.g. age 250, price -500).",
                          "A real but unusual case (a negative amount can be a refund). Check the business rule before blanking it."],
            examples=[str(x) for x in df.loc[bad, c].drop_duplicates().head(6)],
            confidence=conf, order=80,
            actions=[keep_action(), Action("set_missing", "Blank these values (mark as missing)", Risk.NEVER_AUTOMATIC)]))
    for c in df.columns:
        allowed = ctx.get(c, {}).get("allowed")
        if not allowed or not is_text(df[c]):
            continue
        ok = {norm_ws(a).lower() for a in allowed}
        v = text_values(df[c])
        bad = v[~v.map(lambda x: norm_ws(x).lower() in ok) & ~v.map(is_placeholder)]
        if len(bad):
            out.append(Issue(
                "invalid_category", [c], "high", rows=list(bad.index),
                evidence=f"{len(bad)} values are not in the allowed list you provided.",
                explanations=["A typo or a new category that is missing from your list."],
                examples=[repr(x) for x in bad.drop_duplicates().head(6)], confidence=0.9, order=80,
                actions=[keep_action(), Action("set_missing", "Blank these values (mark as missing)", Risk.NEVER_AUTOMATIC)]))
    return out


def check_outliers(df, ctx, meta, dayfirst):
    out = []
    ranged = _range_violations(df, ctx)
    for c in df.columns:
        s = df[c]
        if not is_numeric(s) or is_id_like(c):
            continue
        x = s.dropna().astype(float)
        if len(x) < 10 or x.nunique() <= 5:
            continue
        skewed = bool((x >= 0).all() and x.skew() > 1.0)    # long tail of big values is NORMAL for prices, incomes...
        # plain log when everything is positive; if zeros exist (free tickets, 0 sales) shift by the smallest positive value
        eps = 0.0 if (x > 0).all() else (float(x[x > 0].min()) if (x > 0).any() else 1.0)
        tx = np.log(x + eps) if skewed else x
        q1, q3 = tx.quantile([0.25, 0.75])
        iqr = q3 - q1
        if iqr == 0:
            med = tx.median()
            mad = (tx - med).abs().median()
            if mad == 0:
                continue
            lo_t, hi_t = med - 5 * 1.4826 * mad, med + 5 * 1.4826 * mad
        else:
            lo_t, hi_t = q1 - 3 * iqr, q3 + 3 * iqr
        ts = np.log(s.where(s >= 0) + eps) if skewed else s
        mask = (ts < lo_t) | (ts > hi_t)
        lo, hi = (float(np.exp(lo_t) - eps), float(np.exp(hi_t) - eps)) if skewed else (float(lo_t), float(hi_t))
        if c in ranged:
            mask &= ~ranged[c][0]
        if not mask.any():
            continue
        med = float(x.median())
        flagged = s[mask].astype(float)
        n_scale = 0
        for v in flagged:
            if med and v / med > 0:
                k = round(math.log10(abs(v / med)))
                if k != 0 and abs((v / med) / 10 ** k - 1) < 0.15:
                    n_scale += 1
        expl = []
        if n_scale:
            expl.append(f"{n_scale} flagged value(s) are almost exactly 10, 100 or 1000 times the typical value, which fits an extra or missing digit.")
        if skewed:
            expl.insert(0, "This column has a long tail of large values (typical for prices or incomes), so values were judged on a log scale.")
        expl += ["A unit or currency mismatch (thousands vs units, USD vs INR) between sources.",
                 "A genuine rare value (your biggest customer). Removing it would hide the most important row."]
        out.append(Issue(
            "outliers", [c], "high" if n_scale else "medium", rows=list(s.index[mask]),
            evidence=f"{int(mask.sum())} values ({_pct(int(mask.sum()), len(x))}) sit far outside the normal spread (beyond 3x the interquartile range{', on a log scale' if skewed else ''}).",
            explanations=expl,
            examples=[str(v) for v in flagged.reindex(flagged.abs().sort_values(ascending=False).index).head(6)],
            confidence=0.65 if n_scale else 0.5, order=85,
            actions=[keep_action(),
                     Action("winsorize", "Cap values at the outer limits", Risk.NEEDS_APPROVAL, {"lower": lo, "upper": hi}),
                     Action("set_missing", "Blank these values (mark as missing)", Risk.NEVER_AUTOMATIC)]))
    return out


# ---------------------------------------------------------------- cross-column
def check_date_logic(df, ctx, meta, dayfirst):
    out = []
    cache = {}

    def as_dates(c):
        if c in cache:
            return cache[c]
        s = df[c]
        res = None
        if pd.api.types.is_datetime64_any_dtype(s):
            res = s
        elif is_text(s):
            v = s.dropna()
            if len(v) >= 5 and v.map(lambda x: isinstance(x, str) and bool(DATE_LIKE.match(x))).mean() >= 0.8:
                res = parse_dates(s, dayfirst)
        cache[c] = res
        return res

    cols = list(df.columns)
    for a in cols:
        for b in cols:
            if a == b:
                continue
            for ta, tb in DATE_PAIRS:
                if ta in _tokens(a) and tb in _tokens(b):
                    stem_a = re.sub(ta, "", str(a).lower())
                    stem_b = re.sub(tb, "", str(b).lower())
                    if stem_a != stem_b:
                        continue
                    da, db = as_dates(a), as_dates(b)
                    if da is None or db is None:
                        continue
                    bad = (db < da)
                    if bad.any():
                        out.append(Issue(
                            "date_order_violation", [a, b], "high", rows=list(df.index[bad]),
                            evidence=f"{int(bad.sum())} rows have '{b}' earlier than '{a}'.",
                            explanations=["The two dates were swapped, or one has a typo in the year.",
                                          "Occasionally real (a backdated entry). A human must check the source record."],
                            confidence=0.8, order=90, actions=[keep_action()]))
    return out


def check_constants(df, ctx, meta, dayfirst):
    out = []
    if len(df) < 5:
        return out
    for c in df.columns:
        nn = df[c].dropna()
        if len(nn) and nn.nunique() == 1 and not df[c].isna().all():
            out.append(Issue(
                "constant_column", [c], "low", evidence="Every non-empty value in this column is identical.",
                explanations=["It adds no information to analysis. It may still matter for downstream systems."],
                confidence=0.7, order=95,
                actions=[keep_action(), Action("drop_column", "Delete this column", Risk.NEEDS_APPROVAL)]))
    return out


CHECKS = (check_structure, check_whitespace, check_placeholders, check_types, check_categories,
          check_missing, check_duplicates, check_ranges, check_outliers, check_date_logic, check_constants)


KIND_CHECK = {
    "empty_rows_cols": check_structure, "sheet_structure": check_structure, "whitespace": check_whitespace,
    "placeholders": check_placeholders, "numeric_as_text": check_types, "date_as_text": check_types,
    "inconsistent_categories": check_categories, "missing_values": check_missing,
    "duplicate_rows": check_duplicates, "key_duplicates": check_duplicates, "out_of_range": check_ranges,
    "invalid_category": check_ranges, "outliers": check_outliers, "date_order_violation": check_date_logic,
    "constant_column": check_constants,
}


def still_present(df, issue, context=None, meta=None, dayfirst=True) -> bool:
    """Cheap verification: re-run only the check that produced `issue` and look for the same issue id."""
    check = KIND_CHECK.get(issue.kind)
    if check is None:
        return False
    try:
        return any(i.id == issue.id for i in check(df, context or {}, meta or {}, dayfirst))
    except Exception:
        return True


def profile(df: pd.DataFrame, context: dict | None = None, meta: dict | None = None,
            dayfirst: bool = True) -> list[Issue]:
    ctx, meta = context or {}, meta or {}
    issues: list[Issue] = []
    for check in CHECKS:
        try:
            issues += check(df, ctx, meta, dayfirst)
        except Exception as e:  # one failing check must never crash the scan
            issues.append(Issue("check_error", [check.__name__], "low",
                                evidence=f"{check.__name__} could not run: {type(e).__name__}: {e}",
                                actions=[keep_action()], order=999))
    issues.sort(key=lambda i: (i.order, SEVERITY_RANK[i.severity]))
    return issues
