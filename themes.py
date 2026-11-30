"""Turn grading comments into 'what to say in the next session'.

Default: keyword themes from course_rules.yaml (offline, no data leaves your laptop).
Optional: set ANTHROPIC_API_KEY in .env and run  py themes.py --llm HW1  to let an LLM
group the comments. Names and emails are replaced with IDs before anything is sent.
"""
from __future__ import annotations

import json
import os
import re
import sys

import pandas as pd

PRAISE = re.compile(r"(nice touch|good choice|good work on|great work on|nice extra|well done|good job on)", re.I)


def sentences(text: str) -> list[str]:
    text = re.sub(r"([.!?:])(?=[A-ZА-ЯІЇЄ])", r"\1 ", str(text))  # "job!A few" -> "job! A few"
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) > 3]


def feedback_table(ws: pd.DataFrame, gb: pd.DataFrame | None, item: str | None = None) -> pd.DataFrame:
    frames = []
    if ws is not None and not ws.empty:
        frames.append(ws[["email", "item", "feedback"]])
    if gb is not None and not gb.empty:
        frames.append(gb[["email", "item", "feedback"]])
    if not frames:
        return pd.DataFrame(columns=["email", "item", "feedback"])
    fb = pd.concat(frames).drop_duplicates(["email", "item"])
    fb = fb[fb["feedback"].astype(str).str.len() > 0]
    return fb[fb["item"] == item] if item else fb


def keyword_themes(fb: pd.DataFrame, rules: dict) -> dict:
    total = fb["email"].nunique()
    mistakes = []
    for theme in rules.get("themes", []):
        keys = [k.lower() for k in theme["keywords"]]
        hits, example = set(), ""
        for _, r in fb.iterrows():
            for s in sentences(r["feedback"]):
                if any(k in s.lower() for k in keys):
                    hits.add(r["email"])
                    if not example or len(s) < len(example):
                        example = s
        if hits:
            mistakes.append({"theme": theme["name"], "count": len(hits),
                             "share": round(len(hits) / max(total, 1), 2), "example": example})
    mistakes.sort(key=lambda m: -m["count"])
    praise = {}
    for _, r in fb.iterrows():
        for s in sentences(r["feedback"]):
            if PRAISE.search(s):
                praise.setdefault(s, set()).add(r["email"])
    strengths = [{"theme": s, "count": len(e)} for s, e in sorted(praise.items(), key=lambda kv: -len(kv[1]))][:5]
    return {"students_with_feedback": total, "mistakes": mistakes, "strengths": strengths, "source": "keywords"}


LLM_PROMPT = """You are helping a teaching assistant for an undergraduate Introduction to
Econometrics course (R, OLS, inference, heteroskedasticity, dummies, IV).
Below are grading comments for one assignment, one per line, as "ID: comment".

Group them into recurring themes. Return JSON only:
{"mistakes": [{"theme": str, "count": int, "example": str, "what_to_explain_in_class": str}],
 "strengths": [{"theme": str, "count": int, "example": str}]}
Rules: at most 5 mistakes and 3 strengths, sorted by count. A theme needs at least
2 students. Use the course's terms. "example" is a short quote from one comment, without the ID.

Comments:
"""


def llm_themes(fb: pd.DataFrame, names: list[str]) -> dict:
    import requests  # only needed for this path

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("Set ANTHROPIC_API_KEY in .env to use --llm")
    ids = {e: f"S{i:03d}" for i, e in enumerate(sorted(fb["email"].unique()), 1)}
    lines = []
    for _, r in fb.iterrows():
        text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", r["feedback"])
        for n in sorted(names, key=len, reverse=True):
            if n and len(n) > 2:
                text = re.sub(re.escape(n), "[name]", text, flags=re.I)
        lines.append(f"{ids[r['email']]}: {' '.join(text.split())}")
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": os.environ.get("LLM_MODEL", "claude-sonnet-5-5"), "max_tokens": 2000,
              "messages": [{"role": "user", "content": LLM_PROMPT + "\n".join(lines)}]},
        timeout=180,
    )
    resp.raise_for_status()
    text = "".join(b.get("text", "") for b in resp.json()["content"])
    data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    data["students_with_feedback"] = len(ids)
    data["source"] = "llm"
    return data


if __name__ == "__main__":
    from dotenv import load_dotenv

    import loaders

    load_dotenv()
    exp, rules = loaders.load_exports(), loaders.load_rules()
    item = next((a for a in sys.argv[1:] if not a.startswith("--")), None)
    fb = feedback_table(exp["worksheets"], exp["gradebook"], item)
    if "--llm" in sys.argv:
        names = list(exp["worksheets"].get("student", pd.Series(dtype=str)).dropna().unique())
        out = llm_themes(fb, names)
        with open(f"themes_{item or 'all'}.json", "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    else:
        out = keyword_themes(fb, rules)
    print(json.dumps(out, ensure_ascii=False, indent=2))
