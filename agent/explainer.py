"""Explanation layer. Detection is done by code (profiler.py); this module only explains.

Privacy levels for the optional LLM call:
  "none"   - no LLM, built-in lessons only (fully offline)
  "schema" - column names, dtypes, null %, and each issue's evidence text (no values) [default]
  "stats"  - the above plus numeric min/median/max per column
Raw cell values, examples, and sample rows are never sent.
"""
from __future__ import annotations

import json
import os
import re

import pandas as pd

from .models import KIND_LABELS, Issue
from .utils import is_numeric

DEFAULT_MODEL = os.environ.get("AGENT_MODEL", "claude-sonnet-5-5")

LESSONS = {
    "whitespace": ("Cells contain hidden leading, trailing or repeated spaces.",
                   "Grouping, joins and filters treat 'Hyderabad' and 'Hyderabad ' as different values.",
                   "Counts per category come out split and lookups silently fail."),
    "placeholders": ("Text such as N/A or - is used where a value is missing.",
                     "Real missing values can be handled by tools; placeholder text looks like data.",
                     "Averages fail, numeric columns stay as text, and 'N/A' is counted as a category."),
    "numeric_as_text": ("Numbers are stored as text (often with commas or currency symbols).",
                        "Text cannot be summed, averaged or sorted numerically.",
                        "Totals show 0 or an error, and sorting puts 100 before 20."),
    "date_as_text": ("Dates are stored as text, sometimes in several formats.",
                     "Date arithmetic, period filters and time charts need real dates.",
                     "Day and month can be swapped (03/04 is 3 April or 4 March), shifting every trend."),
    "inconsistent_categories": ("One category is spelled in several ways.",
                                "Analysis assumes one spelling per category.",
                                "Charts show 'Hyderabad' and 'hyderabad' as two bars and totals are understated."),
    "missing_values": ("Some cells are empty.",
                       "The right treatment depends on WHY they are empty: error, not applicable, or meaningful.",
                       "Filling blindly invents data; dropping blindly can remove a whole group of customers."),
    "duplicate_rows": ("The same record appears more than once.",
                       "Each record should count once.",
                       "Revenue, counts and averages are inflated."),
    "key_duplicates": ("One ID belongs to several different records.",
                       "IDs are meant to identify exactly one entity.",
                       "Joins multiply rows and per-customer metrics become wrong."),
    "out_of_range": ("Values break a rule the column should obey (negative age, age 250).",
                     "Impossible values are almost always errors, but the cause matters.",
                     "A single age of 250 can distort an average and any model trained on it."),
    "outliers": ("A few values are far from the rest.",
                 "An outlier is a question, not an error: typo, wrong unit, or a genuine rare event.",
                 "Deleting a real big customer hides your best segment; keeping a typo distorts the mean."),
    "date_order_violation": ("An end date comes before its start date.",
                             "Durations and sequences need dates in a logical order.",
                             "Negative durations break averages and funnel analysis."),
    "empty_rows_cols": ("Entire rows or columns are empty.",
                        "They carry no information.",
                        "They inflate row counts and can break imports."),
}


def lesson(issue: Issue) -> dict:
    what, why, consequence = LESSONS.get(issue.kind, (issue.label, "", ""))
    return {"what": what, "why_it_matters": why, "consequence_if_ignored": consequence}


def predict_options(issue: Issue, present_kinds: list[str]) -> list[str]:
    """Multiple-choice options for learning mode's 'guess before you see it' step."""
    opts = [KIND_LABELS.get(k, k) for k in dict.fromkeys(present_kinds) if k != "check_error"]
    for extra in ("Missing values", "Duplicate rows", "Outliers", "Numbers stored as text"):
        if extra not in opts and len(opts) < 5:
            opts.append(extra)
    if issue.label not in opts:
        opts.append(issue.label)
    return sorted(opts)


def masked_summary(df: pd.DataFrame, issues: list[Issue], context: dict | None = None,
                   privacy: str = "schema") -> dict:
    cols = []
    for c in df.columns:
        info = {"name": str(c), "dtype": str(df[c].dtype), "missing_pct": round(100 * df[c].isna().mean(), 1)}
        if context and context.get(c, {}).get("description"):
            info["description"] = context[c]["description"]
        if privacy == "stats" and is_numeric(df[c]) and df[c].notna().any():
            info.update(min=float(df[c].min()), median=float(df[c].median()), max=float(df[c].max()))
        cols.append(info)
    return {
        "rows": len(df), "columns": cols,
        "issues": [{"id": i.id, "kind": i.kind, "columns": [str(c) for c in i.columns], "severity": i.severity,
                    "evidence": i.evidence, "possible_causes": i.explanations,
                    "available_actions": [a.key for a in i.actions]} for i in issues],
    }


def make_client():
    """Anthropic client if the SDK and an API key are available, else None (offline mode)."""
    try:
        import anthropic
        return anthropic.Anthropic() if os.environ.get("ANTHROPIC_API_KEY") else None
    except Exception:
        return None


SYSTEM = (
    "You are a careful data-quality assistant. You see a privacy-masked summary of a dataset and a list of "
    "issues that were already detected by deterministic code. Do not invent new issues or new actions. "
    "For each issue give: a plain-English summary, what the human should check first, and which of the "
    "available_actions you would recommend (or 'keep' when it is ambiguous). When unsure, recommend 'keep' "
    "and say what information would settle it. Reply with JSON only: "
    '{"<issue id>": {"summary": str, "check_first": str, "recommended_action": str}}.'
)


def enrich(issues: list[Issue], df: pd.DataFrame, context: dict | None = None,
           privacy: str = "schema", client=None, model: str = DEFAULT_MODEL, learning: bool = False) -> str:
    """Attach commentary to issues. Returns 'ai' if the LLM was used, else 'offline'."""
    if privacy == "none" or client is None or not issues:
        for i in issues:
            l = lesson(i)
            i.note = f"{l['what']} {l['why_it_matters']}".strip()
        return "offline"
    payload = masked_summary(df, issues, context, privacy)
    ask = json.dumps(payload)
    if learning:
        ask += "\nAudience: a beginner. Explain the reasoning and the consequence of each decision."
    try:
        resp = client.messages.create(model=model, max_tokens=2000, system=SYSTEM,
                                      messages=[{"role": "user", "content": ask}])
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip())
    except Exception:
        return enrich(issues, df, context, "none", None)
    for i in issues:
        d = data.get(i.id) or {}
        i.note = " ".join(x for x in (d.get("summary"), d.get("check_first")) if x)
        rec = d.get("recommended_action")
        valid = {a.key for a in i.actions}
        i.ai_recommendation = rec if rec in valid else None   # can only choose existing actions
        if not i.note:
            l = lesson(i)
            i.note = f"{l['what']} {l['why_it_matters']}".strip()
    return "ai"
