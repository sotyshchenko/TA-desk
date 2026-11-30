"""Everything the dashboard and the email show, as plain DataFrames."""
from __future__ import annotations

import re

import pandas as pd


def filter_students(df: pd.DataFrame, rules: dict) -> pd.DataFrame:
    mine = {e.strip().lower() for e in rules.get("my_students") or []}
    if df is None or df.empty or not mine:
        return df
    return df[df["email"].isin(mine)]


def filter_group(df: pd.DataFrame | None, groups: pd.DataFrame | None, group: str | None):
    """Keep only students in the chosen group (matched by full name, case-insensitive)."""
    if df is None or df.empty or groups is None or not group:
        return df
    names = set(groups.loc[groups["group"] == group, "student_key"])
    return df[df["student"].astype(str).str.strip().str.lower().isin(names)]


def component_of(item: str, rules: dict, module: str = "") -> str | None:
    for comp, spec in rules["components"].items():
        if re.search(spec["pattern"], str(item), re.I):
            return comp
    if str(module).lower().startswith("quiz"):
        return "quizzes"
    return None


# ---------- grading ----------

def late_penalty(late_days: int, rules: dict) -> str:
    hw = rules["components"]["homework"]
    if late_days <= 0:
        return ""
    if late_days > hw["zero_after_days"]:
        return "0 points (over 4 days)"
    return f"−{late_days * hw['late_penalty_per_day']}"


def grading_queue(ws: pd.DataFrame, rules: dict, now: pd.Timestamp | None = None) -> pd.DataFrame:
    if ws.empty:
        return pd.DataFrame()
    now = now or pd.Timestamp.now()
    q = ws[ws["needs_grading"]].copy()
    q["days_waiting"] = (now - pd.to_datetime(q["submitted_at"])).dt.days
    q["penalty"] = q["late_days"].apply(lambda d: late_penalty(int(d), rules))
    q["note"] = q.apply(lambda r: "resubmitted" if r["regrade"] else ("late" if r["late_days"] else ""), axis=1)
    cols = ["student", "item", "submitted_at", "days_waiting", "late_days", "penalty", "note", "email"]
    return q.sort_values("submitted_at")[cols].reset_index(drop=True)


def assignment_progress(ws: pd.DataFrame) -> pd.DataFrame:
    if ws.empty:
        return pd.DataFrame()
    g = ws.groupby("item")
    out = pd.DataFrame({
        "students": g.size(),
        "submitted": g["submitted"].sum(),
        "graded": g["graded"].sum(),
        "to_grade": g["needs_grading"].sum(),
        "missing": g["missing"].sum(),
        "late": g["late_days"].apply(lambda s: (s > 0).sum()),
        "average": g["grade"].mean().round(2),
        "max_grade": g["max_grade"].max(),
    }).reset_index()
    out["full_marks_share"] = (g.apply(lambda d: (d["grade"] >= d["max_grade"]).sum() / max(d["graded"].sum(), 1))
                               .round(2).values)
    return out


def score_distribution(ws: pd.DataFrame, gb: pd.DataFrame | None, item: str) -> pd.Series:
    pts = ws.loc[ws["item"] == item, "grade"] if not ws.empty else pd.Series(dtype=float)
    if (pts.dropna().empty) and gb is not None:
        pts = gb.loc[gb["item"] == item, "points"]
    return pts.dropna()


# ---------- totals and danger zone ----------

def _student_items(ws: pd.DataFrame, gb: pd.DataFrame | None, rules: dict) -> pd.DataFrame:
    """One row per student x item with points (NaN = not graded yet) and a 'missed' flag."""
    frames = []
    if gb is not None and not gb.empty:
        g = gb[gb["item"] != "Course total"].copy()
        g["component"] = [component_of(i, rules, m) for i, m in zip(g["item"], g["module"])]
        g["missed"] = None  # unknown from the gradebook; worksheets fill it in
        frames.append(g[["student", "email", "item", "component", "points", "missed"]])
    if ws is not None and not ws.empty:
        w = ws.copy()
        w["component"] = [component_of(i, rules) or "homework" for i in w["item"]]
        w["points"] = w["grade"]
        w["missed"] = w["missing"] & w["status_raw"].astype(str).str.contains("overdue")
        w.loc[w["missed"], "points"] = 0.0
        w = w[["student", "email", "item", "component", "points", "missed"]]
        if frames:  # gradebook wins where it has a number; worksheets fill the gaps
            base = frames[0].set_index(["email", "item"])
            w = w.set_index(["email", "item"])
            base = base.combine_first(w) if not base.empty else w
            frames = [base.reset_index()]
        else:
            frames.append(w)
    if not frames:
        return pd.DataFrame(columns=["student", "email", "item", "component", "points", "missed"])
    out = frames[0]
    out["missed"] = out["missed"].fillna(False).astype(bool)
    return out[out["component"].notna()]


