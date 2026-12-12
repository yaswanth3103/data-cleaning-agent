"""Smoke test of app.py using a strict fake Streamlit (see fake_streamlit.py).
Run:  python tests/test_app_smoke.py
"""
import os
import runpy
import sys
import warnings

warnings.simplefilter("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fake_streamlit import FakeStreamlit, Rerun, Stop, _Upload  # noqa: E402

APP = os.path.join(ROOT, "app.py")
REPORT = "⬇ Cleaned data + audit report (.xlsx)"


def run(fake, press=None):
    """One user interaction: execute app.py (follow any st.rerun) with the given button(s) clicked."""
    sys.modules["streamlit"] = fake
    fake.press = press or []
    for _ in range(6):
        try:
            runpy.run_path(APP, run_name="__main__")
            break
        except Stop:
            break
        except Rerun:
            fake.press = []          # a click only lasts for one run
    fake.press = []


def start(learning=False):
    fake = FakeStreamlit()
    if learning:
        fake.overrides["Mode"] = "Learning"
    run(fake)
    run(fake, ["Try it with sample"])
    run(fake, ["Scan for problems"])
    return fake


def test_welcome_screen():
    fake = FakeStreamlit()
    run(fake)
    assert ("button", "▶ Try it with sample data") in fake.calls
    assert "s" not in fake.session_state


def test_full_analyst_flow():
    fake = start()
    ss = fake.session_state
    assert len(ss.issues) >= 8, len(ss.issues)

    run(fake, ["Apply safe fixes"])
    assert ss.s.log and all(e["risk"] == "safe" for e in ss.s.log)

    key = "act_inconsistent_categories:city"
    ss[key] = [o for o in fake.radios[key] if o.startswith("Standardize")][0]
    run(fake, ["Apply my decisions"])
    assert any(e["action_key"] == "standardize_categories" for e in ss.s.log)
    assert set(ss.s.df["city"].dropna().unique()) >= {"Hyderabad"}
    assert "hyderabad" not in set(ss.s.df["city"].dropna().unique())

    # a risky action must NOT run until the checkbox is confirmed
    key = "act_duplicate_rows:*"
    ss[key] = [o for o in fake.radios[key] if o.startswith("Delete repeated")][0]
    before = len(ss.s.df)
    run(fake, ["Apply my decisions"])
    assert len(ss.s.df) == before, "risky action ran without confirmation"
    ss["cf_duplicate_rows:*"] = True
    run(fake, ["Apply my decisions"])
    assert len(ss.s.df) == before - 6

    run(fake)   # a plain rerun must not crash and must build the downloads
    assert fake.downloads[REPORT][:2] == b"PK" and len(fake.downloads[REPORT]) > 5000
    assert "def " in fake.downloads["⬇ Reproducible script (.py)"]
    assert fake.downloads["⬇ Cleaned data only (.csv)"].startswith("customer_id")


def test_learning_mode_hides_answer_until_guess():
    fake = start(learning=True)
    ss = fake.session_state
    assert not any(k.startswith("act_") for k in fake.radios), "options shown before the user guessed"
    key = "guess_duplicate_rows:*"
    ss[key] = "Duplicate rows"
    run(fake)
    assert "act_duplicate_rows:*" in fake.radios
    assert ("success", "Correct!") in fake.messages


def test_start_over_and_resilience():
    fake = start()
    run(fake, ["Start over"])
    assert "s" not in fake.session_state
    run(fake, ["Scan for problems"])
    assert fake.session_state.issues

    bad = FakeStreamlit()
    bad.upload = _Upload("notes.pdf", b"%PDF-1.4")
    run(bad)
    assert any(kind == "error" for kind, _ in bad.messages)

    tiny = FakeStreamlit()
    tiny.upload = _Upload("tiny.csv", b"id,city\n1,Pune\n2,Pune\n3,Delhi\n")
    run(tiny)
    run(tiny, ["Scan for problems"])
    assert "issues" in tiny.session_state


def test_edit_a_cell_from_the_review_tab():
    fake = start()
    ss = fake.session_state
    # simulate typing: replace the impossible age 250 with 25 in the editor of the "age" issue
    fake.edit_hooks["edit_out_of_range:age"] = lambda t: t.assign(age=t["age"].where(t["age"] != 250, 25.0))
    run(fake)                                         # editor now shows the typed value, Save becomes enabled
    run(fake, ["save_out_of_range:age"])              # click that issue's Save button
    log = ss.s.log
    assert log and log[-1]["action_key"] == "manual_edit", log
    assert ss.s.df.loc[55, "age"] == 25.0
    assert ss.s.original.loc[55, "age"] == 250, "original must stay untouched"
    texts = [str(a) for n, a in fake.calls if n == "markdown"]
    assert any("Where in your file" in t for t in texts)
    fake.edit_hooks.clear()
    run(fake)
    assert fake.downloads[REPORT][:2] == b"PK"


def test_undo_button_and_preview_in_the_app():
    fake = start()
    ss = fake.session_state
    run(fake, ["Apply safe fixes"])
    assert ss.s.can_undo and ss.s.log
    key = "act_inconsistent_categories:city"
    ss[key] = [o for o in fake.radios[key] if o.startswith("Standardize")][0]
    run(fake)
    texts = [str(a) for n, a in fake.calls if n == "markdown"]
    assert any("Preview:" in t and "change" in t for t in texts), "preview missing after choosing an action"
    assert not any(e["action_key"] == "standardize_categories" for e in ss.s.log), "a preview must not apply anything"
    run(fake, ["Undo last step"])
    assert ss.s.df.equals(ss.s.original) and not ss.s.log
    assert any(kind == "info" and "Undid" in text for kind, text in fake.messages)
    run(fake)
    assert fake.downloads[REPORT][:2] == b"PK"


def test_severity_filter_hides_problems():
    fake = start()
    ss = fake.session_state
    fake.radios.clear()
    ss["sev_filter"] = ["high"]
    run(fake)
    assert "act_duplicate_rows:*" in fake.radios and "act_whitespace:name|city" not in fake.radios
    assert any(n == "caption" and "hidden by the severity filter" in str(a) for n, a in fake.calls)


def test_quality_section_and_learn_tab():
    fake = start(learning=True)
    ss = fake.session_state
    assert ("metric", "Data quality score (before cleaning)") in fake.calls
    assert ("metric", "Quality score") in fake.calls
    assert [a for n, a in fake.calls if n == "progress"][-1] == 0.0
    assert "quiz_empty" in fake.radios
    ss["quiz_empty"] = fake.radios["quiz_empty"][1]                  # the correct answer is the first real option
    run(fake)
    assert any(k == "success" and m.startswith("Correct!") for k, m in fake.messages)
    run(fake, ["Apply safe fixes"])                                    # does lessons 1 and 2
    assert [a for n, a in fake.calls if n == "progress"][-1] == 0.2
    other = FakeStreamlit()
    other.overrides["Mode"] = "Learning"
    other.upload = _Upload("mine.csv", b"id,city\n1,Pune\n2,Delhi\n3,Pune\n")
    run(other)
    run(other, ["Scan for problems"])
    assert any(k == "info" and "built-in sample" in m for k, m in other.messages)


def _age_in_report(fake):
    """Read the downloadable report the way a user's Excel would: what is in the 'age' cell of row 57?"""
    import io
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(fake.downloads[REPORT]))["Cleaned Data"]
    col = [c.value for c in ws[1]].index("age") + 1
    return ws.cell(row=57, column=col).value


