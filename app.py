"""Data Cleaning Agent: web interface.   Run locally with:  streamlit run app.py

Layout: three tabs.  1 Overview -> 2 Review problems -> 3 Result & downloads.
Nothing is changed until YOU pick an action and press Apply. Your original file is never modified.
All cleaning logic lives in the `agent/` package; this file only draws the screen.
"""
import hashlib
import io
import os
import warnings

import pandas as pd
import streamlit as st

from agent import CleaningSession, load_file
from agent import excel_io, lessons
from agent import ui_logic as ui
from agent.explainer import enrich, lesson, make_client, predict_options
from agent.models import RISK_LABEL, Risk

warnings.simplefilter("ignore")
st.set_page_config(page_title="Data Cleaning Agent", page_icon="🧹", layout="wide")

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "samples", "messy_customers.xlsx")
LATER = "Decide later (no change)"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ss = st.session_state
# "Local mode" is switched on by run_local.bat / run_local.sh. It lets the app open a file by its path and save
# back into it. A hosted app never has this switch, so it can never read or write files on the server.
LOCAL = os.environ.get("DCA_LOCAL") == "1"


@st.cache_data(show_spinner=False)
def load_cached(name, data, sheet):
    return load_file(io.BytesIO(data), name=name, sheet=sheet)


def cached(name, key, build):
    """Build something expensive (a file to download) only when the data changed."""
    if ss.get(name + "_key") != key:
        ss[name] = build()
        ss[name + "_key"] = key
    return ss[name]


def reset():
    for k in ("s", "issues", "results", "ai_used", "report", "report_key", "csv", "csv_key", "ver"):
        ss.pop(k, None)


def undo_and_refresh(s):
    undone = s.undo_last()
    ss.results = []
    refresh(privacy, mode == "Learning")
    ss.notice = f"Undid {len(undone)} step(s): " + "; ".join(e["action"] for e in undone[:4])
    st.rerun()


def refresh(privacy, learning):
    """Scan the current data (this is the slow step, so it only runs on demand)."""
    s = ss.s
    issues = s.scan()
    client = make_client() if privacy != "none" else None
    ss.ai_used = enrich(issues, s.df, s.context, privacy, client, learning=learning) == "ai"
    ss.issues = issues
    ss.ver = ss.get("ver", 0) + 1      # new data -> editors below start fresh


# ------------------------------------------------------------------ sidebar
st.sidebar.title("🧹 Data Cleaning Agent")
mode = st.sidebar.radio(
    "Mode", ["Analyst", "Learning"],
    help="Analyst: concise, you approve every fix. Learning: explains why each step matters and asks you to guess first.")
ai_level = st.sidebar.selectbox(
    "AI commentary", ["Off (fully offline)", "Schema only", "Schema + stats"],
    help="Cleaning is always done by code. The optional AI only explains issues, and never receives cell values.")
dayfirst = st.sidebar.checkbox("Dates are day-first (DD/MM/YYYY)", value=True,
                               help="Changing this restarts the session, because it changes how dates are read.")
privacy = {"Off (fully offline)": "none", "Schema only": "schema", "Schema + stats": "stats"}[ai_level]
if LOCAL:
    st.sidebar.success("Local mode: you can open a file from this computer and save the cleaned data back into it "
                       "(a backup is made first). Nothing leaves your machine.")
else:
    st.sidebar.info("Your original file is never modified. If this app is hosted online, do not upload private or sensitive data.")

st.title("🧹 Data Cleaning Agent")
st.caption("Finds problems in your data with code, explains them, and lets **you** decide what happens. Every change is logged.")

