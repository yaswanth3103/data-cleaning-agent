"""Creates samples/messy_customers.xlsx with known, planted problems for testing the agent.

Planted problems (so you can check the agent finds them):
  - extra spaces in names/cities           - 'N/A' / '-' / 'unknown' placeholders
  - salary stored as text with commas/₹    - mixed date formats in signup_date
  - city spelled 'Hyderabad','hyderabad','Hyd','Hyderabd'
  - ~5% missing ages                       - 6 exact duplicate rows
  - salary outliers (extra zero typos)     - ages of -3 and 250
  - end_date earlier than start_date       - 2 empty rows
"""
import random

import numpy as np
import pandas as pd

random.seed(42)
np.random.seed(42)
N = 300

first = ["Aarav", "Diya", "Rohan", "Sneha", "Kiran", "Meera", "Vikram", "Anika", "Rahul", "Priya"]
last = ["Reddy", "Sharma", "Rao", "Khan", "Patel", "Naidu", "Iyer", "Gupta"]
cities = ["Hyderabad", "Bengaluru", "Chennai", "Mumbai", "Pune"]

rows = []
for i in range(N):
    start = pd.Timestamp("2023-01-01") + pd.Timedelta(days=random.randint(0, 600))
    end = start + pd.Timedelta(days=random.randint(30, 400))
    rows.append({
        "customer_id": f"C{1000 + i}",
        "name": f"{random.choice(first)} {random.choice(last)}",
        "age": int(np.clip(np.random.normal(34, 9), 19, 65)),
        "city": random.choices(cities, weights=[5, 3, 2, 2, 1])[0],
        "salary": int(np.random.normal(60000, 12000)),
        "plan": random.choice(["Basic", "Pro", "Premium"]),
        "signup_date": start.strftime("%d-%m-%Y"),
        "start_date": start,
        "end_date": end,
    })
df = pd.DataFrame(rows)

# --- plant the problems
df["name"] = df["name"].map(lambda s: f"  {s} " if random.random() < 0.12 else s)
df["city"] = df["city"].map(lambda c: {"Hyderabad": random.choice(["Hyderabad"] * 4 + ["hyderabad", "Hyd", "Hyderabd", "HYDERABAD "])}.get(c, c))
df.loc[df.sample(frac=0.05, random_state=1).index, "age"] = np.nan
df.loc[[10, 55], "age"] = [-3, 250]
df.loc[df.sample(8, random_state=2).index, "plan"] = "N/A"
df.loc[df.sample(6, random_state=3).index, "city"] = "-"

df["salary"] = df["salary"].astype(object)
df.loc[[7, 120, 233], "salary"] = [600000, 6000000, 590000]              # extra-zero typos
df["salary"] = df["salary"].map(lambda v: f"₹{v:,}" if isinstance(v, (int, np.integer)) and random.random() < 0.5 else v)
df.loc[[30, 31], "salary"] = ["unknown", "N/A"]

alt = {0: "%d-%m-%Y", 1: "%d/%m/%Y", 2: "%d %b %Y", 3: "%Y-%m-%d"}
df["signup_date"] = [pd.to_datetime(d, dayfirst=True).strftime(alt[i % 4]) for i, d in enumerate(df["signup_date"])]

df.loc[[40, 41, 42], "end_date"] = df.loc[[40, 41, 42], "start_date"] - pd.Timedelta(days=20)

dupes = df.sample(6, random_state=5)
df = pd.concat([df, dupes], ignore_index=True)
empty = pd.DataFrame([{c: np.nan for c in df.columns}] * 2)
df = pd.concat([df.iloc[:100], empty, df.iloc[100:]], ignore_index=True)

df.to_excel("samples/messy_customers.xlsx", index=False)
print("wrote samples/messy_customers.xlsx", df.shape)
