"""Chart data (pure pandas, tested) and Altair charts for the dashboard."""
from __future__ import annotations

import re

import altair as alt
import pandas as pd

import metrics

BLUE, LIGHT_BLUE, ORANGE, GREY, RED, YELLOW, INK = (
    "#2F4AC0", "#A9B8F0", "#E8833A", "#D6D6D0", "#B42318", "#E9B949", "#5C5F66")
AGE_BUCKETS = ["0–3 days", "4–7 days", "8–14 days", "15+ days"]
AGE_COLORS = ["#FCD9BD", "#F6A86B", "#E8833A", "#B4541A"]  # older = darker
CELL_STATES = ["Graded", "Waiting", "Waiting, late", "Missing"]
CELL_COLORS = [BLUE, LIGHT_BLUE, ORANGE, GREY]
STATUSES = ["Can't pass", "At risk", "Borderline", "On track", "Not enough data"]
STATUS_COLORS = [RED, ORANGE, YELLOW, BLUE, GREY]
COMP_ORDER = {"homework": 0, "quizzes": 1, "midterm": 2, "project": 3}


# ---------- data prep ----------

def item_order(items, rules) -> list[str]:
    def key(it):
        comp = metrics.component_of(it, rules) or "zz"
        num = re.search(r"\d+", str(it))
        return (COMP_ORDER.get(comp, 9), int(num.group()) if num else 0, str(it))
    return sorted(set(items), key=key)


def backlog_by_age(queue: pd.DataFrame) -> pd.DataFrame:
    if queue.empty:
        return pd.DataFrame(columns=["item", "age", "n", "order"])
    q = queue.copy()
    q["age"] = pd.cut(q["days_waiting"].fillna(0), [-1, 3, 7, 14, 10_000], labels=AGE_BUCKETS).astype(str)
    out = q.groupby(["item", "age"]).size().reset_index(name="n")
    out["order"] = out["age"].map({a: i for i, a in enumerate(AGE_BUCKETS)})
    return out


def progress_long(prog: pd.DataFrame) -> pd.DataFrame:
    if prog.empty:
        return pd.DataFrame(columns=["item", "state", "n", "order"])
    graded = prog["graded"]
    long = pd.DataFrame({
        "item": list(prog["item"]) * 3,
        "state": ["Graded"] * len(prog) + ["To grade"] * len(prog) + ["Missing"] * len(prog),
        "n": list(graded) + list(prog["to_grade"]) + list(prog["missing"]),
    })
    long["order"] = long["state"].map({"Graded": 0, "To grade": 1, "Missing": 2})
    return long


def graded_per_week(ws: pd.DataFrame) -> pd.DataFrame:
    if ws.empty or ws["graded_at"].isna().all():
        return pd.DataFrame(columns=["week", "graded"])
    t = pd.to_datetime(ws["graded_at"]).dropna()
    weeks = t.dt.to_period("W-SUN").dt.start_time
    return weeks.value_counts().sort_index().rename_axis("week").reset_index(name="graded")


def status_grid(ws: pd.DataFrame) -> pd.DataFrame:
    if ws.empty:
        return pd.DataFrame(columns=["student", "item", "state", "grade"])
    g = ws.copy()
    g["state"] = None
    g.loc[g["missing"], "state"] = "Missing"
    g.loc[g["needs_grading"] & (g["late_days"] > 0), "state"] = "Waiting, late"
    g.loc[g["needs_grading"] & (g["late_days"] == 0), "state"] = "Waiting"
    g.loc[g["graded"] & ~g["needs_grading"], "state"] = "Graded"
    return g.dropna(subset=["state"])[["student", "item", "state", "grade", "late_days"]]


