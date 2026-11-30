"""Sync from the Moodle web-service API instead of export files.

Needs a *web service* token (from the Moodle admin, or the mobile-app token), not a
"personal access token" of the new 5.3 REST API, which has no grades yet.

.env:  MOODLE_URL=https://moodle.your-university.edu   MOODLE_TOKEN=...
course_rules.yaml:  source: api   and   moodle_course: "Introduction to Econometrics"

Run:  py sync_api.py     (the dashboard's "Sync now" button does the same)
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).parent
CACHE = ROOT / "cache"


class MoodleError(RuntimeError):
    pass


def call(fn: str, **params):
    url = os.environ["MOODLE_URL"].rstrip("/") + "/webservice/rest/server.php"
    data = {"wstoken": os.environ["MOODLE_TOKEN"].strip(), "wsfunction": fn, "moodlewsrestformat": "json"}
    for key, value in params.items():
        if isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                data[f"{key}[{i}]"] = v
        else:
            data[key] = value
    r = requests.post(url, data=data, timeout=120)
    r.raise_for_status()
    out = r.json()
    if isinstance(out, dict) and "exception" in out:
        hint = " (this token can't call it: ask the admin to add it)" if out.get("errorcode") in (
            "accessexception", "webservicefunctionnotfound") else ""
        raise MoodleError(f"{fn}: {out.get('errorcode')} - {out.get('message')}{hint}")
    return out


def ts(value) -> pd.Timestamp | None:
    return pd.Timestamp.fromtimestamp(int(value)) if value and int(value) > 0 else None


def strip_html(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(text or ""))).strip()


def find_course(name: str, api=call) -> dict:
    me = api("core_webservice_get_site_info")
    courses = api("core_enrol_get_users_courses", userid=me["userid"])
    match = [c for c in courses if name.lower() in c["fullname"].lower() or name.lower() == c.get("shortname", "").lower()]
    if not match:
        listed = "\n".join(f"  {c['id']}: {c['fullname']}" for c in courses)
        raise MoodleError(f"No course matching '{name}'. Your courses:\n{listed}")
    return match[0]


def fetch(course_id: int, api=call, now: pd.Timestamp | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (worksheets, gradebook) in the same shape loaders.py produces from files."""
    now = now or pd.Timestamp.now()
    users = api("core_enrol_get_enrolled_users", courseid=course_id)
    students = {u["id"]: u for u in users
                if any(r.get("shortname") == "student" for r in u.get("roles", []))} or {u["id"]: u for u in users}

    # gradebook: every item incl. quizzes, midterm, and the feedback text
    gb_rows, feedback = [], {}
    report = api("gradereport_user_get_grade_items", courseid=course_id)
    for ug in report.get("usergrades", []):
        uid = ug["userid"]
        if uid not in students:
            continue
        for gi in ug.get("gradeitems", []):
            name = "Course total" if gi.get("itemtype") == "course" else (gi.get("itemname") or "")
            if not name:
                continue
            fb = strip_html(gi.get("feedback"))
            feedback[(uid, name)] = fb
            gb_rows.append({"student": students[uid].get("fullname"), "email": students[uid].get("email", "").lower(),
                            "item": name, "module": "Quiz" if gi.get("itemmodule") == "quiz" else "Assignment",
                            "points": gi.get("graderaw"), "feedback": fb})
    gradebook = pd.DataFrame(gb_rows)
    if not gradebook.empty:
        gradebook["points"] = pd.to_numeric(gradebook["points"], errors="coerce")

    # assignments: submissions + grades -> one row per student x assignment
    assigns = []
    for c in api("mod_assign_get_assignments", courseids=[course_id]).get("courses", []):
        assigns += c.get("assignments", [])
    ids = [a["id"] for a in assigns]
    subs, grades = {}, {}
    if ids:
        for a in api("mod_assign_get_submissions", assignmentids=ids).get("assignments", []):
            for s in a.get("submissions", []):
                subs[(a["assignmentid"], s["userid"])] = s
        for a in api("mod_assign_get_grades", assignmentids=ids).get("assignments", []):
            for g in a.get("grades", []):
                val = pd.to_numeric(g.get("grade"), errors="coerce")
                if val is not None and val >= 0:  # Moodle uses -1 for "no grade"
                    grades[(a["assignmentid"], g["userid"])] = (float(val), ts(g.get("timemodified")))
    rows = []
    for a in assigns:
        due = ts(a.get("duedate"))
        for uid, u in students.items():
            s = subs.get((a["id"], uid), {})
            submitted = s.get("status") == "submitted"
            sub_t = ts(s.get("timemodified")) if submitted else None
            grade, grade_t = grades.get((a["id"], uid), (float("nan"), None))
            graded = grade == grade
            late_h = max(0.0, (sub_t - due).total_seconds() / 3600) if (sub_t is not None and due is not None) else 0.0
            overdue = (not submitted) and due is not None and now > due
            regrade = graded and sub_t is not None and grade_t is not None and sub_t > grade_t
            status = ("Submitted for grading" if submitted else "No submission") + \
                     (" - Assignment is overdue" if overdue else "") + (" - Graded" if graded else "")
            rows.append({
                "item": a["name"], "student": u.get("fullname"), "email": u.get("email", "").lower(),
                "status_raw": status, "submitted": submitted, "missing": (not submitted) and not graded and overdue,
                "graded": graded, "needs_grading": (submitted and not graded) or regrade, "regrade": regrade,
                "grade": grade, "max_grade": float(a.get("grade") or 0) or None,
                "submitted_at": sub_t, "graded_at": grade_t if graded else None,
                "late_hours": late_h, "late_days": int(-(-late_h // 24)) if late_h > 0 else 0,
                "feedback": feedback.get((uid, a["name"]), ""),
            })
    return pd.DataFrame(rows), gradebook


def sync(rules: dict | None = None) -> dict:
    import loaders

    load_dotenv(ROOT / ".env")
    rules = rules or loaders.load_rules()
    course = find_course(str(rules.get("moodle_course") or rules["course"]))
    ws, gb = fetch(course["id"])
    CACHE.mkdir(exist_ok=True)
    ws.to_pickle(CACHE / "worksheets.pkl")
    gb.to_pickle(CACHE / "gradebook.pkl")
    info = {"course": course["fullname"], "students": ws["email"].nunique() if not ws.empty else 0,
            "assignments": ws["item"].nunique() if not ws.empty else 0, "grade_items": len(gb)}
    (CACHE / "last_sync.txt").write_text(f"{pd.Timestamp.now():%Y-%m-%d %H:%M}\n{info}", encoding="utf-8")
    return info


if __name__ == "__main__":
    try:
        print(sync())
    except MoodleError as e:
        sys.exit(str(e))
