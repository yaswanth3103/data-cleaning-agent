"""Run with:  python tests/test_excel_io.py"""
import hashlib
import io
import os
import shutil
import sys
import tempfile
import warnings

warnings.simplefilter("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pandas as pd
from openpyxl import Workbook, load_workbook

from agent import CleaningSession, excel_io, load_file
from agent.models import Risk

SAMPLE = os.path.join(ROOT, "samples", "messy_customers.xlsx")


def _tmp():
    return tempfile.mkdtemp()


def _offset_workbook(path, with_note=False):
    """Title in B2, header in C4, data from C5; a second sheet; optionally a note below the table."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws["B2"] = "Quarterly sales report"
    for j, h in enumerate(["id", "city", "amount"]):
        ws.cell(row=4, column=3 + j, value=h).font = __import__("openpyxl").styles.Font(bold=True)
    for i, r in enumerate([(1, "Pune", 100), (2, "pune", 250), (3, "Delhi", 9999), (3, "Delhi", 9999), (4, "Pune", 120)]):
        for j, v in enumerate(r):
            ws.cell(row=5 + i, column=3 + j, value=v)
    if with_note:
        ws["C12"] = "Total checked by hand"
    wb.create_sheet("Notes")["A1"] = "keep me"
    wb.save(path)


def _read(data, sheet=None):
    wb = load_workbook(io.BytesIO(data))
    return wb, (wb[sheet] if sheet else wb.active)


def test_cleaned_file_keeps_the_original_layout():
    tmp = _tmp()
    p = os.path.join(tmp, "offset.xlsx")
    _offset_workbook(p)
    raw = open(p, "rb").read()
    h0 = hashlib.md5(raw).hexdigest()
    df, meta = load_file(p)
    s = CleaningSession(df, meta=meta)
    issues = {i.id: i for i in s.scan()}
    s.apply_manual_edits(issues["inconsistent_categories:city"] if "inconsistent_categories:city" in issues
                         else issues["duplicate_rows:*"], {(1, "city"): "Pune"})
    s.apply(issues["duplicate_rows:*"], "drop_duplicates", confirm=True)
    out, note = excel_io.render_cleaned(raw, s, highlight_changes=True)
    assert note is None and hashlib.md5(raw).hexdigest() == h0, "the input bytes must never change"
    wb, ws = _read(out, "Sales")
    assert ws["B2"].value == "Quarterly sales report" and ws["C4"].value == "id" and ws["C4"].font.bold
    assert wb["Notes"]["A1"].value == "keep me"
    assert [ws.cell(row=r, column=4).value for r in range(5, 10)] == ["Pune", "Pune", "Delhi", "Pune", None], \
        "cleaned rows go up, and the freed last row is emptied"
    assert ws.cell(row=6, column=4).fill.fgColor.rgb.endswith("FFF2CC"), "the changed cell is marked"
    assert ws.cell(row=5, column=3).fill.fgColor.rgb.endswith("FFF2CC") is False
    shutil.rmtree(tmp, ignore_errors=True)


def test_notes_below_a_table_are_treated_as_data_and_the_user_is_warned():
    tmp = _tmp()
    p = os.path.join(tmp, "note.xlsx")
    _offset_workbook(p, with_note=True)
    df, meta = load_file(p)
    s = CleaningSession(df, meta=meta)
    assert any("empty rows in the middle" in w for w in excel_io.layout_warnings(s))
    clean = CleaningSession(load_file(SAMPLE)[0], meta=load_file(SAMPLE)[1])
    s2 = CleaningSession(pd.DataFrame({"a": [1, 2, 3]}))
    assert excel_io.layout_warnings(s2) == []
    shutil.rmtree(tmp, ignore_errors=True)


def test_annotated_copy_marks_problem_cells_in_place():
    raw = open(SAMPLE, "rb").read()
    df, meta = load_file(SAMPLE)
    s = CleaningSession(df, meta=meta)
    issues = s.scan()
    out, note = excel_io.render_annotated(raw, s, issues)
    wb, ws = _read(out, "Sheet1")
    age = [c.value for c in ws[1]].index("age") + 1
    cell = ws.cell(row=57, column=age)                           # the age 250, as the app reports (file row 57)
    assert cell.value == 250 and cell.fill.fgColor.rgb.endswith("F4B6B6")
    assert "outside the expected range" in cell.comment.text
    legend = wb["Problems (agent)"]
    assert legend.max_row == len(issues) + 1
    assert ws.cell(row=2, column=1).fill.fgColor.rgb in ("00000000", "000000")   # untouched cells stay plain
    # after fixes that move rows, the marks follow the data (here: the empty rows are removed)
    s.apply_safe(issues)
    dup = next(i for i in s.scan() if i.kind == "duplicate_rows")
    out2, _ = excel_io.render_annotated(raw, s, [dup])
    ws2 = _read(out2, "Sheet1")[1]
    pos = list(s.df.index).index(dup.rows[0])
    c = ws2.cell(row=2 + pos, column=1)
    assert c.fill.fgColor.rgb.endswith(excel_io.SEVERITY_FILL["high"]) and "repeats original file row" in c.comment.text


def test_unsafe_layouts_fall_back_instead_of_corrupting():
    tmp = _tmp()
    p = os.path.join(tmp, "m.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.append(["a", "b"])
    for i in range(6):
        ws.append([i, f"x{i}"])
    ws["C2"] = "=A2*2"
    ws.merge_cells("E1:F1")
    wb.save(p)
    df, meta = load_file(p)
    blockers = excel_io.writeback_blockers(meta)
    assert any("merged" in b for b in blockers) and any("formula" in b for b in blockers), blockers
    s = CleaningSession(df, meta=meta)
    out, note = excel_io.render_cleaned(open(p, "rb").read(), s)
    assert note and "new workbook" in note
    assert load_file(io.BytesIO(out), name="x.xlsx")[0].shape[0] == 6
    shutil.rmtree(tmp, ignore_errors=True)


def test_csv_keeps_comment_lines_separator_and_line_endings():
    for newline in ("\n", "\r\n"):                                   # Mac/Linux style and Windows style
        tmp = _tmp()
        p = os.path.join(tmp, "c.csv")
        text = "# exported by tool\nid;name\n1;Ann \n2;Bob\n3;Cy\n4;Di\n5;Ed\n".replace("\n", newline)
        open(p, "wb").write(text.encode())                              # bytes: no hidden newline conversion
        df, meta = load_file(p)
        s = CleaningSession(df, meta=meta)
        issue = {i.id: i for i in s.scan()}["whitespace:name"]
        s.apply(issue, "strip_whitespace")
        out, _ = excel_io.render_cleaned(open(p, "rb").read(), s)
        expected = "# exported by tool\nid;name\n1;Ann\n2;Bob\n3;Cy\n4;Di\n5;Ed\n".replace("\n", newline)
        assert out.decode() == expected, (newline, out)
        assert out.count(b"\r\n") == (7 if newline == "\r\n" else 0), "line endings must not be mixed"
        open(p, "wb").write(out)
        again, _ = load_file(p)
        pd.testing.assert_frame_equal(again, s.df, check_dtype=False)
        shutil.rmtree(tmp, ignore_errors=True)


def test_what_we_write_is_what_loads_back():
    raw = open(SAMPLE, "rb").read()
    df, meta = load_file(SAMPLE)
    s = CleaningSession(df, meta=meta)
    for _ in range(6):
        pairs, ok = [], set()
        for i in s.scan():
            key = {"out_of_range": "set_missing"}.get(i.kind, i.recommended)
            if key in {a.key for a in i.actions}:
                pairs.append((i, key))
                if i.get_action(key).risk is Risk.NEVER_AUTOMATIC:
                    ok.add(i.id)
        if not pairs:
            break
        s.apply_many(pairs, confirmed=ok)
    out, note = excel_io.render_cleaned(raw, s)
    assert note is None
    tmp = _tmp()
    p = os.path.join(tmp, "back.xlsx")
    open(p, "wb").write(out)
    back, _ = load_file(p)
    pd.testing.assert_frame_equal(back.reset_index(drop=True), s.df.reset_index(drop=True), check_dtype=False)
    shutil.rmtree(tmp, ignore_errors=True)


def test_saving_new_copy_overwrite_backup_and_locked_file():
    tmp = _tmp()
    p = os.path.join(tmp, "messy_customers.xlsx")
    shutil.copy(SAMPLE, p)
    original = open(p, "rb").read()
    df, meta = load_file(p)
    s = CleaningSession(df, meta=meta)
    s.apply_safe()
    content, _ = excel_io.render_cleaned(original, s)

    r1 = excel_io.save_file(p, content, "new", s)
    r2 = excel_io.save_file(p, content, "new", s)
    assert r1["ok"] and r1["path"].endswith("messy_customers_cleaned.xlsx") and r2["path"].endswith("_cleaned_2.xlsx")
    assert open(p, "rb").read() == original, "saving a new copy must not touch the original"

    r3 = excel_io.save_file(p, content, "overwrite", s)
    assert r3["ok"] and open(p, "rb").read() == content and open(r3["backup"], "rb").read() == original
    r4 = excel_io.save_file(p, content, "overwrite", s)
    assert r4["backup"] == r3["backup"] and len([f for f in os.listdir(tmp) if ".backup-" in f]) == 1   # one backup per session

    real_replace = os.replace
    os.replace = lambda *a, **k: (_ for _ in ()).throw(PermissionError())
    try:
        locked = excel_io.save_file(p, content, "overwrite", s)
    finally:
        os.replace = real_replace
    assert not locked["ok"] and "Close it" in locked["error"]
    assert not excel_io.save_file(p, content, "bogus", s)["ok"]
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
