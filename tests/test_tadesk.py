import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))
import loaders  # noqa: E402
import metrics  # noqa: E402

RULES = loaders.load_rules()


def test_status_parsing():
    s = loaders.parse_status("Submitted for grading - 1 day 17 hours late -  - ")
    assert s["submitted"] and s["late_days"] == 2 and round(s["late_hours"]) == 41
    s = loaders.parse_status("No submission - Assignment is overdue by: 46 days 1 hour -  - ")
    assert s["no_submission"] and s["overdue"] and s["late_days"] == 0
    s = loaders.parse_status("Submitted for grading - 10 days 15 hours late - Graded - resubmitted -  - ")
    assert s["resubmitted"] and s["graded_flag"]


def test_time_parsing():
    t = loaders.parse_moodle_time("Sunday, 11 October 2026, 8:19 PM")
    assert t == pd.Timestamp("2026-10-11 20:19")
    assert loaders.parse_moodle_time("-") is None


def test_late_penalty_rules():
    assert metrics.late_penalty(0, RULES) == ""
    assert metrics.late_penalty(2, RULES) == "−2"
    assert metrics.late_penalty(5, RULES).startswith("0 points")


def _ws(rows):
    base = {"student": "A", "email": "a@x", "status_raw": "", "submitted": True, "missing": False, "graded": True,
            "needs_grading": False, "regrade": False, "max_grade": 5, "submitted_at": pd.Timestamp("2026-10-01"),
            "graded_at": pd.Timestamp("2026-10-05"), "late_hours": 0, "late_days": 0, "feedback": ""}
    return pd.DataFrame([{**base, **r} for r in rows])


def test_bonus_capped_and_missing_counts_zero():
    ws = _ws([{"item": f"HW{i}", "grade": 5.0} for i in range(1, 5)] +
             [{"item": "HW5", "grade": float("nan"), "graded": False, "missing": True,
               "status_raw": "No submission - Assignment is overdue by: 2 days", "submitted": False}])
    t = metrics.student_totals(ws, None, RULES).iloc[0]
    assert t["earned"] == 4 * 4 + 4          # 4 bonus points, under the cap of 5
    assert t["possible_so_far"] == 5 * 4      # missed HW counts as possible
    assert "1 homework missing" in t["flags"]


def test_best_five_quizzes():
    gb = pd.DataFrame([{"student": "A", "email": "a@x", "item": f"Quiz {i}", "module": "Quiz",
                        "points": p, "feedback": ""} for i, p in enumerate([5, 5, 5, 5, 5, 0, 0, 0], 1)])
    t = metrics.student_totals(pd.DataFrame(), gb, RULES).iloc[0]
    assert t["earned"] == 25 and t["possible_so_far"] == 25


def test_not_enough_data_has_no_projection():
    ws = _ws([{"item": "HW1", "grade": 2.0}])
    dz = metrics.danger_zone(ws, None, RULES)
    assert dz.iloc[0]["status"] == "Not enough data"


def test_prediction_and_letter():
    gb = pd.DataFrame(
        [{"student": "A", "email": "a@x", "item": f"Quiz {i}", "module": "Quiz", "points": 4.0, "feedback": ""}
         for i in range(1, 6)] +
        [{"student": "A", "email": "a@x", "item": "Midterm", "module": "Assignment", "points": 28.0, "feedback": ""}])
    ws = _ws([{"item": f"HW{i}", "grade": 4.0} for i in range(1, 5)])
    dz = metrics.danger_zone(ws, gb, RULES).iloc[0]
    # earned 16 + 20 + 28 = 64 of 76 possible; HW5 (4 pts) at 100%, project (20) at overall rate 64/76
    assert dz["earned"] == 64
    assert abs(dz["predicted"] - (64 + 4 + 20 * 64 / 76)) < 0.2
    assert dz["predicted_low"] <= dz["predicted"] <= dz["predicted_high"]
    assert dz["grade"] == metrics.letter_grade(dz["predicted"], RULES) == "B"