def scores_pct(ws: pd.DataFrame, gb: pd.DataFrame | None, rules: dict) -> pd.DataFrame:
    """One row per student x item with % of the item's max (bonus can push homework above 100)."""
    frames = []
    if gb is not None and not gb.empty:
        g = gb[(gb["item"] != "Course total") & gb["points"].notna()].copy()
        frames.append(g[["student", "email", "item", "module", "points"]])
    if ws is not None and not ws.empty:
        w = ws[ws["graded"]].rename(columns={"grade": "points"})
        w = w.assign(module="Assignment")[["student", "email", "item", "module", "points", "max_grade"]]
        frames.append(w)
    if not frames:
        return pd.DataFrame(columns=["student", "item", "component", "pct"])
    s = pd.concat(frames).drop_duplicates(["email", "item"])
    comps = rules["components"]
    # homework uses Moodle's max (5 = 4 + bonus), so a perfect homework reads as 100%
    fixed = {"quizzes": comps["quizzes"]["points_each"], "midterm": comps["midterm"]["points"]}

    def max_for(row):
        comp = metrics.component_of(row["item"], rules, row.get("module", ""))
        if comp == "project":
            return next((p for k, p in comps["project"]["parts"].items() if k.lower() in str(row["item"]).lower()),
                        row.get("max_grade") or None)
        return fixed.get(comp) or row.get("max_grade") or None

    s["component"] = [metrics.component_of(i, rules, m) for i, m in zip(s["item"], s["module"])]
    s["max"] = s.apply(max_for, axis=1)
    observed = s.groupby("item")["points"].transform("max")
    s["max"] = s["max"].fillna(observed).replace(0, pd.NA)
    s["pct"] = (s["points"] / s["max"] * 100).astype(float).round(1)
    return s.dropna(subset=["pct"])[["student", "item", "component", "points", "pct"]]


def item_trend(pct: pd.DataFrame, rules: dict) -> pd.DataFrame:
    if pct.empty:
        return pd.DataFrame(columns=["item", "component", "avg_pct", "n"])
    pct = pct.assign(component=pct["component"].fillna("other"))
    t = pct.groupby(["item", "component"]).agg(avg_pct=("pct", "mean"), n=("pct", "size")).reset_index()
    t["avg_pct"] = t["avg_pct"].round(1)
    order = item_order(t["item"], rules)
    t["pos"] = t["item"].map({it: i for i, it in enumerate(order)})
    return t.sort_values("pos")


GRADE_COLORS = {"A": "#1E3399", "B": "#2F4AC0", "C": "#5C76D6", "D": "#8EA2E6", "E": "#BFCBF2",
                 "FX": ORANGE, "F": RED}


def grade_counts(dz: pd.DataFrame, rules: dict) -> pd.DataFrame:
    letters = list(metrics.grade_scale(rules).keys())
    if dz.empty or not letters:
        return pd.DataFrame(columns=["grade", "n"])
    c = dz.loc[dz["grade"] != "", "grade"].value_counts().reindex(letters, fill_value=0).reset_index()
    c.columns = ["grade", "n"]
    return c


def status_counts(dz: pd.DataFrame) -> pd.DataFrame:
    if dz.empty:
        return pd.DataFrame(columns=["status", "n"])
    c = dz["status"].value_counts().reindex(STATUSES, fill_value=0).reset_index()
    c.columns = ["status", "n"]
    return c


# ---------- charts ----------

def _legend():
    return alt.Legend(orient="top", title=None, labelFontSize=12, symbolType="square")


def backlog_chart(df: pd.DataFrame, items: list[str]) -> alt.Chart:
    return alt.Chart(df).mark_bar(height={"band": 0.7}).encode(
        y=alt.Y("item:N", sort=items, title=None),
        x=alt.X("n:Q", stack="zero", title="Submissions waiting"),
        color=alt.Color("age:N", scale=alt.Scale(domain=AGE_BUCKETS, range=AGE_COLORS), legend=_legend()),
        order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip("item:N", title="Item"), alt.Tooltip("age:N", title="Waiting"),
                 alt.Tooltip("n:Q", title="Submissions")],
    ).properties(height=max(120, 38 * len(items)))


def progress_chart(df: pd.DataFrame, items: list[str]) -> alt.Chart:
    return alt.Chart(df).mark_bar(height={"band": 0.7}).encode(
        y=alt.Y("item:N", sort=items, title=None),
        x=alt.X("n:Q", stack="zero", title="Students"),
        color=alt.Color("state:N", scale=alt.Scale(domain=["Graded", "To grade", "Missing"],
                                                   range=[BLUE, LIGHT_BLUE, GREY]), legend=_legend()),
        order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip("item:N", title="Item"), alt.Tooltip("state:N", title=""),
                 alt.Tooltip("n:Q", title="Students")],
    ).properties(height=max(120, 38 * len(items)))


