# TA Desk

**A grading cockpit for university teaching assistants on Moodle.**
It shows what is waiting to be graded and for how long, how each assignment went, which mistakes keep
coming up in your own feedback, and which students are heading below the pass mark, with a predicted
final grade for each.

Built for my TA work on an undergraduate *Introduction to Econometrics* course (about 110 students,
five TAs). Everything runs locally; no student data leaves your laptop.

![Dashboard overview](docs/screenshots/overview.png)

## Why

Moodle answers "what did this student get?" well. It does not answer a TA's weekly questions:

- Which submissions have been waiting longest, and which are late enough to need a penalty?
- Which students missed work and are drifting towards failing, *before* the final grade says so?
- What did half the group get wrong, so I can cover it in Thursday's practice session?

Answering these meant opening dozens of Moodle pages and scrolling the gradebook by hand.

## What it does

| Section | What you see |
| --- | --- |
| **Grading backlog** | Submissions waiting per assignment, split by how long they have waited; the queue oldest-first with the syllabus late penalty (−1 per day, 0 after 4 days) and resubmissions flagged |
| **Assignments** | Graded / to grade / missing per assignment, grades given per week, and a student × assignment grid (graded, waiting, late, missing) |
| **Grades** | Histogram per item with a pass line, all items side by side, class average across the course, distribution of predicted grades |
| **Session notes** | Recurring mistakes and strengths found in your own grading comments, with a real example for each and a checklist for the next session |
| **Danger zone** | Each student's predicted total, letter grade and range, status (can't pass / at risk / borderline / on track) and flags such as missing homework |
| **Weekly email** | The same essentials in an HTML digest, on a schedule |

Filter everything by Moodle group with one click.

![Danger zone](docs/screenshots/danger-zone.png)

## How it works

```
Moodle ──(fetch_exports.py: Playwright, logged in as you)──► exports/*.csv, *.xlsx, groups.csv
                                                                  │
   (or sync_api.py: Moodle web-service API) ──────────────────────┤
                                                                  ▼
                                    loaders.py ─► metrics.py ─► app.py (Streamlit dashboard)
                                     parse         rules,        viz.py (Altair charts)
                                     exports       prediction    digest.py (weekly email)
                                                   themes.py (feedback → recurring mistakes)
```

- **Data in.** Moodle's assignment grading worksheets and the gradebook export. `fetch_exports.py` downloads
  them automatically with a real browser session, because the new Moodle 5.3 REST API has no grade endpoints yet
  and the classic web-service API needs an admin-issued token. Once a token exists, `sync_api.py` fills the same
  tables, and nothing else changes.
- **Course rules as config.** Points, late penalties, best-5-of-8 quizzes, bonus caps, pass mark and grade scale
  live in `course_rules.yaml`, taken from the syllabus. No rule is hard-coded.
- **Prediction.** Each part still to come (homework, quizzes, midterm, project) is predicted at the student's own
  rate for that part so far. The low–high range comes from the spread of their own results. No prediction until a
  student has at least 10 points of graded work.
- **Feedback themes.** Offline keyword themes defined in `course_rules.yaml`, or optionally an LLM
  (`themes.py --llm`) after names and emails are replaced with IDs.

## Quick start (demo data)

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python make_demo.py                       # 40 fake students, 4 homeworks, quizzes, midterm, groups
DEMO=1 streamlit run app.py               # PowerShell: $env:DEMO="1"; streamlit run app.py
```

## Use it with your own Moodle course

1. `cp .env.example .env` and set `MOODLE_URL`.
2. In `course_rules.yaml`, set the course name (or `moodle_course_id`), the pass mark, the grade scale and
   the points from your syllabus.
3. Download the data:
   ```bash
   python -m playwright install chromium
   python fetch_exports.py            # first run: log in in the browser window; your session is reused afterwards
   ```
   Or download the grading worksheets and gradebook export by hand into `exports/`.
4. `streamlit run app.py`. The sidebar's **Download fresh exports** button refreshes the data later.

Weekly email: fill `SMTP_*` in `.env`, test with `python digest.py --dry-run`, then schedule `python digest.py`.

## Privacy

- Runs locally. `exports/`, `cache/`, `browser_profile/` and `.env` are git-ignored.
- `browser_profile/` holds your Moodle session: never share it.
- `anonymize.py` makes shareable copies of exports (names → Student 01, emails → s01@example.com,
  consistent across files).
- The LLM option sends only anonymised feedback text, and only when you run it explicitly.
- All screenshots in this README use generated demo data.

## Project structure

| File | Role |
| --- | --- |
| `fetch_exports.py` | Browser automation that downloads worksheets, gradebook and groups |
| `sync_api.py` | Same data from the Moodle web-service API |
| `loaders.py` | Parses Moodle exports (status text, lateness, dates, feedback) into tidy tables |
| `metrics.py` | Grading queue, progress, totals, prediction, letter grades, danger zone |
| `themes.py` | Recurring mistakes/strengths from feedback (keywords or LLM) |
| `viz.py` | Chart data preparation and Altair charts |
| `app.py` | Streamlit dashboard |
| `digest.py` | HTML email digest |
| `make_demo.py`, `anonymize.py` | Demo data; anonymised copies of real data |
| `tests/` | `pytest` tests for parsing, syllabus rules, prediction and the API mapping |

## How it was built

I built TA Desk over a few evenings with an AI coding assistant (Claude). My part was the product and the
judgment calls; most of the code was generated, then run, checked and corrected against real course data:

- **Problem and scope:** what a TA needs each week, and what to leave out.
- **Data access:** testing the Moodle API options and finding that 5.3 personal access tokens can't reach
  grades, then choosing browser-driven exports plus a ready API path for later.
- **Domain rules:** encoding the syllabus (late penalties, bonus cap, best-of quizzes) and catching where the
  syllabus contradicts itself.
- **Validation:** comparing numbers with Moodle by hand, and fixing what broke on real exports (filename
  variants, resubmissions, Windows setup, login detection).
- **Design:** choosing the views, from a backlog-first layout to group buttons, the student grid and predicted grades.

## Roadmap

- Switch to the API once a web-service token is available
- Reminders to students who haven't submitted (needs messaging permissions)
- Several courses in one view
- Polish viz

## License

MIT
