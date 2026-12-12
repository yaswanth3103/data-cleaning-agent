"""Optional: run the agent on REAL public datasets and print what it finds.
Needs:  pip install scikit-learn seaborn      (seaborn downloads its sample files, so it needs internet)
Run:    python tests/real_world_check.py
Use it to look for false alarms: a good cleaning tool stays quiet on data that is mostly fine.
"""
import os
import sys
import tempfile
import time
import warnings

warnings.simplefilter("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import load_file, profile  # noqa: E402


def datasets(tmp):
    paths = []
    try:
        from sklearn import datasets as d
        for name, loader in [("iris", d.load_iris), ("wine", d.load_wine),
                             ("breast_cancer", d.load_breast_cancer), ("diabetes", d.load_diabetes)]:
            p = os.path.join(tmp, f"{name}.csv")
            loader(as_frame=True).frame.to_csv(p, index=False)
            paths.append(p)
    except Exception as e:
        print("(scikit-learn datasets skipped:", e, ")")
    try:
        import seaborn as sns
        for name in ("titanic", "penguins", "tips", "diamonds", "planets", "mpg"):
            try:
                p = os.path.join(tmp, f"{name}.csv")
                sns.load_dataset(name).to_csv(p, index=False)
                paths.append(p)
            except Exception:
                print(f"(seaborn dataset {name} skipped)")
    except Exception as e:
        print("(seaborn skipped:", e, ")")
    try:
        import matplotlib
        sample = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "sample_data")
        for f in ("msft.csv", "Stocks.csv"):
            if os.path.exists(os.path.join(sample, f)):
                paths.append(os.path.join(sample, f))
    except Exception:
        pass
    return paths


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for path in datasets(tmp):
            df, meta = load_file(path)
            t = time.time()
            issues = profile(df, meta=meta)
            kinds = {}
            for i in issues:
                kinds[i.kind] = kinds.get(i.kind, 0) + 1
            print(f"\n{os.path.basename(path):18} {str(df.shape):14} header_row={meta['header_row']}  "
                  f"{len(issues):2} issue(s)  {time.time() - t:4.1f}s   {kinds}")
            for i in issues:
                print(f"    [{i.severity:6}] {i.id[:44]:44} rows={len(i.rows):5}  conf={i.confidence:.2f}")
