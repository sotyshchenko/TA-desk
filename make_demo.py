"""Create fake Moodle exports in demo_exports/ for screenshots and demos.
Run:  py make_demo.py   then   set DEMO=1   and   streamlit run app.py
All names, grades and comments are generated.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

random.seed(7)
OUT = Path(__file__).parent / "demo_exports"
OUT.mkdir(exist_ok=True)
for old in OUT.glob("*"):
    old.unlink()

FIRST = ["Anna", "Bohdan", "Daria", "Dmytro", "Iryna", "Kateryna", "Maksym", "Mariia", "Nazar", "Oksana",
         "Oleh", "Polina", "Roman", "Sofiia", "Taras", "Viktoriia", "Yaroslav", "Yuliia", "Zakhar", "Olena"]
LAST = ["Melnyk", "Kovalenko", "Bondar", "Tkachuk", "Kravets", "Oliinyk", "Shevchuk", "Polishchuk", "Lysenko",
        "Moroz", "Marchenko", "Savchuk", "Rudenko", "Pavlenko", "Klymenko"]
STUDENTS = []
used = set()
while len(STUDENTS) < 40:
    f, l = random.choice(FIRST), random.choice(LAST)
    if (f, l) in used:
        continue
    used.add((f, l))
    STUDENTS.append({"name": f"{f} {l}", "email": f"{f.lower()}.{l.lower()}@demo.edu",
                     "skill": random.betavariate(5, 2)})

COMMENTS = [
    "Use associative wording: say income is associated with age, not that age has an effect on income.",
    "In Task 6, discuss the form of each relationship (linear or not, outliers), not only its direction.",
    "Comment on R-squared: what share of the variation in income does the model explain?",
    "Give units in your interpretation: income is in USD 10,000.",
    "Interpret the diagonal of the covariance matrix (variances) and the signs of the covariances.",
    "Justify the log transformation from the skewness, and use log(x + 1) to keep the zeros.",
    "A binary variable can't be normally distributed, so the normality test isn't meaningful for it.",
    "Flag the ages close to 0 as likely data errors.",
    "The intercept at age 0 is outside the data, so it isn't meaningful.",
    "Write interpretations as text outside the code chunks so they are not cut off.",
]
PRAISE = ["Checking normality after the log transform was a nice touch.", "Good work on the plots and tests.",
          "Using robust standard errors here was a good choice."]
NOW = datetime(2026, 11, 27, 10, 0)
HW_DUE = {"HW1": datetime(2026, 10, 11, 23, 59), "HW2": datetime(2026, 10, 25, 23, 59),
          "HW3": datetime(2026, 11, 8, 23, 59), "HW4": datetime(2026, 11, 22, 23, 59)}


def fmt(t: datetime) -> str:
    return t.strftime("%A, %d %B %Y, %I:%M %p").replace(" 0", " ")


def human(delta: timedelta) -> str:
    d, h = delta.days, delta.seconds // 3600
    m = (delta.seconds % 3600) // 60
    parts = ([f"{d} day{'s' if d != 1 else ''}"] if d else []) + ([f"{h} hours"] if h else []) + \
            ([f"{m} mins"] if not d and m else [])
    return " ".join(parts) or "1 min"


gb_rows = {s["email"]: {"First name": s["name"].split()[0], "Last name": s["name"].split()[1],
                        "Email address": s["email"]} for s in STUDENTS}
for k, (hw, due) in enumerate(HW_DUE.items(), 1):
    rows = []
    graded_share = {1: 1.0, 2: 1.0, 3: 0.7, 4: 0.25}[k]
    for i, s in enumerate(STUDENTS, 1):
        r = random.random()
        if r < 0.08 + (0.25 if s["skill"] < 0.45 else 0):
            status = f"No submission - Assignment is overdue by: {human(NOW - due)} -  - "
            rows.append([f"Participant {9000 + i}", s["name"], s["email"], status, "", 5, "Yes", "-", "-", ""])
            continue
        late = timedelta(hours=random.choice([0] * 8 + [3, 20, 30, 50, 120]))
        sub_t = due - timedelta(hours=random.randint(1, 72)) + late
        late_txt = f" - {human(late)} late" if late else ""
        if random.random() < graded_share:
            grade = 5 if s["skill"] > 0.8 and random.random() < 0.6 else (4 if s["skill"] > 0.45 else random.choice([2, 3, 4]))
            n = 1 if grade == 5 else random.randint(2, 4)
            fb = " ".join(random.sample(PRAISE, 1) + random.sample(COMMENTS, n))
            gt = sub_t + timedelta(days=random.randint(3, 9))
            status = f"Submitted for grading{late_txt} - Graded -  - "
            rows.append([f"Participant {9000 + i}", s["name"], s["email"], status, grade, 5, "Yes", fmt(sub_t), fmt(gt), fb])
            gb_rows[s["email"]][f"Assignment: {hw} (Real)"] = grade
            gb_rows[s["email"]][f"Assignment: {hw} (Feedback)"] = fb
        else:
            status = f"Submitted for grading{late_txt} -  - "
            rows.append([f"Participant {9000 + i}", s["name"], s["email"], status, "", 5, "Yes", fmt(sub_t), fmt(sub_t), ""])
    cols = ["Identifier", "Full name", "Email address", "Status", "Grade", "Maximum grade", "Grade can be changed",
            "Last modified (submission)", "Last modified (grade)", "Feedback comments"]
    pd.DataFrame(rows, columns=cols).to_csv(OUT / f"Grades-DEMO_ECON-{hw}--{100 + k}.csv", index=False)

for s in STUDENTS:
    row = gb_rows[s["email"]]
    for q in range(1, 7):
        row[f"Quiz: Quiz {q} (Real)"] = 0 if random.random() < 0.1 else round(min(5, max(0, random.gauss(5 * s["skill"], 1))), 1)
    row["Assignment: Midterm (Real)"] = round(min(35, max(5, random.gauss(35 * s["skill"], 5))), 1)
    row["Assignment: Pitch (Real)"] = random.choice([3, 4, 4, 5, 5])
pd.DataFrame(gb_rows.values()).to_excel(OUT / "DEMO_ECON Grades.xlsx", index=False)
pd.DataFrame([{"group": f"Group {1 + i % 3}", "student": s["name"]} for i, s in enumerate(STUDENTS)]).to_csv(
    OUT / "groups.csv", index=False)
print(f"Wrote {len(list(OUT.glob('*')))} demo files to {OUT}")
