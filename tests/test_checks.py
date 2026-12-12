"""Focused tests for each check, with POSITIVE controls (finds the problem) and NEGATIVE controls (stays quiet).
Several come from false alarms found on real datasets. Run:  python tests/test_checks.py"""
import os
import shutil
import sys
import tempfile
import warnings

warnings.simplefilter("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd

from agent import CleaningSession, load_file, profile
from agent.models import Risk


def found(df, ctx=None, meta=None):
    return {i.id: i for i in profile(df, ctx, meta)}


def test_clean_data_stays_quiet():
    df = pd.DataFrame({"city": ["Pune", "Delhi"] * 10, "n": range(20)})
    assert found(df) == {}


def test_key_duplicates_and_invalid_category_and_constant():
    ids = [f"C{i}" for i in range(20)]
    ids[5] = ids[4]                                           # same ID, different person
    df = pd.DataFrame({"customer_id": ids, "name": [f"n{i}" for i in range(20)], "plan": ["Basic", "basic "] * 8 + ["Gold"] * 4,
                       "flag": ["X"] * 20})
    got = found(df, ctx={"plan": {"allowed": ["Basic", "Pro"]}})
    assert sorted(got["key_duplicates:customer_id"].rows) == [4, 5]
    assert "duplicate_rows:*" not in got
    assert len(got["invalid_category:plan"].rows) == 4          # only 'Gold'; 'basic ' is accepted
    assert "constant_column:flag" in got


def test_sheet_structure_notes():
    df = pd.DataFrame({"a": [1, 2], "Unnamed: 1": [3, 4]})
    got = found(df, meta={"merged_ranges": 2, "formula_cells": 3, "header_row": 2})
    ev = got["sheet_structure:*"].evidence
    assert "merged" in ev and "formula" in ev and "header" in ev and "no header" in ev


def test_numbers_as_text():
    df = pd.DataFrame({"amount": ["10", "20", "3O", "40", "50", "60"],               # '3O' has the letter O
                       "zip_code": ["560001", "500001", "400001", "110001", "600001", "700001"],
                       "code2": ["001", "002", "003", "004", "005", "006"]})
    got = found(df)
    assert list(got["numeric_as_text:amount"].rows) == [2]
    assert "numeric_as_text:zip_code" not in got and "numeric_as_text:code2" not in got   # IDs keep their zeros


def test_date_formats():
    same = pd.DataFrame({"d": [f"{i:02d}-Sep-03" for i in range(1, 11)]})              # 19-Sep-03 style (2-digit year)
    assert "mixed" not in found(same)["date_as_text:d"].evidence
    mixed = pd.DataFrame({"d": ["2024-01-05", "05/01/2024", "Jan 5, 2024", "2024-02-05", "06/02/2024", "2024-03-05"]})
    assert "mixed" in found(mixed)["date_as_text:d"].evidence
    amb = pd.DataFrame({"d": ["03/04/2024", "05/06/2024", "07/08/2024", "09/10/2024", "11/12/2023", "01/02/2024"]})
    assert "ambiguous" in found(amb)["date_as_text:d"].evidence


def test_outliers_scale_hint_and_skew_handling():
    rng = np.random.default_rng(0)
    base = rng.normal(100, 5, 60)
    df = pd.DataFrame({"x": np.append(base, 1000.0)})
    got = found(df)["outliers:x"]
    assert any("10, 100 or 1000" in e for e in got.explanations)
    skewed = pd.DataFrame({"price": rng.lognormal(3, 1, 500)})                     # long tail is NORMAL here
    assert "outliers:price" not in found(skewed)
    skewed.loc[0, "price"] = skewed["price"].max() * 50                            # but a real typo still shows
    assert "outliers:price" in found(skewed)
    free = pd.DataFrame({"fare": np.append(rng.lognormal(3, 1, 300), [0.0] * 20)})  # zeros allowed (free tickets)
    assert "outliers:fare" not in found(free)


def test_name_based_range_hints_need_data_that_fits():
    std = pd.DataFrame({"age": np.linspace(-0.1, 0.1, 40)})                        # standardized 'age', not years
    assert "out_of_range:age" not in found(std)
    real = pd.DataFrame({"age": list(range(20, 59)) + [250]})
    assert "out_of_range:age" in found(real)
    assert "out_of_range:age" in found(std, ctx={"age": {"min": 0}})               # the user's own rule always applies


def test_duplicates_need_care_without_an_id():
    base = {"a": [1, 2, 3, 3, 4, 5], "b": list("xyzzuv")}
    no_id = found(pd.DataFrame(base))["duplicate_rows:*"]
    assert no_id.confidence < 0.5 and no_id.recommended == "keep" and no_id.severity == "medium"
    with_id = found(pd.DataFrame({**base, "customer_id": [1, 2, 3, 3, 4, 5]}))["duplicate_rows:*"]
    assert with_id.confidence >= 0.9 and with_id.recommended == "drop_duplicates"
    assert with_id.meta["duplicate_of"] == {3: 2}                                  # row 3 repeats row 2


def test_category_matching_guards():
    def mapping(values):
        got = found(pd.DataFrame({"c": values}))
        return got["inconsistent_categories:c"].actions[0].params["mapping"] if "inconsistent_categories:c" in got else {}
    assert mapping(["Nigeria"] * 30 + ["Niger"] * 2 + ["India"] * 10) == {}                     # real, different countries
    assert mapping(["Grade 1"] * 30 + ["Grade 2"] * 3 + ["Grade 3"] * 10) == {}                 # differ only by a digit
    assert mapping(["Hyderabad"] * 30 + ["Hyderabd"] * 2 + ["Pune"] * 10) == {"Hyderabd": "Hyderabad"}   # typo
    assert mapping(["Hyderabad"] * 30 + ["Hyd"] * 2 + ["Pune"] * 10) == {"Hyd": "Hyderabad"}              # abbreviation
    assert mapping(["Hyderabad"] * 30 + ["hyderabad"] * 2 + ["Pune"] * 10) == {"hyderabad": "Hyderabad"}  # case


def test_missing_value_options():
    df = pd.DataFrame({"n": [1.0, np.nan, 3.0, 4.0, 5.0, 6.0], "t": ["a", "b", None, None, None, "c"]})
    got = found(df)
    assert {"fill_median", "fill_mean", "drop_rows_missing"} <= {a.key for a in got["missing_values:n"].actions}
    assert "drop_column" not in {a.key for a in got["missing_values:n"].actions}          # only offered at >= 50% missing
    assert "drop_column" in {a.key for a in got["missing_values:t"].actions}
    assert got["missing_values:t"].get_action("drop_column").risk is Risk.NEVER_AUTOMATIC


def test_every_action_does_what_it_says():
    df = pd.DataFrame({"n": [10.0, np.nan, 12.0, 11.0, 10.5, 11.5, 12.5, 10.2, 11.1, 10.8, 11.9, 10.4, 11.3, 500.0],
                       "t": ["a", "a", "b", None, "a", "b", "a", "b", "a", "b", "a", "a", "b", "a"],
                       "city": ["Pune"] * 12 + ["pune", "PUNE "], "flag": ["x"] * 14})

    def run(issue_id, key, confirm=False):
        s = CleaningSession(df)
        issue = {i.id: i for i in s.scan()}[issue_id]
        s.apply(issue, key, confirm=confirm)
        return s.df

    assert run("missing_values:n", "fill_median")["n"].notna().all()
    assert run("missing_values:t", "fill_unknown")["t"].iloc[3] == "Unknown"
    assert run("missing_values:t", "fill_mode")["t"].iloc[3] == "a"
    assert len(run("missing_values:n", "drop_rows_missing", confirm=True)) == 13
    assert "flag" not in run("constant_column:flag", "drop_column").columns
    assert run("outliers:n", "winsorize")["n"].max() < 500
    assert np.isnan(run("outliers:n", "set_missing", confirm=True)["n"].iloc[13])
    assert set(run("inconsistent_categories:city", "standardize_categories")["city"]) == {"Pune"}


def test_csv_header_detection():
    for newline in ("\n", "\r\n"):                                   # both Mac/Linux and Windows line endings
        tmp = tempfile.mkdtemp()
        try:
            def write(name, text):
                p = os.path.join(tmp, name)
                open(p, "wb").write(text.replace("\n", newline).encode())
                return load_file(p)
            df, meta = write("a.csv", "# data source: example.com\nDate,A,B\n2020-01-01,1,2\n2020-01-02,3,4\n")
            assert list(df.columns) == ["Date", "A", "B"] and meta["header_row"] == 1
            from agent import ui_logic
            assert ui_logic.file_row(0, meta) == 3                     # line 1 comment, line 2 header, line 3 = first data
            df, meta = write("b.csv", "id,name\n1,x\n2,y\n")
            assert meta["header_row"] == 0 and list(df.columns) == ["id", "name"]
            df, meta = write("c.csv", "id;name;city\n1;x;Pune\n2;y;Delhi\n")
            assert list(df.columns) == ["id", "name", "city"]
            df, meta = write("d.csv", "1,2,3\n4,5,6\n7,8,9\n")        # no header at all: leave row 0 alone
            assert meta["header_row"] == 0 and len(df) == 2
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
