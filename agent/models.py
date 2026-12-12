"""Data structures shared by the whole agent.

Key idea: every problem the profiler finds becomes an `Issue` record that keeps
ambiguity visible (several possible explanations, a confidence level, and a risk
tier on every suggested action) instead of hiding it behind one confident fix.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Risk(str, Enum):
    SAFE = "safe"                        # lossless / cosmetic; may be applied in bulk (still logged)
    NEEDS_APPROVAL = "needs_approval"    # changes values; a human approves each one
    NEVER_AUTOMATIC = "never_automatic"  # deletes data or blanks numbers; explicit confirmation


RISK_LABEL = {
    Risk.SAFE: "Safe",
    Risk.NEEDS_APPROVAL: "Needs approval",
    Risk.NEVER_AUTOMATIC: "Never automatic",
}

# Plain-language names, also used for the "guess the problem" step in learning mode.
KIND_LABELS = {
    "empty_rows_cols": "Empty rows / columns",
    "sheet_structure": "Messy sheet structure",
    "whitespace": "Extra spaces",
    "placeholders": "Placeholder text instead of real missing values",
    "numeric_as_text": "Numbers stored as text",
    "date_as_text": "Dates stored as text",
    "inconsistent_categories": "Inconsistent spellings of the same category",
    "missing_values": "Missing values",
    "duplicate_rows": "Duplicate rows",
    "key_duplicates": "Duplicate IDs with different data",
    "out_of_range": "Values outside the valid range",
    "invalid_category": "Values not in the allowed list",
    "outliers": "Outliers",
    "date_order_violation": "Dates in impossible order",
    "constant_column": "Column with a single value",
    "check_error": "A check could not run",
}


@dataclass
class Action:
    key: str
    label: str
    risk: Risk
    params: dict[str, Any] = field(default_factory=dict)


def keep_action() -> Action:
    return Action("keep", "Keep as is (mark as reviewed)", Risk.SAFE)


@dataclass
class Issue:
    kind: str
    columns: list[str]
    severity: str                                   # low | medium | high
    rows: list = field(default_factory=list)        # index labels of affected rows
    evidence: str = ""                              # counts / percentages only, never raw values
    explanations: list[str] = field(default_factory=list)  # possible causes
    actions: list[Action] = field(default_factory=list)
    confidence: float = 0.6
    recommended: str = "keep"
    examples: list[str] = field(default_factory=list)      # raw values: stay on this machine
    order: int = 50                                 # processing order (structure -> text -> types -> ...)
    note: str = ""                                  # optional AI commentary
    ai_recommendation: str | None = None
    meta: dict = field(default_factory=dict)       # extra details (e.g. which earlier row a duplicate repeats)

    @property
    def id(self) -> str:
        return f"{self.kind}:{'|'.join(map(str, self.columns)) or '*'}"

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    def get_action(self, key: str) -> Action:
        for a in self.actions:
            if a.key == key:
                return a
        raise KeyError(f"Issue {self.id} has no action '{key}'")

    def to_record(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "label": self.label,
            "columns": [str(c) for c in self.columns], "severity": self.severity,
            "confidence": self.confidence, "rows_affected": len(self.rows),
            "evidence": self.evidence, "explanations": list(self.explanations),
            "actions": [a.key for a in self.actions],
        }


SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