def test_download_is_never_stale_after_undo_and_a_different_fix():
    fake = start()
    ss = fake.session_state
    fix = lambda value: (lambda t: t.assign(age=t["age"].where(t["age"] != 250, value)))
    fake.edit_hooks["edit_out_of_range:age"] = fix(25.0)
    run(fake)
    run(fake, ["save_out_of_range:age"])
    run(fake)
    assert _age_in_report(fake) == 25
    run(fake, ["Undo last step"])
    fake.edit_hooks["edit_out_of_range:age"] = fix(26.0)    # same number of log entries, same table shape
    run(fake)
    run(fake, ["save_out_of_range:age"])
    run(fake)
    assert ss.s.df.loc[55, "age"] == 26
    assert _age_in_report(fake) == 26, "the download still contains the undone value"


import contextlib
import shutil
import tempfile


@contextlib.contextmanager
def local_mode(on=True):
    old = os.environ.get("DCA_LOCAL")
    if on:
        os.environ["DCA_LOCAL"] = "1"
    else:
        os.environ.pop("DCA_LOCAL", None)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("DCA_LOCAL", None)
        else:
            os.environ["DCA_LOCAL"] = old


def test_hosted_app_never_offers_file_paths_or_saving():
    with local_mode(False):
        fake = start()
        assert not any(n == "text_input" for n, _ in fake.calls), "a hosted app must not read paths from the server"
        run(fake, ["Apply safe fixes"])
        run(fake)
        assert not any(n == "button" and "Save now" in str(a) for n, a in fake.calls)
        fake.session_state["local_path"] = "/etc/passwd"          # even if someone forces a value, it is ignored
        run(fake)
        assert fake.session_state.get("s") is not None and fake.session_state.s.meta["source_name"] == "messy_customers.xlsx"


