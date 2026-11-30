import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
import loaders  # noqa: E402
import metrics  # noqa: E402
import sync_api  # noqa: E402

DUE = int(pd.Timestamp("2026-10-11 23:59").timestamp())
H = 3600


def fake_api(fn, **p):
    if fn == "core_enrol_get_enrolled_users":
        return [{"id": 1, "fullname": "Ann A", "email": "ann@x", "roles": [{"shortname": "student"}]},
                {"id": 2, "fullname": "Bob B", "email": "bob@x", "roles": [{"shortname": "student"}]},
                {"id": 3, "fullname": "Cat C", "email": "cat@x", "roles": [{"shortname": "student"}]},
                {"id": 9, "fullname": "Sofiia T", "email": "ta@x", "roles": [{"shortname": "teacher"}]}]
    if fn == "gradereport_user_get_grade_items":
        return {"usergrades": [
            {"userid": 1, "gradeitems": [
                {"itemname": "HW1", "itemtype": "mod", "itemmodule": "assign", "graderaw": 4, "feedback": "<p>Use associative wording.</p>"},
                {"itemname": "Quiz 1", "itemtype": "mod", "itemmodule": "quiz", "graderaw": 3.5, "feedback": ""},
                {"itemname": None, "itemtype": "course", "graderaw": 7.5, "feedback": ""}]},
            {"userid": 2, "gradeitems": [{"itemname": "HW1", "itemtype": "mod", "itemmodule": "assign", "graderaw": None}]},
            {"userid": 9, "gradeitems": [{"itemname": "HW1", "itemtype": "mod", "itemmodule": "assign", "graderaw": None}]}]}
    if fn == "mod_assign_get_assignments":
        return {"courses": [{"id": 5, "assignments": [{"id": 77, "name": "HW1", "duedate": DUE, "grade": 5}]}]}
    if fn == "mod_assign_get_submissions":
        return {"assignments": [{"assignmentid": 77, "submissions": [
            {"userid": 1, "status": "submitted", "timemodified": DUE - 5 * H},
            {"userid": 2, "status": "submitted", "timemodified": DUE + 41 * H}]}]}
    if fn == "mod_assign_get_grades":
        return {"assignments": [{"assignmentid": 77, "grades": [
            {"userid": 1, "grade": "4.00000", "timemodified": DUE + 100 * H},
            {"userid": 2, "grade": "-1.00000", "timemodified": DUE + 100 * H}]}]}
    raise AssertionError(fn)


def test_fetch_shapes_match_file_loader():
    ws, gb = sync_api.fetch(5, api=fake_api, now=pd.Timestamp("2026-11-27"))
    assert set(ws["email"]) == {"ann@x", "bob@x", "cat@x"}          # teacher dropped
    ann, bob, cat = (ws.set_index("email").loc[e] for e in ("ann@x", "bob@x", "cat@x"))
    assert ann["graded"] and ann["grade"] == 4 and ann["feedback"] == "Use associative wording."
    assert bob["needs_grading"] and bob["late_days"] == 2               # -1 means no grade
    assert cat["missing"] and "overdue" in cat["status_raw"]
    assert "Course total" in set(gb["item"]) and gb.loc[gb["item"] == "Quiz 1", "module"].iloc[0] == "Quiz"
    # metrics run on API data exactly as on files
    rules = loaders.load_rules()
    assert len(metrics.grading_queue(ws, rules)) == 1
    assert not metrics.danger_zone(ws, gb, rules).empty
