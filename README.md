# Data Cleaning Agent

An AI-assisted data cleaning tool built around one idea: **inconsistent data can't be safely deleted or auto-fixed, because you don't know whether it is an error or a real signal.** So the agent finds problems with code, explains the possible causes, and a human decides.

Two modes:
- **Analyst mode**: concise, works locally, you approve every fix.
- **Learning mode**: explains *why* each step matters and what happens if you skip it, and asks you to guess the problem before it reveals the answer.

## Quick start

```bash
pip install -r requirements.txt
python samples/make_messy_data.py          # creates samples/messy_customers.xlsx (known planted problems)
streamlit run app.py                       # web interface (use the "Try it with sample data" button)
python cli.py samples/messy_customers.xlsx # or the terminal version (add --mode learning)
```

Output: a cleaned Excel report (cleaned data with changed cells highlighted, change log, issues found, removed rows) and a Python script that reproduces every change.

**Tests** (all should print only `PASS`):

```bash
python tests/test_core.py        # safety rules, undo, preview, quality score, script reproduces the session, report
python tests/test_checks.py      # every check: finds the problem AND stays quiet when it should
python tests/test_lessons.py     # the guided lessons
python tests/test_excel_io.py    # highlighted copy, cleaned file in your layout, safe saving and backups
python tests/test_ui_logic.py    # helper functions behind the screen
python tests/test_app_smoke.py   # the web app's logic, driven through realistic clicks
python tests/real_world_check.py # optional: run on real public datasets (needs scikit-learn and seaborn)
```

**More docs:** `DEPLOY_GUIDE.md` (GitHub + free hosting, step by step), `PROJECT_GUIDE.md` (how the code works, how to extend it, interview questions).

## How each design concern is handled

| Concern | Design |
|---|---|
| AI makes wrong decisions on ambiguous data | Three risk tiers on every action: **Safe** (trim spaces), **Needs approval** (change values), **Never automatic** (delete rows, blank numbers; needs explicit confirmation). Outliers default to "keep". |
| Hallucination | Detection is rule-based code. The AI only explains and can only choose among actions that already exist. After every fix, the relevant check re-runs and the log records whether the issue is truly gone. |
| No business context | Optional column context (description, valid range, unique, allowed values) raises confidence and enables rule checks. |
| Privacy | Cleaning runs locally. The optional AI layer sees only column names, types, null %, and evidence text; never cell values, examples or sample rows. `--ai none` is fully offline. |
| Reproducibility | Original file is never modified; every step is logged and exported as a runnable script; removed rows are kept in the report. |
| Learning vs automation | In learning mode you guess the problem type first; nothing is applied until you choose. |
| Large files | Detection is vectorised pandas over the whole file, not limited by what an AI can read. |
| Cost | Little data goes to the AI and it is optional. |

## Connecting your Excel file

| What you want | How |
|---|---|
| See every problem cell inside the table, in the app | Tab 2, "Dataset map" (colored by severity, with Excel column letters and file row numbers) |
| See the problems inside Excel itself | Tab 2, "Open the problems in Excel": a copy with colored cells, a note on each cell, and a "Problems (agent)" sheet |
| Get the cleaned data back in your file's own layout | Tab 3 download. Other sheets, titles and formatting around the table are kept |
| Write the cleaned data straight into your file | **Local mode only** (below). Saves as a new file by default, or overwrites with an automatic backup |

**Local mode.** Start the app with `run_local.bat` (Windows) or `run_local.sh` (Mac/Linux). It sets `DCA_LOCAL=1`, which adds a box to open a file by its path and the "Save into your file" buttons. A hosted app never has this switch, so it can never read or write files on the server. The file is read once when you open it, so saving over it does not restart your session.

Limits to know: Excel locks a file that is open, so close it before saving over it. Charts, images and pivot tables inside a workbook may not survive being rewritten (the backup keeps your original). If the sheet has merged cells or formulas, or is an old `.xls`, the app builds a fresh workbook instead of reusing your layout. Anything in the sheet's used range counts as data, including notes typed below a table, so the app warns when there are empty rows in the middle. A true live link to a workbook that is open on screen needs Excel plus a different tool (xlwings) and is not included.

## Features at a glance