# ------------------------------------------------------------------- source
up = st.file_uploader("Upload a CSV or Excel file", type=["csv", "tsv", "txt", "xlsx", "xlsm", "xls"])
src_path = None
if LOCAL:
    typed = st.text_input("Or open a file straight from this computer (paste its full path)", key="local_path",
                          help="Windows: right-click the file, choose 'Copy as path', and paste it here.").strip().strip('"').strip("'")
    if typed:
        if os.path.isfile(typed) and os.path.splitext(typed)[1].lower() in {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls"}:
            src_path = typed
        else:
            st.error("I could not find a CSV or Excel file at that path.")
            st.stop()
if up is None and src_path is None and not ss.get("use_sample"):
    st.markdown(
        "### How it works\n"
        "1. **Upload** a file (or try the sample).\n"
        "2. **Scan**. The agent lists problems such as extra spaces, duplicate rows, impossible values and outliers.\n"
        "3. **Review** each problem: see exactly where it is, fix cells right there, and preview every change.\n"
        "4. **Download** the cleaned file, a full change log, and a script that repeats every step.")
    if st.button("▶ Try it with sample data", type="primary"):
        ss.use_sample = True
        st.rerun()
    st.stop()

if src_path is not None:
    # Read the file ONCE and keep that snapshot. Otherwise, right after saving over the file, the app would
    # see a "different" file and restart your session.
    snap = ss.get("path_snapshot")
    if not snap or snap["path"] != src_path:
        with open(src_path, "rb") as f:
            ss.path_snapshot = {"path": src_path, "data": f.read()}
    name, data = os.path.basename(src_path), ss.path_snapshot["data"]
    if st.button("↻ Reload this file from disk (starts over)", key="reload_file"):
        ss.pop("path_snapshot", None)
        reset()
        st.rerun()
elif up is not None:
    name, data = up.name, up.getvalue()
else:
    name = "messy_customers.xlsx"
    with open(SAMPLE, "rb") as f:
        data = f.read()
    st.info("Using the built-in sample file (it has problems planted on purpose). Upload your own file above to replace it.")

try:
    df0, meta0 = load_cached(name, data, None)
    sheet = None
    if len(meta0.get("sheets", [])) > 1:
        sheet = st.selectbox("Sheet", meta0["sheets"])
        df0, meta0 = load_cached(name, data, sheet)
except Exception as e:
    st.error(f"Could not read this file: {e}")
    st.stop()

fkey = f"{name}|{len(data)}|{sheet}|{dayfirst}|{src_path}"
if ss.get("fkey") != fkey:
    reset()
    ss.fkey = fkey
key_id = hashlib.md5(fkey.encode()).hexdigest()[:8]

if ss.get("notice"):
    st.info(ss.pop("notice"))
labels = ["1 · Overview", "2 · Review problems", "3 · Result & downloads"]
if mode == "Learning":
    labels.append("4 · Learn")
tabs = st.tabs(labels)
tab_over, tab_issues, tab_result = tabs[0], tabs[1], tabs[2]
tab_learn = tabs[3] if len(tabs) > 3 else None

# ---------------------------------------------------------------- 1 overview
with tab_over:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Rows", f"{len(df0):,}")
    c2.metric("Columns", df0.shape[1])
    c3.metric("Missing cells", f"{int(df0.isna().sum().sum()):,}")
    c4.metric("Duplicate rows", int(df0.duplicated().sum()))
    st.markdown("##### Preview (first 100 rows)")
    st.dataframe(ui.display_safe(df0.head(100)))
    st.markdown("##### Column summary")
    st.dataframe(ui.column_overview(df0), hide_index=True)
    miss = ui.missing_percent(df0)
    if miss.any():
        st.markdown("##### Missing values by column (%)")
        st.bar_chart(miss)

    with st.expander("Optional: tell the agent what your columns mean (gives better suggestions)"):
        st.caption("Set valid minimum/maximum values, or mark a column as 'unique' (like an ID). "
                   "This helps the agent tell real errors from unusual-but-real values.")
        edited = st.data_editor(
            ui.empty_context_table(df0), hide_index=True, disabled=["column"], key=f"ctx_{key_id}",
            column_config={"min": st.column_config.NumberColumn("min"), "max": st.column_config.NumberColumn("max")})
    ctx = ui.context_from_editor(edited)

    if st.button("🔍 Scan for problems", type="primary"):
        ss.s = CleaningSession(df0, ctx, meta0, dayfirst=dayfirst)
        ss.results = []
        with st.spinner("Scanning your data..."):
            refresh(privacy, mode == "Learning")
    if "s" in ss and ss.s.quality_before:
        q = ss.s.quality_before
        st.metric("Data quality score (before cleaning)", f"{q['overall']} / 100")
        st.caption(" · ".join(f"{p.title()} {q[p]}" for p in ("completeness", "uniqueness", "consistency", "validity")))
    if "issues" in ss:
        n = len(ss.issues)
        st.success(f"Scan complete: {n} issue(s) found. Open the **2 · Review problems** tab.") if n else \
            st.success("No problems found. Your data looks clean.")


# ------------------------------------------------------------- 2 review tab
def show_location_and_editor(issue):
    """Where the problem is in the file, and (for fixable-by-typing problems) a table to correct cells."""
    s = ss.s
    where = ui.describe_location(issue, s.original.columns, meta0)
    if where:
        st.markdown("**Where in your file:** " + where)
    table = ui.location_table(issue, s.df, meta0)
    if table.empty:
        return
    edit_cols = ui.editable_columns(issue, s.df)
    if not edit_cols:
        st.dataframe(table, hide_index=True)
    else:
        st.caption("Fix cells right here: type the correct value, then press Save. Clear a cell to mark it missing. "
                   "Changes go into the cleaned copy (see tab 3); your original file is never modified.")
        edited = st.data_editor(table, hide_index=True, key=f"edit_{issue.id}_{ss.get('ver', 0)}",
                                disabled=[c for c in table.columns if c not in edit_cols])
        edits = ui.edits_from_editor(table, edited, edit_cols)
        if st.button(f"💾 Save my edits ({len(edits)})", key=f"save_{issue.id}", disabled=not edits):
            try:
                ss.results = [s.apply_manual_edits(issue, edits)]
            except (ValueError, KeyError) as e:
                st.error(f"Could not save: {e}")
            else:
                refresh(privacy, mode == "Learning")
                st.rerun()
    if len(issue.rows) > len(table):
        st.caption(f"Showing the first {len(table)} of {len(issue.rows)} affected rows.")


def render_issue(issue, kinds):
    """Draw one issue. Returns (issue, action_key, is_never_automatic) if the user picked an action."""
    where = ", ".join(map(str, issue.columns)) or "whole table"
    with st.expander(f"{ui.SEVERITY_ICON[issue.severity]} {issue.label} · {where} · {len(issue.rows)} rows"):
        revealed = True
        if mode == "Learning":
            if issue.examples:
                st.write("Look at these values: " + ", ".join(issue.examples[:5]))
            guess = st.selectbox("What problem do you think this is?",
                                 ["- choose -"] + predict_options(issue, kinds), key=f"guess_{issue.id}")
            revealed = guess != "- choose -"
            if revealed:
                if guess == issue.label:
                    st.success("Correct!")
                else:
                    st.warning(f"Not quite. It is: {issue.label}")
        if not revealed:
            return None
        st.markdown(f"**Found:** {issue.evidence}")
        if issue.examples and mode != "Learning":
            st.markdown("**Examples:** " + "; ".join(issue.examples[:6]))
        st.markdown(f"**Severity:** {issue.severity}  ·  **Confidence:** {issue.confidence:.0%}")
        if issue.explanations:
            st.markdown("**Possible causes**\n" + "\n".join(f"- {e}" for e in issue.explanations))
        if issue.note and ss.get("ai_used"):
            st.info(issue.note)
        if mode == "Learning":
            lsn = lesson(issue)
            st.markdown(f"**Why it matters:** {lsn['why_it_matters']}\n\n**If ignored:** {lsn['consequence_if_ignored']}")
        show_location_and_editor(issue)
        suggested = issue.ai_recommendation or issue.recommended
        labels = {a.key: f"{a.label}  [{RISK_LABEL[a.risk]}]" + ("  (suggested)" if a.key == suggested else "")
                  for a in issue.actions}
        pick = st.radio("Your decision", [LATER] + list(labels.values()), key=f"act_{issue.id}")
        if pick == LATER:
            return None
        key = next(k for k, v in labels.items() if v == pick)
        never = issue.get_action(key).risk is Risk.NEVER_AUTOMATIC
        if key != "keep":
            p = ss.s.preview(issue, key)
            st.markdown("**Preview:** " + ui.preview_text(p))
            pt = ui.preview_table(p, meta0)
            if not pt.empty:
                st.dataframe(pt, hide_index=True)
        if never and not st.checkbox("I understand this removes or blanks data (it is logged, and removed rows are kept in the report)",
                                     key=f"cf_{issue.id}"):
            return None
        return (issue, key, never)


with tab_issues:
    if "s" not in ss:
        st.info("Run a scan first (tab 1).")
    else:
        s = ss.s
        s.context = ctx
        issues = ss.issues
        top = st.container()
        with st.expander("🗺 Dataset map: see every problem cell in place"):
            if st.checkbox("Show the map", key="show_map"):
                styled, shown, total = ui.problem_map(s.df, issues, meta0, s.original.columns)
                if shown.empty:
                    st.success("No problem cells to show.")
                else:
                    st.caption(f"Showing {len(shown)} of {total} rows that contain problems. "
                               "Red = high, orange = medium, yellow = low. Letters match the Excel columns, "
                               "and file_row is the row number in your file.")
                    st.dataframe(styled, hide_index=True)
        with st.expander("📗 Open the problems in Excel (colored cells and a note on each)"):
            st.caption("A copy of your workbook with every open problem colored (red = high, orange = medium, yellow = low), "
                       "a note on each cell, and a 'Problems (agent)' sheet listing them all. Your original file is not changed.")
            akey = (s.version, len(issues))
            if st.button("Prepare the highlighted Excel copy", key="prep_ann"):
                ss.annotated, ss.annotated_key = excel_io.render_annotated(data, s, issues), akey
            if ss.get("annotated_key") == akey and "annotated" in ss:
                blob, note = ss.annotated
                if note:
                    st.info(note)
                stem = os.path.splitext(name)[0]
                st.download_button("⬇ Download the highlighted copy (.xlsx)", blob, file_name=f"{stem}_problems.xlsx", mime=XLSX)
                if LOCAL and src_path and st.button("Save it next to my file", key="save_ann"):
                    res = excel_io.save_file(os.path.splitext(src_path)[0] + ".xlsx", blob, "new", s, suffix="problems")
                    st.success(f"Saved: {res['path']}") if res["ok"] else st.error(res["error"])
            elif "annotated" in ss:
                st.caption("That copy is out of date because the data changed. Prepare it again.")
        choices = {}
        if issues:
            kinds = [i.kind for i in issues]
            show = st.multiselect("Show problems with severity", ["high", "medium", "low"],
                                  default=["high", "medium", "low"], key="sev_filter")
            visible = [i for i in issues if i.severity in show]
            if len(visible) < len(issues):
                st.caption(f"{len(issues) - len(visible)} problem(s) hidden by the severity filter.")
            for issue in visible:
                picked = render_issue(issue, kinds)
                if picked:
                    choices[issue.id] = picked
        else:
            st.success("No open issues left. Go to tab 3 to download your results.")

        applied = sum(1 for e in s.log if e["action_key"] != "keep")
        safe_pairs = []
        for i in issues:
            try:
                a = i.get_action(i.recommended)
            except KeyError:
                continue
            if a.risk is Risk.SAFE and a.key != "keep":
                safe_pairs.append((i, a.key))
        with top:
            m1, m2, m3 = st.columns(3)
            m1.metric("Open issues", len(issues))
            m2.metric("Fixes applied", applied)
            m3.metric("Cells changed", len(s.changed_cells))
            b1, b2, b3 = st.columns(3)
            if b3.button("↩ Undo last step", disabled=not s.can_undo, key="undo_review",
                         help="Undoes everything applied by your last click."):
                undo_and_refresh(s)
            if b1.button(f"✅ Apply safe fixes only ({len(safe_pairs)})", disabled=not safe_pairs,
                         help="Trim spaces, remove empty rows. No numbers change."):
                ss.results = s.apply_safe(issues)
                refresh(privacy, mode == "Learning")
                st.rerun()
            if b2.button(f"Apply my decisions ({len(choices)})", type="primary", disabled=not choices):
                ss.results = s.apply_many([(i, k) for i, k, _ in choices.values()], approved_by="human",
                                          confirmed={i.id for i, _, never in choices.values() if never})
                for i, _, _ in choices.values():
                    for k in (f"act_{i.id}", f"cf_{i.id}", f"guess_{i.id}"):
                        ss.pop(k, None)
                refresh(privacy, mode == "Learning")
                st.rerun()
            if ss.get("results"):
                st.success("Applied. Each fix was re-checked right after it ran:")
                st.dataframe(ui.results_table(ss.results), hide_index=True)

# ------------------------------------------------------------ 3 result tab
with tab_result:
    if "s" not in ss:
        st.info("Run a scan first (tab 1).")
    else:
        s = ss.s
        st.markdown("##### Cleaned data (first 200 rows)")
        st.dataframe(ui.display_safe(s.df.head(200)))
        if s.log:
            st.markdown("##### Change log")
            st.dataframe(ui.change_log_table(s.log), hide_index=True)
        else:
            st.caption("No changes yet. Apply fixes in tab 2.")

        q0, q1 = s.quality_before, s.quality_now()
        st.markdown("##### Data quality: before and after")
        qa, qb = st.columns([1, 3])
        qa.metric("Quality score", f"{q1['overall']} / 100", delta=f"{q1['overall'] - q0['overall']:+.1f}")
        qb.bar_chart(ui.quality_chart_frame(q0, q1))
        st.caption("Completeness: cells that are filled in. Uniqueness: rows that are not repeats. "
                   "Consistency: no stray spaces, placeholder text, text-numbers or mixed spellings. "
                   "Validity: no impossible values, outliers or reversed dates.")
        mc = ui.missing_compare_frame(s.original, s.df)
        if mc.to_numpy().any():
            st.markdown("##### Missing values by column (%), before vs after")
            st.bar_chart(mc)

        rk = s.version
        if ss.get("report_key") != rk:
            ss.report = ui.report_bytes(s)
            ss.csv = s.df.to_csv(index=False)
            ss.report_key = rk
        d1, d2, d3 = st.columns(3)
        d1.download_button("⬇ Cleaned data + audit report (.xlsx)", ss.report, file_name="cleaned_report.xlsx", mime=XLSX)
        d2.download_button("⬇ Reproducible script (.py)", s.to_script(), file_name="cleaning_script.py")
        d3.download_button("⬇ Cleaned data only (.csv)", ss.csv, file_name="cleaned.csv", mime="text/csv")
        st.markdown("##### Cleaned file, in the same layout as your original")
        st.caption("Other sheets, titles and formatting around your table are kept. Changed cells can be marked in yellow.")
        for w in excel_io.layout_warnings(s):
            st.warning(w)
        if meta0.get("ext") in {".xlsx", ".xlsm"}:
            st.caption("Heads-up: charts, images and pivot tables inside a workbook may not survive being rewritten by this tool. "
                       "Downloads never change your original, and saving over your file always keeps a backup.")
        hl = st.checkbox("Mark changed cells in yellow", value=True, key="hl")
        cleaned, cnote = cached("cleaned", (s.version, hl), lambda: excel_io.render_cleaned(data, s, hl))
        if cnote:
            st.info(cnote)
        ext_out = meta0.get("ext") if meta0.get("ext") in {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"} else ".xlsx"
        if cnote and ext_out in {".xlsm"}:
            ext_out = ".xlsx"
        st.download_button(f"⬇ Cleaned file (original layout, {ext_out})", cleaned,
                           file_name=f"{os.path.splitext(name)[0]}_cleaned{ext_out}",
                           mime="text/csv" if ext_out in {".csv", ".tsv", ".txt"} else XLSX)
        if LOCAL and src_path:
            st.markdown("##### Save into your file on this computer")
            mode_label = st.radio("How to save", ["Save as a new file next to the original (safe)",
                                                  "Overwrite my original file (a backup is made first)"], key="save_mode")
            overwrite = mode_label.startswith("Overwrite")
            ok = st.checkbox("I closed this file in Excel and I understand my original will be replaced (a backup copy is kept).",
                             key="ok_overwrite") if overwrite else True
            if st.button("💾 Save now", key="save_file", disabled=not ok):
                res = excel_io.save_file(src_path, cleaned, "overwrite" if overwrite else "new", s)
                if res["ok"]:
                    st.success(f"Saved: {res['path']}" + (f". Backup of the original: {res['backup']}" if res["backup"] else ""))
                else:
                    st.error(res["error"])
        if st.button("↩ Undo last step", disabled=not s.can_undo, key="undo_result"):
            undo_and_refresh(s)
        if st.button("↩ Start over with the original file"):
            reset()
            st.rerun()


# ------------------------------------------------------------------ 4 learn
if tab_learn is not None:
    with tab_learn:
        if "s" not in ss:
            st.info("Run a scan first (tab 1).")
        elif not lessons.is_sample(ss.s):
            st.info("The guided lessons use the built-in sample file, which has problems planted on purpose. "
                    "Remove your uploaded file and use 'Try it with sample data' to follow them.")
        else:
            done = lessons.status(ss.s)
            n_done = sum(done.values())
            st.progress(n_done / len(lessons.LESSONS))
            st.caption(f"{n_done} of {len(lessons.LESSONS)} tasks completed. Do each task in tab 2; the check updates by itself.")
            for lsn in lessons.LESSONS:
                with st.expander(f"{'✅' if done[lsn.id] else '⬜'} {lsn.title}"):
                    st.markdown(f"**Concept:** {lsn.concept}")
                    st.markdown(f"**Your task:** {lsn.task}")
                    st.caption(f"Hint: {lsn.hint}")
                    ans = st.radio(lsn.question, [lessons.CHOOSE] + lsn.options, key=f"quiz_{lsn.id}")
                    if ans != lessons.CHOOSE:
                        if ans == lsn.options[lsn.answer]:
                            st.success("Correct! " + lsn.why)
                        else:
                            st.warning("Not quite. " + lsn.why)
