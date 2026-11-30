"""Read Moodle exports from the exports/ folder into tidy tables.

Two kinds of files are understood:
  1. Assignment grading worksheets (View all submissions -> Download grading worksheet),
     named like  Grades-ECON101-HW1--12345.csv
  2. The gradebook export (Grades -> Export -> Excel or CSV, with feedback),
     columns like  "Assignment: HW1 (Real)", "Quiz: Quiz 1 (Real)", "... (Feedback)".
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).parent
WORKSHEET_NAME = re.compile(r"Grades-(?P<course>.+?)-(?P<item>.+?)--?(?P<id>\d+)\.csv$", re.I)
GRADEBOOK_COL = re.compile(
    r"^(?:(?P<module>[^:]+):\s*)?(?P<item>.+?)\s*\((?P<kind>Real|Percentage|Letter|Feedback)\)$", re.I
)
DURATION = {"day": 24.0, "hour": 1.0, "min": 1 / 60, "sec": 1 / 3600}


def load_rules(path: Path | None = None) -> dict:
    with open(path or ROOT / "course_rules.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def parse_moodle_time(value) -> pd.Timestamp | None:
    """'Sunday, 11 October 2026, 8:19 PM' -> Timestamp. '-' or empty -> None."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    if text in ("", "-"):
        return None
    for fmt in ("%A, %d %B %Y, %I:%M %p", "%d %B %Y, %I:%M %p", "%A, %d %B %Y, %H:%M"):
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return None


def parse_duration_hours(text: str) -> float:
    """'1 day 17 hours late' -> 41.0 ; '8 mins 40 secs late' -> 0.14"""
    hours = 0.0
    for num, unit in re.findall(r"(\d+)\s*(day|hour|min|sec)s?", text):
        hours += int(num) * DURATION[unit]
    return hours


def parse_status(status: str) -> dict:
    s = str(status or "")
    late = re.search(r"([\d\s\w]+?)\s+late", s)
    overdue = re.search(r"overdue by:\s*([^-]+)", s)
    late_hours = parse_duration_hours(late.group(1)) if late else 0.0
    return {
        "submitted": s.startswith("Submitted"),
        "no_submission": s.startswith("No submission"),
        "graded_flag": "Graded" in s,
        "resubmitted": "resubmitted" in s.lower(),
        "late_hours": late_hours,
        "late_days": math.ceil(late_hours / 24) if late_hours > 0 else 0,
        "overdue": bool(overdue),
    }


def read_worksheet(path: Path) -> pd.DataFrame:
    m = WORKSHEET_NAME.search(path.name)
    item = m.group("item") if m else path.stem
    df = pd.read_csv(path)
    rows = []
    for _, r in df.iterrows():
        st = parse_status(r.get("Status"))
        grade = pd.to_numeric(r.get("Grade"), errors="coerce")
        sub_t = parse_moodle_time(r.get("Last modified (submission)"))
        grade_t = parse_moodle_time(r.get("Last modified (grade)"))
        graded = not pd.isna(grade)
        feedback = r.get("Feedback comments")
        feedback = "" if pd.isna(feedback) else re.sub(r"<[^>]+>", " ", str(feedback)).strip()
        # A resubmission after grading needs another look.
        regrade = graded and st["resubmitted"] and sub_t is not None and grade_t is not None and sub_t > grade_t
        rows.append({
            "item": item,
            "student": r.get("Full name"),
            "email": str(r.get("Email address", "")).strip().lower(),
            "status_raw": r.get("Status"),
            "submitted": st["submitted"],
            "missing": st["no_submission"] and not graded,
            "graded": graded,
            "needs_grading": (st["submitted"] and not graded) or regrade,
            "regrade": regrade,
            "grade": grade,
            "max_grade": pd.to_numeric(r.get("Maximum grade"), errors="coerce"),
            "submitted_at": sub_t,
            "graded_at": grade_t if graded else None,
            "late_hours": st["late_hours"],
            "late_days": st["late_days"],
            "feedback": feedback,
        })
    return pd.DataFrame(rows)