def weekly_chart(df: pd.DataFrame) -> alt.Chart:
    return alt.Chart(df).mark_bar(color=BLUE, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X("week:T", title="Week starting", axis=alt.Axis(format="%d %b")),
        y=alt.Y("graded:Q", title="Graded"),
        tooltip=[alt.Tooltip("week:T", title="Week of", format="%d %b"), alt.Tooltip("graded:Q", title="Graded")],
    ).properties(height=220)


def grid_chart(df: pd.DataFrame, items: list[str], students: list[str]) -> alt.Chart:
    return alt.Chart(df).mark_rect(stroke="white", strokeWidth=1.5).encode(
        x=alt.X("item:N", sort=items, title=None, axis=alt.Axis(orient="top", labelAngle=0)),
        y=alt.Y("student:N", sort=students, title=None, axis=alt.Axis(labelLimit=180)),
        color=alt.Color("state:N", scale=alt.Scale(domain=CELL_STATES, range=CELL_COLORS), legend=_legend()),
        tooltip=[alt.Tooltip("student:N", title="Student"), alt.Tooltip("item:N", title="Item"),
                 alt.Tooltip("state:N", title="Status"), alt.Tooltip("grade:Q", title="Grade"),
                 alt.Tooltip("late_days:Q", title="Days late")],
    ).properties(height=max(160, 18 * len(students)))


def histogram_chart(points: pd.Series, max_points: float | None, pass_share: float) -> alt.LayerChart:
    df = pd.DataFrame({"points": points.astype(float)})
    discrete = df["points"].nunique() <= 8
    if discrete:  # e.g. HW graded 0..5: one bar per value
        counts = df["points"].value_counts().sort_index().reset_index()
        counts.columns = ["points", "n"]
        bars = alt.Chart(counts).mark_bar(color=BLUE, size=28).encode(
            x=alt.X("points:Q", title="Points", scale=alt.Scale(domain=[0, max_points or counts["points"].max()]),
                    axis=alt.Axis(tickMinStep=1)),
            y=alt.Y("n:Q", title="Students"),
            tooltip=[alt.Tooltip("points:Q", title="Points"), alt.Tooltip("n:Q", title="Students")])
    else:
        bars = alt.Chart(df).mark_bar(color=BLUE).encode(
            x=alt.X("points:Q", bin=alt.Bin(maxbins=14), title="Points"),
            y=alt.Y("count():Q", title="Students"),
            tooltip=[alt.Tooltip("points:Q", bin=True, title="Points"), alt.Tooltip("count():Q", title="Students")])
    if not max_points:
        return alt.layer(bars).properties(height=240)
    line = alt.Chart(pd.DataFrame({"x": [max_points * pass_share], "label": [f"{int(pass_share * 100)}% of max"]}))
    rule = line.mark_rule(color=RED, strokeDash=[5, 4], strokeWidth=2).encode(x="x:Q")
    text = line.mark_text(color=RED, align="left", dx=4, dy=-6, fontSize=11).encode(
        x="x:Q", y=alt.value(8), text="label:N")
    return alt.layer(bars, rule, text).properties(height=240)


