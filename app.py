"""TA Desk dashboard.   Run:  streamlit run app.py   (DEMO mode:  set DEMO=1 first)"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

import loaders
import metrics
import themes
import viz

ROOT = Path(__file__).parent
DEMO = os.environ.get("DEMO") == "1"
EXPORTS = ROOT / ("demo_exports" if DEMO else "exports")
NOTES = ROOT / ("demo_notes.json" if DEMO else "session_notes.json")

st.set_page_config(page_title="TA Desk", layout="wide")
rules = loaders.load_rules()


USE_API = rules.get("source") == "api" and not DEMO


@st.cache_data(ttl=300)
def load(folder: str, stamp: float):
    data = loaders.load_data(rules, None if USE_API else Path(folder))
    return data["worksheets"], data["gradebook"], data["files"], data["updated_at"], data.get("groups")


def show(make_chart) -> None:
    """Draw one chart; if it breaks, say so instead of taking the whole page down."""
    try:
        st.altair_chart(make_chart(), use_container_width=True)
    except Exception as e:  # noqa: BLE001
        st.warning(f"This chart couldn't be drawn: {e.__class__.__name__}: {e}")


def folder_stamp(folder: Path) -> float:
    return max((p.stat().st_mtime for p in folder.glob("*")), default=0.0)


# ---------- sidebar ----------
with st.sidebar:
    st.header("Data")
    EXPORTS.mkdir(exist_ok=True)
    if USE_API:
        if st.button("Sync now from Moodle", type="primary"):
            import sync_api
            try:
                with st.spinner("Syncing…"):
                    info = sync_api.sync(rules)
                st.success(f"Synced {info['students']} students, {info['assignments']} assignments")
                st.cache_data.clear()
            except Exception as e:
                st.error(str(e))
    if not USE_API and not DEMO and st.button("Download fresh exports from Moodle", type="primary",
                                              help="Runs fetch_exports.py --headless (log in once with py fetch_exports.py)"):
        import subprocess
        import sys
        with st.spinner("Downloading from Moodle… (about a minute)"):
            run = subprocess.run([sys.executable, str(ROOT / "fetch_exports.py"), "--headless"],
                                 capture_output=True, text=True, cwd=ROOT)
        (st.success if run.returncode == 0 else st.error)(run.stdout[-1500:] or run.stderr[-1500:])
        st.cache_data.clear()
    uploads = None if USE_API else st.file_uploader("Drop new Moodle exports", type=["csv", "xlsx"],
                                                     accept_multiple_files=True)
    for f in uploads or []:
        (EXPORTS / f.name).write_bytes(f.getbuffer())
    if uploads:
        st.success(f"Saved {len(uploads)} file(s)")
    only_mine = st.toggle("Only my students", value=bool(rules.get("my_students")),
                          disabled=not rules.get("my_students"),
                          help="List your students' emails under my_students in course_rules.yaml")
    st.caption("Grading worksheet: Assignment → View all submissions → Download grading worksheet.  \n"
               "Gradebook: Grades → Export → Excel, include feedback.")

stamp_dir = ROOT / "cache" if USE_API else EXPORTS
stamp_dir.mkdir(exist_ok=True)
ws, gb, files, updated, groups = load(str(EXPORTS), folder_stamp(stamp_dir))
if only_mine:
    ws, gb = metrics.filter_students(ws, rules), metrics.filter_students(gb, rules)
group = None
if groups is not None and not groups.empty:
    group_names = sorted(groups["group"].dropna().unique())
    options = ["All groups"] + group_names
    # one button per group (segmented control on newer Streamlit, radio buttons otherwise)
    if hasattr(st, "segmented_control"):
        picked = st.segmented_control("Group", options, default="All groups", label_visibility="collapsed")
    else:
        picked = st.radio("Group", options, horizontal=True, label_visibility="collapsed")
    group = None if picked in (None, "All groups") else picked
else:
    with st.sidebar:
        st.caption("No groups yet: press Download fresh exports, or add exports/groups.csv (columns: group, student).")
if group:
    ws, gb = metrics.filter_group(ws, groups, group), metrics.filter_group(gb, groups, group)

# ---------- header ----------
st.title(rules["course"] + (f" · {group}" if group else ""))
st.caption(("DEMO DATA · " if DEMO else "") + ("Moodle API" if USE_API else f"{len(files)} export file(s)")
           + " · last updated "
           + (updated.strftime("%d %b %H:%M") if updated is not None else "never"))
if ws.empty and (gb is None or gb.empty):
    st.info("No data yet. " + ("Press Sync now in the sidebar." if USE_API else
            "Drop a grading worksheet or the gradebook export in the sidebar."))
    st.stop()

now = pd.Timestamp.now()
s = metrics.summary(ws, gb, rules, now)
q = metrics.grading_queue(ws, rules, now)
dz = metrics.danger_zone(ws, gb, rules)
prog = metrics.assignment_progress(ws)
items_all = set(ws["item"]) if not ws.empty else set()
if gb is not None and not gb.empty:
    items_all |= set(gb["item"]) - {"Course total"}
items = viz.item_order(items_all, rules)
ws_items = viz.item_order(set(ws["item"]), rules) if not ws.empty else []

# ---------- 1. grading backlog ----------
c1, c2, c3, c4 = st.columns(4)
with c1:
    st.metric("To grade", s["to_grade"])
    st.caption(f"across {q['item'].nunique() if not q.empty else 0} assignments")
with c2:
    over7 = int((q["days_waiting"] > 7).sum()) if not q.empty else 0
    st.metric("Waiting over a week", over7)
    st.caption(f"oldest: {int(q['days_waiting'].max())} days" if not q.empty else "nothing waiting")
with c3:
    st.metric("Graded this week", s["graded_this_week"])
    st.caption("by everyone grading this course")
with c4:
    st.metric("At risk", s["at_risk"])
    st.caption(f"{s['borderline']} borderline · see Danger zone")

st.subheader("Grading backlog")
left, right = st.columns([1, 1.25])
with left:
    st.caption("Submissions waiting for a grade, by how long they have waited")
    if q.empty:
        st.success("Nothing waiting.")
    else:
        backlog_items = [i for i in ws_items if i in set(q["item"])]
        show(lambda: viz.backlog_chart(viz.backlog_by_age(q), backlog_items))
with right:
    st.caption("Oldest first · late penalty from the syllabus (−1 per day, 0 after 4 days)")
    if not q.empty:
        st.dataframe(
            q.drop(columns="email"), hide_index=True, use_container_width=True, height=300,
            column_config={
                "student": "Student", "item": "Item",
                "submitted_at": st.column_config.DatetimeColumn("Submitted", format="D MMM, HH:mm"),
                "days_waiting": st.column_config.NumberColumn("Days waiting"),
                "late_days": st.column_config.NumberColumn("Late (days)"),
                "penalty": "Late penalty", "note": "Note",
            })

# ---------- 2. assignments ----------
st.subheader("Assignments")
left, right = st.columns(2)
with left:
    st.caption("Graded, waiting and missing per assignment")
    if not prog.empty:
        show(lambda: viz.progress_chart(viz.progress_long(prog), ws_items))
with right:
    st.caption("Grades given per week")
    weekly = viz.graded_per_week(ws)
    if weekly.empty:
        st.caption("No grades yet.")
    else:
        show(lambda: viz.weekly_chart(weekly))

grid = viz.status_grid(ws)
if not grid.empty:
    rank = {name: i for i, name in enumerate(dz["student"])} if not dz.empty else {}
    students = sorted(grid["student"].unique(), key=lambda n: (rank.get(n, 10_000), str(n)))
    with st.expander(f"Every student × assignment ({len(students)} students, most at risk first)",
                     expanded=len(students) <= 40):
        show(lambda: viz.grid_chart(grid, ws_items, students))

# ---------- 3. grades ----------
st.subheader("Grades")
pct = viz.scores_pct(ws, gb, rules)
pass_share = rules["pass_threshold"] / rules["total_cap"]
t1, t2, t3, t4 = st.tabs(["One item", "All items", "Trend", "Predicted grades"])
with t1:
    pick = st.selectbox("Item", items, index=0) if items else None
    if pick:
        pts = metrics.score_distribution(ws, gb, pick)
        row = pct[pct["item"] == pick]
        max_pts = float((row["points"] / row["pct"] * 100).median()) if not row.empty else None
        if pts.empty:
            st.caption("No grades yet for this item.")
        else:
            show(lambda: viz.histogram_chart(pts, max_pts, pass_share))
            st.caption(f"{len(pts)} graded · mean {pts.mean():.2f} · median {pts.median():.2f}"
                       + (f" of {max_pts:g}" if max_pts else ""))
with t2:
    if pct.empty:
        st.caption("No grades yet.")
    else:
        show(lambda: viz.items_box_chart(pct, viz.item_order(pct["item"], rules)))
        st.caption("Each box: middle half of students, white line = median, whiskers = lowest to highest. "
                   "Homework is out of 5 including the bonus point.")
with t3:
    trend = viz.item_trend(pct, rules)
    if trend.empty:
        st.caption("No grades yet.")
    else:
        show(lambda: viz.trend_chart(trend, list(trend["item"]), pass_share * 100))
        st.caption(f"Class average per item, in course order. Dashed line: {pass_share:.0%}.")
with t4:
    bins = viz.totals_bins(dz, rules["pass_threshold"]) if not dz.empty else pd.DataFrame()
    if bins.empty:
        st.caption(f"Not enough graded work yet (needs {rules.get('min_points_for_projection', 10)} points per student).")
    else:
        a, b = st.columns(2)
        with a:
            show(lambda: viz.grade_chart(viz.grade_counts(dz, rules)))
            st.caption("Predicted final letter grade (scale in course_rules.yaml; check it against your institution's scale).")
        with b:
            show(lambda: viz.totals_chart(bins, rules["pass_threshold"]))
            st.caption(f"Predicted totals out of {rules['total_cap']}; orange = below the pass mark.")
        st.caption("Prediction: each part still to come (homework, quizzes, midterm, project) at the student's own "
                   "rate for that part so far. The range uses the spread of their own results.")

# ---------- 4. session notes ----------
st.subheader("What to say in the next session")
fb_items = ["All items"] + items
latest = None  # default to the item graded most recently
if not ws.empty and ws["graded_at"].notna().any():
    latest = ws.loc[pd.to_datetime(ws["graded_at"]).idxmax(), "item"]
which = st.selectbox("Feedback from", fb_items, index=fb_items.index(latest) if latest in fb_items else 0)
fb = themes.feedback_table(ws, gb, None if which == "All items" else which)
if fb.empty:
    st.caption("No feedback comments yet.")
else:
    llm_file = ROOT / f"themes_{which if which != 'All items' else 'all'}.json"
    th = json.loads(llm_file.read_text(encoding="utf-8")) if llm_file.exists() else themes.keyword_themes(fb, rules)
    st.caption(f"From {th['students_with_feedback']} students' feedback · "
               + ("grouped by LLM" if th["source"] == "llm" else "keyword themes from course_rules.yaml"))
    done = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    a, b = st.columns([1.4, 1])
    with a:
        st.markdown("**Recurring mistakes**")
        for m in th["mistakes"][:6]:
            key = f"{which}:{m['theme']}"
            checked = st.checkbox(f"{m['theme']} — {m['count']} students", value=done.get(key, False), key=key)
            st.caption(f"“{m['example']}”")
            if checked != done.get(key, False):
                done[key] = checked
                NOTES.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    with b:
        st.markdown("**Worth praising**")
        for p in th["strengths"][:5]:
            st.markdown(f"- {p['theme']}")

# ---------- 5. danger zone ----------
st.subheader("Danger zone")
st.caption(f"Predicted total = points earned + each remaining part at the student's own rate for it, capped at "
           f"{rules['total_cap']}. Borderline also covers anyone whose low estimate dips under the pass mark. "
           f"Pass mark {rules['pass_threshold']} (check with the course lead). "
           f"No projection until {rules.get('min_points_for_projection', 10)} points have been graded.")
if dz.empty:
    st.caption("No students yet.")
else:
    left, right = st.columns([1, 2.2])
    with left:
        show(lambda: viz.status_chart(viz.status_counts(dz)))
    with right:
        show_all = st.toggle("Show everyone", value=False)
        view = dz if show_all else dz[dz["status"].isin(["Can't pass", "At risk", "Borderline"]) | (dz["flags"] != "")]
        rng = [f"{lo:.0f}–{hi:.0f}" if pd.notna(lo) else "" for lo, hi in zip(view["predicted_low"], view["predicted_high"])]
        table = view.assign(needed_rate=view["needed_rate"] * 100, range=rng)[
            ["student", "status", "grade", "grade_range", "predicted", "range", "earned", "possible_so_far",
             "needed_rate", "flags"]]
        styler = table.style
        styler = (styler.map if hasattr(styler, "map") else styler.applymap)(viz.status_style, subset=["status"])
        st.dataframe(
            styler, hide_index=True, use_container_width=True, height=360,
            column_config={
                "student": "Student", "status": "Status",
                "grade": st.column_config.TextColumn("Predicted grade", width="small"),
                "grade_range": st.column_config.TextColumn("Could land", help="Letter grade range from the low/high prediction"),
                "range": st.column_config.TextColumn("Points range"),
                "earned": st.column_config.NumberColumn("Earned", format="%.1f"),
                "possible_so_far": st.column_config.NumberColumn("Possible so far", format="%.0f"),
                "predicted": st.column_config.ProgressColumn("Predicted total", min_value=0,
                                                             max_value=rules["total_cap"], format="%.0f"),
                "needed_rate": st.column_config.NumberColumn("Needs of remaining", format="%.0f%%",
                                                             help="Share of the remaining points needed to pass"),
                "flags": "Flags",
            })
