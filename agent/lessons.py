"""Guided practice for Learning mode. Each lesson has: a concept, a task on the built-in sample file,
a hint, a quiz question, and a checker that looks at the cleaning session to see whether the task is done.

The lessons only make sense on samples/messy_customers.xlsx (the problems are planted in it on purpose).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from .utils import is_placeholder, norm_ws

SAMPLE_NAME = "messy_customers.xlsx"
CHOOSE = "- choose an answer -"


@dataclass
class Lesson:
    id: str
    title: str
    concept: str
    task: str
    hint: str
    check: Callable            # (session) -> bool
    question: str
    options: list
    answer: int                # index in options
    why: str


def _logged(s, issue_prefix, *action_keys):
    return any(e["issue"].startswith(issue_prefix) and (not action_keys or e["action_key"] in action_keys) for e in s.log)


def _no_empty_rows(s):
    return not s.df.isna().all(axis=1).any()


def _no_padding(s):
    for c in ("name", "city"):
        if c in s.df.columns and any(isinstance(v, str) and v != norm_ws(v) for v in s.df[c].dropna()):
            return False
    return True


def _no_placeholders(s):
    return not any(is_placeholder(v) for c in ("plan", "city", "salary") if c in s.df.columns for v in s.df[c].dropna())


def _cities_consistent(s):
    if "city" not in s.df.columns:
        return False
    vals = {norm_ws(v).lower() for v in s.df["city"].dropna() if not is_placeholder(v)}
    return 0 < len(vals) <= 5


def _salary_numeric(s):
    return "salary" in s.df.columns and pd.api.types.is_numeric_dtype(s.df["salary"])


def _dates_real(s):
    return "signup_date" in s.df.columns and pd.api.types.is_datetime64_any_dtype(s.df["signup_date"])


def _no_duplicates(s):
    norm = s.df.apply(lambda c: c.map(lambda x: norm_ws(x).lower() if isinstance(x, str) else x))
    return not (norm.duplicated() & ~s.df.isna().all(axis=1)).any()


def _outliers_reviewed(s):
    return _logged(s, "outliers:salary")       # any decision counts: keep, edit, cap or blank


def _ages_valid(s):
    a = s.df.get("age")
    return a is not None and pd.api.types.is_numeric_dtype(a) and bool(a.dropna().between(0, 120).all())


def _dates_in_order(s):
    d = s.df
    if not {"start_date", "end_date"} <= set(d.columns):
        return False
    ok = pd.to_datetime(d["end_date"], errors="coerce") >= pd.to_datetime(d["start_date"], errors="coerce")
    return bool(ok[d["start_date"].notna() & d["end_date"].notna()].all())


LESSONS = [
    Lesson("empty", "1. Empty rows", "Completely empty rows carry no information. They usually appear when a spreadsheet is exported.",
           "Remove the 2 empty rows. (Tab 2 -> 'Empty rows / columns'. This is a Safe fix.)",
           "Use 'Apply safe fixes only', or open the problem and choose 'Remove empty rows and columns'.",
           _no_empty_rows, "Why is removing empty rows rated 'Safe'?",
           ["It never changes or loses real values", "It is the fastest fix", "Excel requires it"], 0,
           "Safe means no real information can be lost. There is nothing in an empty row to lose."),
    Lesson("spaces", "2. Hidden spaces", "'Hyderabad ' (with a trailing space) is a different value from 'Hyderabad' for a computer. Grouping and lookups silently break.",
           "Trim the extra spaces in the name and city columns.",
           "The 'Extra spaces' problem has a Safe fix.",
           _no_padding, "A pivot table shows 'Pune' and 'Pune ' as two rows. What is the cause?",
           ["A trailing space makes them different values", "Excel is buggy", "The data is encrypted"], 0,
           "Spaces are invisible but count as characters. Trimming them is lossless, which is why it is Safe."),
    Lesson("placeholders", "3. Placeholders are not real missing values", "'N/A', '-' and 'unknown' look like values but mean 'no value'. They break averages and type detection.",
           "Convert the placeholder text in the plan, city and salary columns into real missing values.",
           "Open each 'Placeholder text' problem and choose 'Convert to real missing values'. This needs your approval.",
           _no_placeholders, "When should 'N/A' NOT be converted to a missing value?",
           ["When it is a real answer, like 'not applicable' on a survey", "Never. Always convert it", "Only in numeric columns"], 0,
           "Code cannot know what 'N/A' means in your data, so a human approves this change."),
    Lesson("spelling", "4. Same thing, different spelling", "'Hyderabad', 'hyderabad' and 'HYDERABAD' are one city. Counting by city would split it into several groups.",
           "Make the city names consistent.",
           "Open 'Inconsistent spellings', read the mapping, then approve it. Check each guess before you approve.",
           _cities_consistent, "The agent suggests 'Hyd' -> 'Hyderabad'. Is that always right?",
           ["No. It is a guess, so a human should confirm", "Yes. Abbreviations are always the full word", "Yes, if the agent is confident"], 0,
           "Case differences are safe to match. Abbreviations and typos are guesses, so they need approval."),
    Lesson("numbers", "5. Numbers stored as text", "Salaries like '60,000' or '₹55,000' are text. You cannot sum, average or sort them correctly.",
           "Convert the salary column to numbers.",
           "First check the placeholders in salary, then use 'Convert column to numbers'.",
           _salary_numeric, "Why should you look at unreadable values BEFORE converting a column to numbers?",
           ["They become empty during conversion, so you may lose information", "Conversion is slow", "They crash the program"], 0,
           "Anything that cannot be read as a number turns into a missing value. Check what is being lost first."),
    Lesson("dates", "6. Dates stored as text", "Dates as text cannot be sorted or filtered by period. Different formats in one column are risky.",
           "Convert signup_date to real dates.",
           "Read the day/month note in the problem, then approve the conversion.",
           _dates_real, "What does 03/04/2024 mean?",
           ["3 April or 4 March, depending on whether the data is day-first", "Always 3 April", "Always 4 March"], 0,
           "That is why the sidebar has a 'day-first' setting and the report records the assumption."),
    Lesson("duplicates", "7. Duplicates: delete or keep?", "Repeated rows inflate counts and sums. But two identical purchases can be real.",
           "Remove the 6 repeated rows.",
           "This is 'Never automatic': pick the delete option and tick the confirmation box.",
           _no_duplicates, "A dataset has no ID column and 12% of its rows are identical. What should you do first?",
           ["Check whether identical rows can be different real records", "Delete them all immediately", "Ignore it"], 0,
           "Without an ID you cannot tell a repeat from a coincidence. Deleting is permanent, so confirm first."),
    Lesson("outliers", "8. Outliers: error or signal?", "A value far from the rest could be a typo (an extra zero) or your most important customer.",
           "Look at the salary outliers and make a decision: keep them, fix a value by typing, or cap them. Do not delete without a reason.",
           "Convert salary to numbers first (lesson 5). Then open the 'Outliers' problem for salary.",
           _outliers_reviewed, "A salary of 6,000,000 appears among values around 60,000. What is the right next step?",
           ["Check the source. It may be a typo or a real value", "Delete it, it is obviously wrong", "Replace it with the average"], 0,
           "Deleting a real value hides important data, and keeping a typo distorts averages. Investigate."),
    Lesson("impossible", "9. Impossible values", "Some values cannot be true (age -3, age 250). Unlike outliers, these are almost certainly errors.",
           "Fix the 2 impossible ages (type a correction, or blank them).",
           "Open 'Values outside the valid range'. You can edit the cells directly in the table.",
           _ages_valid, "Why is blanking an impossible age rated 'Never automatic'?",
           ["It changes a number, so a human must confirm", "It is slow", "It deletes the whole row"], 0,
           "Even obvious errors should be confirmed. The real age may be recoverable from the source."),
    Lesson("order", "10. Dates in impossible order", "An end date before the start date means swapped values or a typo.",
           "Fix the 3 rows where end_date is earlier than start_date.",
           "Open the problem, check the file rows shown, and correct the dates in the table.",
           _dates_in_order, "Can code safely fix a reversed pair of dates?",
           ["No. Which one is wrong needs a human check against the source", "Yes, always swap them", "Yes, delete the earlier one"], 0,
           "Either date might be the wrong one, so the agent only shows you the rows."),
]


def is_sample(session) -> bool:
    return session.meta.get("source_name") == SAMPLE_NAME


def status(session) -> dict:
    """lesson id -> task done (True/False). Never raises: a failing check counts as 'not done'."""
    out = {}
    for lesson in LESSONS:
        try:
            out[lesson.id] = bool(lesson.check(session))
        except Exception:
            out[lesson.id] = False
    return out
