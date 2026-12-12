# Project guide: understand it well enough to present it

You will be asked "how does it work?" in interviews. Read this once slowly, then open each file and find the things described here.

## The idea in one paragraph

Data cleaning is risky because some odd values are errors and some are real. So the agent never trusts its own guess. **Code finds problems, every possible fix gets a risk level, and a human approves anything risky.** Every change is logged, so the whole cleaning can be audited and repeated.

## How one click flows through the code

```
You upload a file
   -> loader.py        reads it (and keeps "N/A" visible instead of hiding it)
You click "Scan"
   -> profiler.py      runs the checks, returns a list of Issue objects
   -> explainer.py     adds explanations (offline, or optional AI on masked data)
   -> app.py           shows each Issue with its options and risk levels
You fix cells directly in the table and click "Save my edits"
   -> ui_logic.py      works out which cells you changed
   -> cleaner.py       apply_manual_edits(): all-or-nothing, logged, verified, added to the exported script
You choose actions and click "Apply"
   -> cleaner.py       applies them to a COPY, logs each step, re-checks each fix
You open tab 3
   -> report.py        builds the Excel report; cleaner.to_script() builds the Python script
```

## What each file does

| File | Job | Your practice code equivalent |
|---|---|---|
| `agent/models.py` | The `Issue` form and the three `Risk` levels | Your `models.py` (the same idea) |
| `agent/loader.py` | Reads CSV/Excel without hiding problems | Your `load_file` with `keep_default_na=False` |
| `agent/profiler.py` | All detection checks | `find_extra_spaces`, `find_placeholders`, `find_numbers_as_text`, `find_spelling_variants` + `find_abbreviations`, `find_duplicate_rows`, `find_out_of_range`, and `run_all_checks` |
| `agent/cleaner.py` | Applies fixes, keeps the log, verifies, writes the script | Not written yet in your practice code (this is the next step you would have built) |
| `agent/explainer.py` | Beginner lessons, optional AI comments | Not in your practice code |
| `agent/report.py` | Excel report | Not in your practice code |
| `agent/quality.py` | The 0-100 quality score from four simple parts | Not in your practice code |
| `agent/lessons.py` | 10 guided lessons whose tasks are checked automatically | Not in your practice code |
| `agent/excel_io.py` | Writes the highlighted Excel copy and the cleaned file in your original layout, and saves safely (new file, or overwrite with backup) | Not in your practice code |
| `agent/ui_logic.py` | Small helpers for the screen: file row numbers, Excel column letters, the editable table, detecting what you typed | Not in your practice code |
| `app.py` | The web interface (Streamlit) | Not in your practice code |
| `cli.py` | The same agent in the terminal | Not in your practice code |
| `tests/` | Automatic checks that the agent behaves | Not in your practice code |

If you want to keep learning by building, take any `check_*` function in `profiler.py`, hide it, and rewrite it yourself from the description. Then compare. That is the fastest way to really learn it.

## Words you should be able to explain

- **DataFrame:** a table in pandas. `df`.
- **Issue:** one found problem: type, column, rows, evidence, possible causes, available actions.
- **Risk tier:** Safe (cosmetic, lossless), Needs approval (changes a value), Never automatic (deletes or blanks data).
- **Verification:** after each fix, the same check is run again to see if the issue is really gone.
- **Session state:** how Streamlit remembers things between clicks. Streamlit re-runs the whole script on every click.
- **Masked summary:** what the optional AI sees: column names, types, counts. Never cell values.

## How to add a new check (this is how you grow the project)

Example: flag negative values in a column called `quantity`.

1. In `agent/profiler.py`, write a function `check_something(df, ctx, meta, dayfirst)` that returns a list of `Issue(...)` objects. Copy `check_constants` as a template, it is the shortest one.
2. Add the function to the `CHECKS` tuple, and add its issue kind to `KIND_CHECK` (so fixes can be verified).
3. Add a plain-language name in `models.py` (`KIND_LABELS`) and, for learning mode, a lesson in `explainer.py` (`LESSONS`).
4. Add a test in `tests/test_core.py` that proves it finds your planted problem. Run all tests.

## Interview questions you should be ready for