def test_local_mode_opens_a_file_and_saves_back_safely():
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "my_data.xlsx")
    shutil.copy(os.path.join(ROOT, "samples", "messy_customers.xlsx"), path)
    original = open(path, "rb").read()
    with local_mode(True):
        fake = FakeStreamlit()
        fake.session_state["local_path"] = '"' + path + '"'            # Windows "Copy as path" adds quotes
        run(fake)
        run(fake, ["Scan for problems"])
        ss = fake.session_state
        assert ss.s.meta["source_name"] == "my_data.xlsx"
        run(fake, ["Apply safe fixes"])
        n_log = len(ss.s.log)
        assert n_log > 0

        run(fake, ["Save now"])                                        # default = a NEW file, original untouched
        assert os.path.exists(os.path.join(tmp, "my_data_cleaned.xlsx")) and open(path, "rb").read() == original

        ss["save_mode"] = [o for o in fake.radios["save_mode"] if o.startswith("Overwrite")][0]
        run(fake, ["Save now"])                                        # not confirmed -> must do nothing
        assert open(path, "rb").read() == original
        ss["ok_overwrite"] = True
        run(fake, ["Save now"])
        assert open(path, "rb").read() != original
        backups = [f for f in os.listdir(tmp) if ".backup-" in f]
        assert len(backups) == 1 and open(os.path.join(tmp, backups[0]), "rb").read() == original

        run(fake)                                                      # the app must NOT restart itself after saving
        assert len(ss.s.log) == n_log and ss.s.can_undo, "saving over the file reset the session"
        assert any(k == "success" and "Saved:" in m for k, m in fake.messages)

        bad = FakeStreamlit()
        bad.session_state["local_path"] = os.path.join(tmp, "missing.xlsx")
        run(bad)
        assert any(k == "error" and "could not find" in m for k, m in bad.messages)
    shutil.rmtree(tmp, ignore_errors=True)


def test_map_and_highlighted_excel_copy():
    fake = start()
    ss = fake.session_state
    ss["show_map"] = True
    run(fake)
    assert any(n == "dataframe" and "Styler" in type(a).__name__ for n, a in fake.calls), "the dataset map was not drawn"
    run(fake, ["Prepare the highlighted"])
    blob = fake.downloads["⬇ Download the highlighted copy (.xlsx)"]
    assert blob[:2] == b"PK"
    run(fake, ["Apply safe fixes"])                                    # data changed -> the old copy is out of date
    fake.downloads.clear()
    run(fake)
    assert "⬇ Download the highlighted copy (.xlsx)" not in fake.downloads
    assert any(n == "caption" and "out of date" in str(a) for n, a in fake.calls)
    assert fake.downloads["⬇ Cleaned file (original layout, .xlsx)"][:2] == b"PK"
    assert any(n == "caption" and "pivot tables" in str(a) for n, a in fake.calls)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