def student_totals(ws: pd.DataFrame, gb: pd.DataFrame | None, rules: dict) -> pd.DataFrame:
    comps = rules["components"]
    hw, qz = comps["homework"], comps["quizzes"]
    items = _student_items(ws, gb, rules)
    rows = []
    for (email, student), d in items.groupby(["email", "student"]):
        graded = d.dropna(subset=["points"])
        earned = possible = 0.0
        flags = []
        # homework: 4 base + bonus; bonus capped overall
        h = graded[graded["component"] == "homework"]
        base = h["points"].clip(upper=hw["points_each"]).sum()
        bonus = min((h["points"] - hw["points_each"]).clip(lower=0).sum(), hw["bonus_cap_total"])
        earned += base + bonus
        possible += len(h) * hw["points_each"]
        n_missed_hw = int(d[(d["component"] == "homework")]["missed"].sum())
        if n_missed_hw:
            flags.append(f"{n_missed_hw} homework{'s' if n_missed_hw > 1 else ''} missing")
        # quizzes: best N
        q = graded[graded["component"] == "quizzes"]["points"].sort_values(ascending=False)
        earned += q.head(qz["best_of"]).sum()
        possible += min(len(q), qz["best_of"]) * qz["points_each"]
        zero_quizzes = int((q == 0).sum())
        if zero_quizzes >= comps["quizzes"]["count"] - qz["best_of"]:
            flags.append("quiz drop allowance used up")
        # midterm and project: as graded
        mid = graded[graded["component"] == "midterm"]
        earned += mid["points"].sum()
        possible += comps["midterm"]["points"] if len(mid) else 0
        proj = graded[graded["component"] == "project"]
        earned += proj["points"].sum()
        proj_possible = 0.0
        for item in proj["item"]:
            proj_possible += next((pts for key, pts in comps["project"]["parts"].items()
                                   if key.lower() in str(item).lower()), 0)
        possible += proj_possible

        # ---- prediction: each component's remaining points at the student's own rate for it ----
        overall = min(earned / possible, 1.0) if possible else None
        hw_rate = min(base / (len(h) * hw["points_each"]), 1.0) if len(h) else overall
        q_rate = (q.mean() / qz["points_each"]) if len(q) else overall
        proj_rate = (proj["points"].sum() / proj_possible) if proj_possible else overall
        mid_rate = overall
        remaining = {
            "homework": (max(hw["count"] - len(h), 0) * hw["points_each"], hw_rate),
            "quizzes": (max(qz["best_of"] - len(q), 0) * qz["points_each"], q_rate),
            "midterm": (0 if len(mid) else comps["midterm"]["points"], mid_rate),
            "project": (max(comps["project"]["points"] - proj_possible, 0), proj_rate),
        }
        rem_total = sum(pts for pts, _ in remaining.values())
        expected = sum(pts * min(rate, 1.0) for pts, rate in remaining.values() if rate is not None)
        # uncertainty: spread of this student's own results (share of max per graded item)
        shares = []
        for _, r in graded.iterrows():
            mx = {"homework": hw["points_each"], "quizzes": qz["points_each"],
                  "midterm": comps["midterm"]["points"]}.get(r["component"])
            if r["component"] == "project":
                mx = next((pts for key, pts in comps["project"]["parts"].items()
                           if key.lower() in str(r["item"]).lower()), None)
            if mx:
                shares.append(min(r["points"] / mx, 1.0))
        spread = float(pd.Series(shares).std()) if len(shares) >= 3 else 0.15
        rate_mid = expected / rem_total if rem_total else 0.0
        rows.append({"student": student, "email": email, "earned": round(earned, 2),
                     "possible_so_far": possible, "missed_hw": n_missed_hw, "flags": ", ".join(flags),
                     "remaining": rem_total, "rate": overall if overall is not None else 0.0,
                     "predicted": earned + expected,
                     "predicted_low": earned + rem_total * max(rate_mid - spread, 0.0),
                     "predicted_high": earned + rem_total * min(rate_mid + spread, 1.0)})
    return pd.DataFrame(rows)