def items_box_chart(pct: pd.DataFrame, items: list[str]) -> alt.Chart:
    return alt.Chart(pct).mark_boxplot(extent="min-max", size=22, color=BLUE,
                                       median={"color": "white"}).encode(
        x=alt.X("item:N", sort=items, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("pct:Q", title="% of max", scale=alt.Scale(domain=[0, 105])),
    ).properties(height=260)


def trend_chart(trend: pd.DataFrame, items: list[str], pass_pct: float) -> alt.LayerChart:
    line = alt.Chart(trend).mark_line(point=alt.OverlayMarkDef(size=60), strokeWidth=2.5).encode(
        x=alt.X("item:N", sort=items, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("avg_pct:Q", title="Class average, % of max", scale=alt.Scale(domain=[0, 110])),
        color=alt.Color("component:N", legend=_legend(),
                        scale=alt.Scale(domain=["homework", "quizzes", "midterm", "project"],
                                        range=[BLUE, ORANGE, "#6B4FBB", "#1F8A70"])),
        tooltip=[alt.Tooltip("item:N", title="Item"), alt.Tooltip("avg_pct:Q", title="Average %"),
                 alt.Tooltip("n:Q", title="Graded")])
    rule = alt.Chart(pd.DataFrame({"y": [pass_pct]})).mark_rule(color=RED, strokeDash=[5, 4]).encode(y="y:Q")
    return alt.layer(line, rule).properties(height=260)


def totals_bins(dz: pd.DataFrame, threshold: float) -> pd.DataFrame:
    p = dz["projected"].dropna().astype(float)
    if p.empty:
        return pd.DataFrame(columns=["start", "end", "n", "below"])
    start = (p.clip(upper=99.99) // 5 * 5).astype(int)
    out = start.value_counts().sort_index().rename_axis("start").reset_index(name="n")
    out["end"] = out["start"] + 5
    out["below"] = out["start"] < threshold
    return out


def totals_chart(bins: pd.DataFrame, threshold: float) -> alt.LayerChart:
    bars = alt.Chart(bins).mark_bar().encode(
        x=alt.X("start:Q", title="Projected course total", scale=alt.Scale(domain=[0, 100])),
        x2="end:Q",
        y=alt.Y("n:Q", title="Students"),
        color=alt.Color("below:N", scale=alt.Scale(domain=[True, False], range=[ORANGE, BLUE]), legend=None),
        tooltip=[alt.Tooltip("start:Q", title="From"), alt.Tooltip("end:Q", title="To"),
                 alt.Tooltip("n:Q", title="Students")])
    rule = alt.Chart(pd.DataFrame({"x": [threshold]})).mark_rule(color=RED, strokeDash=[5, 4], strokeWidth=2) \
        .encode(x="x:Q")
    return alt.layer(bars, rule).properties(height=240)


def status_chart(counts: pd.DataFrame) -> alt.LayerChart:
    base = alt.Chart(counts).encode(
        y=alt.Y("status:N", sort=STATUSES, title=None, axis=alt.Axis(labelLimit=160)),
        x=alt.X("n:Q", title="Students"))
    bars = base.mark_bar(height={"band": 0.7}).encode(
        color=alt.Color("status:N", scale=alt.Scale(domain=STATUSES, range=STATUS_COLORS), legend=None),
        tooltip=[alt.Tooltip("status:N", title="Status"), alt.Tooltip("n:Q", title="Students")])
    labels = base.mark_text(align="left", dx=4, color=INK, fontSize=12).encode(text="n:Q")
    return alt.layer(bars, labels).properties(height=200)


def grade_chart(counts: pd.DataFrame) -> alt.LayerChart:
    letters = list(counts["grade"])
    colors = [GRADE_COLORS.get(g, BLUE) for g in letters]
    base = alt.Chart(counts).encode(
        x=alt.X("grade:N", sort=letters, title="Predicted grade", axis=alt.Axis(labelAngle=0, labelFontSize=13)),
        y=alt.Y("n:Q", title="Students"))
    bars = base.mark_bar(size=34, cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        color=alt.Color("grade:N", scale=alt.Scale(domain=letters, range=colors), legend=None),
        tooltip=[alt.Tooltip("grade:N", title="Grade"), alt.Tooltip("n:Q", title="Students")])
    labels = base.mark_text(dy=-8, color=INK, fontSize=12).encode(text="n:Q")
    return alt.layer(bars, labels).properties(height=240)


def status_style(value: str) -> str:
    colors = dict(zip(STATUSES, ["#FDE7E5", "#FDEBDC", "#FBF1D2", "#E8ECFA", "#F1F1EE"]))
    text = dict(zip(STATUSES, [RED, "#9A3412", "#7A5A00", BLUE, INK]))
    return f"background-color: {colors.get(value, '')}; color: {text.get(value, '')}; font-weight: 600"
