"""Command-line version of the agent: scan -> explain -> you decide -> apply -> verify -> report.

Examples
  python cli.py samples/messy_customers.xlsx                      # analyst mode (you approve each fix)
  python cli.py samples/messy_customers.xlsx --mode learning      # explains why, asks you to guess first
  python cli.py data.csv --context context.json --ai schema      # use the LLM (needs ANTHROPIC_API_KEY)
  python cli.py data.csv --auto-safe                              # only apply safe fixes, no questions

context.json (optional) tells the agent what columns mean:
  {"age": {"description": "customer age in years", "min": 18, "max": 100},
   "customer_id": {"unique": true},
   "plan": {"allowed": ["Basic", "Pro", "Premium"]}}
"""
from __future__ import annotations

import argparse
import json
import os
import warnings

from agent import CleaningSession, export_report, load_file
from agent.explainer import enrich, lesson, make_client, predict_options
from agent.models import RISK_LABEL, Risk

warnings.simplefilter("ignore")
TAG = {"safe": "[safe]", "needs_approval": "[needs approval]", "never_automatic": "[NEVER AUTOMATIC]"}


def show_issue(n, total, issue, mode):
    print(f"\n{'=' * 78}\n({n}/{total})  {issue.label.upper()}   column(s): {', '.join(map(str, issue.columns)) or 'whole table'}")
    print(f"severity: {issue.severity}   confidence: {issue.confidence:.0%}   rows affected: {len(issue.rows)}")
    print(f"found:    {issue.evidence}")
    if issue.examples:
        print(f"examples: {'; '.join(issue.examples[:5])}")
    if issue.explanations:
        print("possible causes:")
        for e in issue.explanations:
            print(f"  - {e}")
    if issue.note:
        print(f"note:     {issue.note}")
    if mode == "learning":
        l = lesson(issue)
        print(f"lesson:   why it matters: {l['why_it_matters']}\n          if ignored: {l['consequence_if_ignored']}")
    print("options:")
    for k, a in enumerate(issue.actions, 1):
        star = "  <- suggested" if a.key == (issue.ai_recommendation or issue.recommended) else ""
        print(f"  {k}) {a.label} {TAG[a.risk.value]}{star}")
    print("  s) skip for now     q) finish and export")


def guess_step(issue, kinds):
    """Learning mode: guess the problem type from the examples before the answer is revealed."""
    opts = predict_options(issue, kinds)
    print(f"\n--- Your turn: column(s) {', '.join(map(str, issue.columns)) or 'table'} ---")
    if issue.examples:
        print(f"Look at these values: {'; '.join(issue.examples[:5])}")
    for i, o in enumerate(opts, 1):
        print(f"  {i}) {o}")
    ans = input("What problem do you think this is? (number, Enter to skip) ").strip()
    if ans.isdigit() and 1 <= int(ans) <= len(opts):
        print("Correct!" if opts[int(ans) - 1] == issue.label else f"Not quite. It is: {issue.label}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--sheet")
    ap.add_argument("--mode", choices=["analyst", "learning"], default="analyst")
    ap.add_argument("--context", help="JSON file describing the columns")
    ap.add_argument("--ai", choices=["none", "schema", "stats"], default="none",
                    help="LLM commentary using a privacy-masked summary (default: none = fully offline)")
    ap.add_argument("--month-first", action="store_true", help="treat 03/04/2024 as March 4 (default: day-first)")
    ap.add_argument("--auto-safe", action="store_true", help="apply only safe-tier fixes and export, no questions")
    ap.add_argument("--out", default="output")
    args = ap.parse_args()

    df, meta = load_file(args.file, sheet=args.sheet)
    ctx = json.load(open(args.context)) if args.context else {}
    s = CleaningSession(df, ctx, meta, dayfirst=not args.month_first)
    client = make_client() if args.ai != "none" else None
    if args.ai != "none" and client is None:
        print("(No ANTHROPIC_API_KEY / SDK found, running offline with built-in explanations.)")
    print(f"Loaded {meta['source_name']}: {len(df)} rows x {df.shape[1]} columns. Original file will not be modified.")

    if args.auto_safe:
        for e in s.apply_safe():
            print(f"  applied (safe): {e['label']}: {e['examples'][:70]}")
        pending = s.scan()
        print(f"{len(pending)} issue(s) still need a human decision (listed in the report).")
    else:
        for rnd in range(1, 6):
            issues = s.scan()
            if not issues:
                print("\nNo more issues found.")
                break
            enrich(issues, s.df, ctx, args.ai, client, learning=args.mode == "learning")
            print(f"\n##### Round {rnd}: {len(issues)} issue(s) found #####")
            decisions, confirmed, quit_ = [], set(), False
            kinds = [i.kind for i in issues]
            for n, issue in enumerate(issues, 1):
                if args.mode == "learning":
                    guess_step(issue, kinds)
                show_issue(n, len(issues), issue, args.mode)
                while True:
                    ch = input("your choice: ").strip().lower()
                    if ch == "s":
                        break
                    if ch == "q":
                        quit_ = True
                        break
                    if ch.isdigit() and 1 <= int(ch) <= len(issue.actions):
                        a = issue.actions[int(ch) - 1]
                        if a.risk is Risk.NEVER_AUTOMATIC:
                            if input(f"  '{a.label}' removes or blanks data. Type YES to confirm: ").strip() != "YES":
                                print("  not confirmed.")
                                continue
                            confirmed.add(issue.id)
                        decisions.append((issue, a.key))
                        break
                    print("  please enter an option number, s or q")
                if quit_:
                    break
            for e in s.apply_many(decisions, approved_by="human", confirmed=confirmed):
                status = {True: "verified fixed", False: "NOT fully fixed", None: "reviewed"}[e["resolved"]]
                print(f"  done: {e['label']} / {e['action']} ({status})")
            if quit_ or not decisions:
                break

    os.makedirs(args.out, exist_ok=True)
    xlsx = export_report(s, os.path.join(args.out, "cleaned_report.xlsx"))
    script = os.path.join(args.out, "cleaning_script.py")
    open(script, "w", encoding="utf-8").write(s.to_script())
    print(f"\nSaved:\n  {xlsx}   (cleaned data + change log + issues + removed rows)\n  {script}   (reproduces every change)")


if __name__ == "__main__":
    main()
