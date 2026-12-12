"""Run with:  python tests/test_lessons.py"""
import os
import sys
import warnings

warnings.simplefilter("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pandas as pd

from agent import CleaningSession, lessons, load_file
from agent.models import Risk


def _session():
    df, meta = load_file(os.path.join(ROOT, "samples", "messy_customers.xlsx"))
    return CleaningSession(df, meta=meta)


def test_lesson_content_is_well_formed():
    ids = [l.id for l in lessons.LESSONS]
    assert len(ids) == len(set(ids)) == 10
    for l in lessons.LESSONS:
        assert 0 <= l.answer < len(l.options) and len(set(l.options)) == len(l.options)
        assert l.task and l.hint and l.concept and l.why


def test_lessons_start_undone_and_complete_by_doing_the_tasks():
    s = _session()
    assert lessons.is_sample(s)
    assert not any(lessons.status(s).values()), "nothing may count as done before the user does anything"
    for _ in range(8):                                    # a learner approving the sensible fixes
        pairs, ok = [], set()
        for i in s.scan():
            key = {"outliers": "keep", "out_of_range": "set_missing", "date_order_violation": "keep"}.get(i.kind, i.recommended)
            if key in {a.key for a in i.actions}:
                pairs.append((i, key))
                if i.get_action(key).risk is Risk.NEVER_AUTOMATIC:
                    ok.add(i.id)
        if not pairs:
            break
        s.apply_many(pairs, confirmed=ok)
    st = lessons.status(s)
    assert [k for k, v in st.items() if not v] == ["order"], st      # 'keep' does not fix reversed dates
    bad = {i.id: i for i in s.scan()}.get("date_order_violation:start_date|end_date") or \
        next(i for i in s._all_issues if i.kind == "date_order_violation")
    edits = {(r, "end_date"): s.df.loc[r, "start_date"] + pd.Timedelta(days=60) for r in bad.rows}
    s.apply_manual_edits(bad, edits)
    assert all(lessons.status(s).values())


def test_status_never_crashes_on_other_data():
    s = CleaningSession(pd.DataFrame({"a": [1, 2]}))
    assert not lessons.is_sample(s)
    st = lessons.status(s)                              # must not raise, even though the columns do not exist
    assert set(st) == {l.id for l in lessons.LESSONS} and all(isinstance(v, bool) for v in st.values())
    assert not st["spelling"] and not st["numbers"] and not st["dates"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
