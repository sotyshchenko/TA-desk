"""Download the Moodle exports automatically, logged in as you, into exports/.

One-time setup:
    py -m pip install playwright
    py -m playwright install chromium

Run:
    py fetch_exports.py            first time: a browser opens, log in to Moodle as usual,
                                   the script continues by itself once you're in
    py fetch_exports.py --headless later runs, no window (your login is remembered)

It downloads:
  - the grading worksheet of every assignment in the course
  - the gradebook export (Excel, with feedback)
Your login is kept in the browser_profile/ folder. Never share that folder.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).parent
EXPORTS = ROOT / "exports"
PROFILE = ROOT / "browser_profile"
DEBUG = ROOT / "debug"


def settings() -> tuple[str, str, int | None]:
    env = dotenv_values(ROOT / ".env")
    rules = yaml.safe_load((ROOT / "course_rules.yaml").read_text(encoding="utf-8"))
    if not env.get("MOODLE_URL"):
        sys.exit("Set MOODLE_URL in .env, e.g. MOODLE_URL=https://moodle.your-university.edu")
    base = env["MOODLE_URL"].rstrip("/")
    return base, str(rules.get("moodle_course") or rules["course"]), rules.get("moodle_course_id")


def snap(page, name: str) -> None:
    DEBUG.mkdir(exist_ok=True)
    page.screenshot(path=str(DEBUG / f"{name}.png"), full_page=True)
    print(f"   screenshot: debug/{name}.png")


def goto(page, url: str) -> None:
    """page.goto that survives Moodle's own redirects ('interrupted by another navigation')."""
    for attempt in range(3):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(1500)  # let Moodle's scripts settle; never wait for "load" (some pages never finish)
            return
        except Exception as e:
            if "interrupted by another navigation" not in str(e) or attempt == 2:
                raise
            page.wait_for_timeout(2000)


def logged_in(page, base: str) -> bool:
    """Moodle marks guest pages with body class 'notloggedin'; logged-in pages have a logout link."""
    if not page.url.startswith(base) or "/login/" in page.url:
        return False
    try:
        if "notloggedin" in (page.locator("body").get_attribute("class") or ""):
            return False
        return page.locator("a[href*='login/logout.php'], #user-menu-toggle, .usermenu").count() > 0 \
            or "loggedin" in (page.locator("body").get_attribute("class") or "")
    except Exception:
        return False


def wait_for_login(page, base: str, headless: bool) -> None:
    goto(page, base + "/my/")
    if logged_in(page, base):
        print("Already logged in.")
        return
    if headless:
        snap(page, "login")
        sys.exit("Not logged in. Run once without --headless and log in in the browser window.")
    input("Log in to Moodle in the browser window. When you see your Moodle dashboard, press Enter here… ")
    goto(page, base + "/my/")
    if not logged_in(page, base):
        snap(page, "login")
        print("I can't confirm the login from the page, continuing anyway.")


def find_course_id(page, base: str, name: str) -> int:
    goto(page, base + "/my/courses.php")
    for a in page.locator("a[href*='/course/view.php?id=']").all():
        text = (a.inner_text() or "") + " " + (a.get_attribute("title") or "")
        if name.lower() in text.lower():
            return int(re.search(r"id=(\d+)", a.get_attribute("href")).group(1))
    snap(page, "courses")
    sys.exit(f"Couldn't find a course named '{name}'. Set moodle_course_id in course_rules.yaml "
             f"(the number after id= in the course page address).")


def assignments(page, base: str, course_id: int) -> list[tuple[int, str]]:
    goto(page, f"{base}/mod/assign/index.php?id={course_id}")  # list of all assignments in the course
    found = {}
    for a in page.locator("a[href*='/mod/assign/view.php?id=']").all():
        cmid = int(re.search(r"id=(\d+)", a.get_attribute("href")).group(1))
        found.setdefault(cmid, a.inner_text().strip())
    return list(found.items())


def download(page, url: str, target_dir: Path) -> Path | None:
    try:
        with page.expect_download(timeout=60_000) as info:
            page.evaluate("u => { window.location.href = u; }", url)
        d = info.value
        path = target_dir / d.suggested_filename
        d.save_as(path)
        return path
    except Exception as e:
        print(f"   failed: {e.__class__.__name__}")
        return None


GROUPS_JS = """
() => {
  const out = [];
  document.querySelectorAll('table tr').forEach(tr => {
    const cells = tr.querySelectorAll('td');
    if (cells.length < 2) return;
    const group = (cells[0].innerText || '').trim().split('\\n')[0].trim();
    tr.querySelectorAll('a[href*="/user/view.php"], a[href*="/user/profile.php"]').forEach(a => {
      const name = (a.innerText || '').trim();
      if (group && name) out.push({group: group, student: name});
    });
  });
  return out;
}
"""


def groups(page, base: str, course_id: int) -> Path | None:
    """Groups overview page -> exports/groups.csv (group, student)."""
    import csv

    goto(page, f"{base}/group/overview.php?id={course_id}")
    rows = page.evaluate(GROUPS_JS)
    if not rows:
        snap(page, "groups")
        return None
    path = EXPORTS / "groups.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["group", "student"])
        w.writeheader()
        w.writerows(rows)
    return path


def gradebook(page, base: str, course_id: int) -> Path | None:
    goto(page, f"{base}/grade/export/xls/index.php?id={course_id}")
    for box in ("#id_export_feedback", "#id_display_real"):  # the visible checkboxes, not hidden twins
        loc = page.locator(box)
        if loc.count() and not loc.first.is_checked():
            loc.first.check()
    try:
        with page.expect_download(timeout=120_000) as info:
            page.locator("#id_submitbutton").click()
        d = info.value
        path = EXPORTS / d.suggested_filename
        d.save_as(path)
        return path
    except Exception as e:
        print(f"   gradebook export failed: {e.__class__.__name__}")
        snap(page, "gradebook_export")
        return None


def main() -> None:
    from playwright.sync_api import sync_playwright

    headless = "--headless" in sys.argv
    base, course_name, course_id = settings()
    EXPORTS.mkdir(exist_ok=True)
    with sync_playwright() as p:
        try:  # your installed Chrome first: Google sign-in is happier with it
            ctx = p.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=headless,
                                                       accept_downloads=True)
        except Exception:
            ctx = p.chromium.launch_persistent_context(str(PROFILE), headless=headless, accept_downloads=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        wait_for_login(page, base, headless)
        course_id = course_id or find_course_id(page, base, course_name)
        print(f"Course id {course_id}")

        items = assignments(page, base, course_id)
        print(f"{len(items)} assignments")
        for cmid, name in items:
            url = (f"{base}/mod/assign/view.php?id={cmid}&plugin=offline&pluginsubtype=assignfeedback"
                   f"&action=viewpluginpage&pluginaction=downloadgrades")
            path = download(page, url, EXPORTS)
            print(f" - {name}: {path.name if path else 'no worksheet (is offline grading worksheet enabled?)'}")
            if not path:
                goto(page, f"{base}/mod/assign/view.php?id={cmid}&action=grading")
                snap(page, f"assign_{cmid}")

        path = groups(page, base, course_id)
        print(f" - groups: {path.name if path else 'none found (see debug/groups.png)'}")
        path = gradebook(page, base, course_id)
        print(f" - gradebook: {path.name if path else 'failed'}")
        ctx.close()
    print("\nDone. Open the dashboard: py -m streamlit run app.py")


if __name__ == "__main__":
    main()
