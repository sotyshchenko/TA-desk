"""Make shareable copies of your exports: names -> Student 01, emails -> s01@example.com.
The same student gets the same number in every file. Originals are not touched.

Run:  py anonymize.py            (reads exports/, writes exports_anonymized/)
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

SRC, DST = Path("exports"), Path("exports_anonymized")
DST.mkdir(exist_ok=True)


def read(path: Path) -> pd.DataFrame:
    return pd.read_excel(path) if path.suffix.lower() in (".xlsx", ".xls") else pd.read_csv(path)


files = [p for p in SRC.glob("*") if p.suffix.lower() in (".csv", ".xlsx", ".xls")]
frames = {p: read(p) for p in files}

people: dict[str, dict] = {}
for df in frames.values():
    if "Email address" not in df.columns:
        continue
    for i, row in df.iterrows():
        email = str(row["Email address"]).strip().lower()
        if email and email not in people:
            people[email] = {"n": len(people) + 1, "names": set()}
        full = row.get("Full name")
        if pd.isna(full) or not full:
            full = f"{row.get('First name', '')} {row.get('Last name', '')}".strip()
        if full:
            people[email]["names"].add(str(full))
            people[email]["names"].update(p for p in str(full).split() if len(p) > 2)

replacements = []
for email, p in people.items():
    alias = f"Student {p['n']:02d}"
    for name in p["names"]:
        replacements.append((name, alias))
replacements.sort(key=lambda kv: -len(kv[0]))
NAME_COLS = {"Full name", "First name", "Last name"}
DROP_COLS = {"ID number", "Institution", "Department", "Phone", "Mobile phone", "Username"}


def scrub(text):
    if not isinstance(text, str):
        return text
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", text)
    for name, alias in replacements:
        text = re.sub(rf"\b{re.escape(name)}\b", alias, text, flags=re.I)
    return text


for path, df in frames.items():
    df = df.drop(columns=[c for c in df.columns if c in DROP_COLS])
    if "Email address" in df.columns:
        nums = df["Email address"].astype(str).str.strip().str.lower().map(lambda e: people.get(e, {}).get("n", 0))
        for col in NAME_COLS & set(df.columns):
            df[col] = nums.map(lambda n: f"Student {n:02d}") if col != "Last name" else ""
        if "Identifier" in df.columns:
            df["Identifier"] = nums.map(lambda n: f"Participant {n:05d}")
        df["Email address"] = nums.map(lambda n: f"s{n:02d}@example.com")
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].map(scrub)
    out = DST / path.name
    df.to_excel(out, index=False) if path.suffix.lower() in (".xlsx", ".xls") else df.to_csv(out, index=False)
    print(f"wrote {out}")

print(f"\n{len(people)} students replaced. Open a file and search for a real surname before sharing.")