# Common Ukrainian ECTS scale, used when course_rules.yaml has no grade_scale. Check against your institution's.
DEFAULT_SCALE = {"A": 90, "B": 82, "C": 74, "D": 64, "E": 60, "FX": 35, "F": 0}


def grade_scale(rules: dict) -> dict:
    return rules.get("grade_scale") or DEFAULT_SCALE


def letter_grade(total: float | None, rules: dict) -> str:
    if total is None or pd.isna(total):
        return ""
    for letter, minimum in grade_scale(rules).items():
        if total >= minimum:
            return letter
    return ""


def danger_zone(ws: pd.DataFrame, gb: pd.DataFrame | None, rules: dict) -> pd.DataFrame:
    t = student_totals(ws, gb, rules)
    if t.empty:
        return t
    cap, thr = rules["total_cap"], rules["pass_threshold"]
    for col in ("predicted", "predicted_low", "predicted_high"):
        t[col] = t[col].clip(upper=cap).round(1)
    t["projected"] = t["predicted"]  # older name, kept for the email
    t["needed_rate"] = ((thr - t["earned"]) / t["remaining"].where(t["remaining"] > 0)).round(2)

    min_points = rules.get("min_points_for_projection", 10)

    def status(r):
        if r["possible_so_far"] < min_points:
            return "Not enough data"
        if r["earned"] + r["remaining"] < thr:
            return "Can't pass"
        if r["predicted"] < thr:
            return "At risk"
        if r["predicted"] < thr + 5 or r["predicted_low"] < thr:
            return "Borderline"
        return "On track"

    t["status"] = t.apply(status, axis=1)
    no_data = t["status"] == "Not enough data"
    t.loc[no_data, ["predicted", "predicted_low", "predicted_high", "projected", "needed_rate"]] = None
    t["grade"] = t["predicted"].map(lambda x: letter_grade(x, rules))
    lo = t["predicted_low"].map(lambda x: letter_grade(x, rules))
    hi = t["predicted_high"].map(lambda x: letter_grade(x, rules))
    t["grade_range"] = [f"{a}–{b}" if a and b and a != b else (a or "") for a, b in zip(lo, hi)]
    order = {"Can't pass": 0, "At risk": 1, "Borderline": 2, "Not enough data": 3, "On track": 4}
    t["_o"] = t["status"].map(order)
    return t.sort_values(["_o", "predicted"]).drop(columns="_o").reset_index(drop=True)


def summary(ws: pd.DataFrame, gb: pd.DataFrame | None, rules: dict, now: pd.Timestamp | None = None) -> dict:
    now = now or pd.Timestamp.now()
    dz = danger_zone(ws, gb, rules)
    q = grading_queue(ws, rules, now)
    graded_week = 0
    if not ws.empty:
        ga = pd.to_datetime(ws["graded_at"])
        graded_week = int(((now - ga).dt.days < 7).sum())
    return {
        "to_grade": len(q),
        "waiting_over_5_days": int((q["days_waiting"] > 5).sum()) if not q.empty else 0,
        "graded_this_week": graded_week,
        "class_rate": (round(float(dz.loc[dz["possible_so_far"] > 0, "rate"].mean()) * 100, 1)
                       if not dz.empty and (dz["possible_so_far"] > 0).any() else None),
        "at_risk": int(dz["status"].isin(["Can't pass", "At risk"]).sum()) if not dz.empty else 0,
        "borderline": int((dz["status"] == "Borderline").sum()) if not dz.empty else 0,
    }
