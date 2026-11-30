"""Weekly email digest.

  py digest.py --dry-run     writes digest.html, sends nothing
  py digest.py               sends to DIGEST_TO via Gmail SMTP

.env needs:  SMTP_USER=you@gmail.com  SMTP_PASSWORD=<Gmail app password>  DIGEST_TO=you@university.edu
"""
from __future__ import annotations

import os
import smtplib
import sys
from email.mime.text import MIMEText
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from jinja2 import Template

import loaders
import metrics
import themes

TEMPLATE = Template("""\
<div style="font-family:Arial,sans-serif;font-size:14px;color:#16181D;max-width:640px">
  <h2 style="margin:0 0 4px">{{ course }}</h2>
  <div style="color:#5C5F66;margin-bottom:16px">Exports updated {{ updated }}{{ " · only your students" if mine else "" }}</div>
  <p style="font-size:16px"><b>{{ s.to_grade }}</b> to grade ({{ s.waiting_over_5_days }} waiting over 5 days) ·
     <b>{{ s.at_risk }}</b> at risk · {{ s.borderline }} borderline</p>
  {% if queue %}<h3 style="margin:18px 0 6px">Oldest submissions</h3>
  <table style="border-collapse:collapse">{% for r in queue %}
    <tr><td style="padding:3px 12px 3px 0">{{ r.student }}</td><td style="padding:3px 12px 3px 0">{{ r.item }}</td>
        <td style="padding:3px 12px 3px 0;color:#5C5F66">{{ r.days_waiting }} days</td>
        <td style="color:#9A3412">{{ r.penalty }}</td></tr>{% endfor %}</table>{% endif %}
  {% if mistakes %}<h3 style="margin:18px 0 6px">Say in the next session</h3><ol style="padding-left:18px">
  {% for m in mistakes %}<li style="margin-bottom:6px"><b>{{ m.theme }}</b> ({{ m.count }} students)<br>
    <span style="color:#5C5F66">“{{ m.example }}”</span></li>{% endfor %}</ol>{% endif %}
  {% if risk %}<h3 style="margin:18px 0 6px">Danger zone</h3>
  <table style="border-collapse:collapse">{% for r in risk %}
    <tr><td style="padding:3px 12px 3px 0">{{ r.student }}</td><td style="padding:3px 12px 3px 0;color:#9A3412">{{ r.status }}</td>
        <td style="padding:3px 12px 3px 0">{{ r.projected }}{{ " (" ~ r.grade ~ ")" if r.grade else "" }}</td>
        <td style="color:#5C5F66">{{ r.flags }}</td></tr>{% endfor %}</table>{% endif %}
</div>""")


def build(exports: Path | None = None) -> tuple[str, str]:
    rules = loaders.load_rules()
    if rules.get("source") == "api" and exports is None:
        import sync_api
        sync_api.sync(rules)  # fresh numbers before every email
    data = loaders.load_data(rules, exports)
    ws, gb = data["worksheets"], data["gradebook"]
    mine = bool(rules.get("my_students"))
    ws, gb = metrics.filter_students(ws, rules), metrics.filter_students(gb, rules)
    now = pd.Timestamp.now()
    s = metrics.summary(ws, gb, rules, now)
    q = metrics.grading_queue(ws, rules, now).head(5)
    dz = metrics.danger_zone(ws, gb, rules)
    risk = dz[dz["status"].isin(["Can't pass", "At risk", "Borderline"])].head(10)
    risk = risk.assign(projected=risk["projected"].map(lambda x: "—" if pd.isna(x) else f"{x:.0f}"))
    latest_item = None
    if not ws.empty and ws["graded_at"].notna().any():
        latest_item = ws.loc[pd.to_datetime(ws["graded_at"]).idxmax(), "item"]
    th = themes.keyword_themes(themes.feedback_table(ws, gb, latest_item), rules)
    html = TEMPLATE.render(
        course=rules["course"], s=s, mine=mine,
        updated=data["updated_at"].strftime("%d %b %H:%M") if data["updated_at"] is not None else "never",
        queue=q.to_dict("records"), mistakes=th["mistakes"][:3], risk=risk.to_dict("records"))
    subject = f"{rules['course']}: {s['to_grade']} to grade, {s['at_risk']} at risk"
    return subject, html


def send(subject: str, html: str) -> None:
    user, pwd, to = os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"], os.environ["DIGEST_TO"]
    msg = MIMEText(html, "html", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(user, pwd)
        server.send_message(msg)


if __name__ == "__main__":
    load_dotenv()
    folder = Path("demo_exports") if os.environ.get("DEMO") == "1" else None
    subject, html = build(folder)
    if "--dry-run" in sys.argv:
        Path("digest.html").write_text(f"<h4>{subject}</h4>" + html, encoding="utf-8")
        print(f"Wrote digest.html  ({subject})")
    else:
        send(subject, html)
        print(f"Sent: {subject}")