def read_gradebook(path: Path) -> pd.DataFrame:
    """Long table: student, email, item, module, points, feedback."""
    raw = pd.read_excel(path) if path.suffix.lower() in (".xlsx", ".xls", ".ods") else pd.read_csv(path)
    first = raw.get("First name", "")
    last = raw.get("Last name", "")
    names = (first.astype(str) + " " + last.astype(str)).str.strip() if isinstance(first, pd.Series) else raw.get("Full name")
    emails = raw.get("Email address", pd.Series([""] * len(raw))).astype(str).str.strip().str.lower()
    items: dict[str, dict] = {}
    for col in raw.columns:
        m = GRADEBOOK_COL.match(str(col))
        if not m:
            continue
        name = m.group("item").strip()
        kind = m.group("kind").lower()
        if name.lower().startswith("course total"):
            name = "Course total"
        items.setdefault(name, {"module": (m.group("module") or "").strip()})[kind] = col
    rows = []
    for name, cols in items.items():
        if "real" not in cols:
            continue
        for i in range(len(raw)):
            pts = pd.to_numeric(raw.at[i, cols["real"]], errors="coerce")
            fb = raw.at[i, cols["feedback"]] if "feedback" in cols else ""
            fb = "" if pd.isna(fb) or str(fb).strip() == "-" else re.sub(r"<[^>]+>", " ", str(fb)).strip()
            rows.append({"student": names.iloc[i], "email": emails.iloc[i], "item": name,
                         "module": cols["module"], "points": pts, "feedback": fb})
    return pd.DataFrame(rows)


def load_exports(folder: Path | None = None) -> dict:
    """Read every export in the folder. Returns {'worksheets': df, 'gradebook': df|None, 'files': [...]}."""
    folder = Path(folder or ROOT / "exports")
    sheets, gradebook, files = [], None, []
    groups = None
    for path in sorted(folder.glob("*")):
        if path.name.startswith(("~", ".")):
            continue
        if path.name.lower() == "groups.csv":  # group, student  (from fetch_exports.py or typed by hand)
            groups = pd.read_csv(path)
            groups["student_key"] = groups["student"].astype(str).str.strip().str.lower()
            continue
        try:
            if WORKSHEET_NAME.search(path.name):
                sheets.append(read_worksheet(path))
                files.append(path.name)
            elif path.suffix.lower() in (".xlsx", ".xls", ".ods", ".csv"):
                gb = read_gradebook(path)
                if not gb.empty:
                    gradebook = gb
                    files.append(path.name)
        except Exception as e:  # a broken file should not take the dashboard down
            print(f"Skipped {path.name}: {e}")
    ws = pd.concat(sheets, ignore_index=True) if sheets else pd.DataFrame()
    newest = max((p.stat().st_mtime for p in folder.glob("*") if p.is_file()), default=None)
    return {"worksheets": ws, "gradebook": gradebook, "files": files, "groups": groups,
            "updated_at": pd.Timestamp.fromtimestamp(newest) if newest else None}


def load_api_cache() -> dict:
    """What sync_api.py saved last time."""
    cache = ROOT / "cache"
    ws_p, gb_p, log = cache / "worksheets.pkl", cache / "gradebook.pkl", cache / "last_sync.txt"
    if not ws_p.exists():
        return {"worksheets": pd.DataFrame(), "gradebook": None, "files": [], "groups": None, "updated_at": None}
    updated = pd.Timestamp(log.read_text(encoding="utf-8").splitlines()[0]) if log.exists() else None
    return {"worksheets": pd.read_pickle(ws_p), "gradebook": pd.read_pickle(gb_p),
            "files": ["Moodle API"], "groups": None, "updated_at": updated}


def load_data(rules: dict, folder: Path | None = None) -> dict:
    """Files or API cache, depending on `source` in course_rules.yaml (demo always uses files)."""
    if rules.get("source") == "api" and folder is None:
        return load_api_cache()
    return load_exports(folder)