**1. Why not let the AI clean everything?** Because the hard cases are ambiguous: a value 100 times bigger than the rest could be a typo or your best customer. A model can be confidently wrong. So code detects, the AI (optional) only explains, and a human approves risky changes.

**2. How do you stop the AI from hallucinating?** It never does the cleaning or the detection. It can only comment on issues the code already found, and it can only choose among actions that already exist. After every fix, the check runs again to verify.

**3. What about privacy?** Cleaning runs locally. The optional AI sees only column names, types and counts, never values. The hosted demo is for sample data only.

**4. How do you make results reproducible?** The original is never modified, every step is logged, and the app exports a Python script that repeats every change. A test checks that the script gives the same result as the session.

**5. Why three risk levels?** Risk depends on how bad it is if the fix is wrong and whether it can be undone. Three levels is enough to drive different behaviour: apply in bulk, ask first, require explicit confirmation.

**6. How do you detect outliers?** Values beyond 3 times the interquartile range. I chose IQR over standard deviation because one huge value inflates the standard deviation and hides itself. The agent also notes when a value is almost exactly 10, 100 or 1000 times the typical one, which suggests an extra-zero typo. It never deletes outliers on its own.

**7. How is it tested?** Unit-style tests on a dataset with planted problems; tests that the original data is never modified; tests that risky actions need confirmation; a test that the generated script reproduces the session; and a smoke test of the web app with a stand-in for Streamlit. I also broke the app on purpose to confirm the tests catch it.

**8. What are its limits?** Typo and abbreviation matching is heuristic. Outlier detection looks at one column at a time. It cannot learn *why* data is missing. It does not connect live to an open Excel file. Those are the next versions.

**9. What would you build next?** Charts and exploratory analysis, a local language model for the explanations, a live Excel connection, and a guided learning curriculum.

**10. Can users correct data by hand?** Yes. Each problem shows its exact file rows and columns, and an editable table. Typed corrections go through the same audited path as automatic fixes: validated first (all-or-nothing), logged, re-checked, highlighted in the report, and included in the exported script. The original file is never modified.

**11. Did you test on real data?** Yes, on 12 public datasets. The most useful result was the false alarms: skewed price data produced dozens of fake outliers, a standardized `age` column was called "impossible", Titanic's identical-looking passengers were called duplicates, and two-digit-year dates were called "mixed formats". I fixed each one and added a regression test, so they cannot come back. Say this in an interview: testing only on data you made yourself proves very little.

**12. How does undo work?** Every fix works on a copy and never changes a table in place, so before each step the session just keeps a reference to the previous table. That costs almost no memory. Steps applied by one click are grouped, so one undo reverses the whole click, including the log, the highlighted cells and the exported script.

**13. What does the quality score mean?** Four parts, each 0-100, averaged: completeness (cells filled), uniqueness (rows not repeated), consistency (no formatting problems), validity (no impossible values or outliers). It is deliberately simple and transparent, meant for before/after comparison, not as a scientific measure.

**14. How does it write back into the user's file safely?** Four rules. (1) A hosted app never gets this feature: it only turns on with an environment variable that the local launcher sets, so a public server can never read or write files. (2) The default is a new file next to the original; overwriting needs a tick box and always makes a backup first. (3) The file is read once into memory, so saving over it does not look like a "new" file and reset the session. (4) If the sheet has formulas or merged cells, it builds a fresh workbook instead of rewriting the user's layout. A test removes each rule on purpose and checks that something fails.

**15. What was the hardest bug?** A good honest answer: the duplicate-row detector ignored empty rows but the delete action did not, so it removed one more row than it reported. A test caught it, and I made the action use the same rule as the detector.

A second real one: when the project owner ran the tests on Windows, a CSV test failed. Windows ends lines with two characters and my code wrote a mix of styles into the cleaned file. I reproduced it first, fixed the code so the output always matches the original file's style, and changed the tests to cover both styles. Lesson: test on the operating system your users have.

## Honest limits of the tests (so you can speak truthfully)

- The real-data check mostly tests false alarms, because those datasets are fairly clean. The planted-problem sample tests that real problems are found.

- The web page was smoke-tested with a stand-in for Streamlit, not in a real browser during development. Run it yourself (`streamlit run app.py`) and report anything odd.
- Development used pandas 3.0; your computer has pandas 2.3. Both should work. If you see an error, send it.