- **Review problems** with exact file rows and Excel column letters, and an editable table to fix cells in place
- **Preview before applying**: "this will change 65 cells", with before/after examples
- **Undo** the last click (everything applied by one click undoes together)
- **Data quality score** (0-100) with a before/after chart, also written into the Excel report
- **Learning mode**: guess-first on every problem, plus 10 guided lessons with tasks checked automatically
- **Severity filter**, so a file with many small problems stays readable
- **Audit trail**: change log, removed rows, and a Python script that repeats every step

## Review screen: where the problem is, and fixing it in place

For every problem the app shows the column (with its Excel letter) and the real file row numbers, plus a small table of the affected rows. For problems fixed by typing (missing values, impossible values, outliers, bad spellings, and so on) that table is editable: type the correct value, press **Save my edits**, and the change is logged, verified and highlighted in the report. Edits go into the cleaned copy. The original file is never modified, because a web app cannot (and should not) overwrite your file.

## What it detects

Empty rows/columns, extra spaces, placeholder text (N/A, -, unknown), numbers stored as text, dates stored as text (mixed formats, day/month ambiguity), inconsistent category spellings (case, typos, abbreviations), missing values, duplicate rows, duplicate IDs, impossible values (by your ranges or name-based assumptions), outliers (3x IQR, with extra-zero / unit-mismatch hints), end-before-start dates, constant columns, messy Excel structure (merged cells, formulas, shifted header).

## Project layout

```
agent/profiler.py    detection checks -> Issue records
agent/cleaner.py     applies approved actions, audit log, per-step verification, script export
agent/explainer.py   lessons (learning mode), privacy-masked summary, optional LLM commentary
agent/report.py      Excel audit report
agent/loader.py      CSV/Excel loading (keeps "N/A" visible instead of hiding it)
agent/excel_io.py    highlighted Excel copy, cleaned file in the original layout, safe saving
agent/ui_logic.py    small testable helpers for the screen
agent/quality.py     the 0-100 quality score
agent/lessons.py     guided lessons for Learning mode
app.py / cli.py      web (Streamlit) and terminal interfaces
run_local.bat / .sh  start the app in local mode (open files by path, save back into them)
tests/               end-to-end, helper, and web-app smoke tests
.streamlit/          hosting configuration
```

## Tested on real data

Besides the planted-problem sample, `tests/real_world_check.py` runs the agent on 12 public datasets (iris, wine, breast cancer, diabetes, titanic, penguins, tips, diamonds, planets, mpg, and two stock-price files). Most are fairly clean, so this mainly tests for **false alarms**. What it found and what I changed:

| Finding on real data | Fix |
|---|---|
| Skewed columns (prices, planet distances) produced dozens of outlier alarms | Right-skewed columns are judged on a log scale. Real typos (diamonds' impossible `y`/`z` sizes) are still caught |
| Standardized data in `diabetes` had 202 "impossible ages" | Name-based range guesses only apply when 95% of values already fit them. Your own ranges always apply |
| Titanic had 107 "duplicates" that are different passengers | Without an ID column, duplicate rows get low confidence, a warning, and "keep" as the suggestion |
| `msft.csv` (2-digit years) was reported as mixed date formats | Formats are compared by shape, not by a fixed list |
| `Stocks.csv` has a comment line above the header | CSV header detection |
| `Niger` and `Nigeria`, or `Grade 1` and `Grade 2`, could be merged as typos | Abbreviation matching limited to 3-4 letters; values differing only by a digit are never merged |

Results are stable after the fixes: wine and diabetes report nothing; iris reports its one real duplicate row; mpg reports exactly its 6 missing horsepower values.

## Known limitations (be upfront about these in interviews)

- Category matching for typos/abbreviations is heuristic (similarity + prefix rules) and always needs approval.
- Outlier detection is univariate; it does not find anomalies that only appear across several columns.
- Missing-value suggestions don't test *why* data is missing.
- Date handling assumes day-first unless changed (visible in the sidebar and in the report).
- No live link to a workbook that is open on screen. The app reads the file once and writes it back when you ask.
- The Excel features were tested with files written by openpyxl, not with Microsoft Excel itself.
- The hosted version is a demo for sample data. Run locally for private data.
- Not yet covered: feature engineering, EDA, visualisation (next versions).

## Roadmap

1. Learning-mode curriculum: guided exercises on the sample datasets.
2. Optional local model (e.g. via Ollama) so even the explanation layer never leaves the machine.
3. Live Excel connection (xlwings) on top of the same engine.
4. EDA and visualisation modules, then feature engineering.
