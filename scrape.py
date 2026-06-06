#!/usr/bin/env python3
"""
Scrape hurling fixtures and write site/fixtures.json.

Design notes
------------
* GitHub Pages can't scrape, so this runs in GitHub Actions on a cron.
* The county fixtures widgets are JavaScript-rendered, so we use Playwright
  (headless Chromium) to let the page hydrate before reading the DOM.
* Resilience: if a run scrapes ZERO fixtures (site down, markup changed),
  we keep the previous fixtures.json rather than blanking the site.

Run locally:
    pip install -r requirements.txt
    python -m playwright install --with-deps chromium
    python scrape.py            # real scrape
    python scrape.py --seed     # just (re)write the bundled sample file
"""

import json
import re
import sys
import hashlib
import datetime as dt
from pathlib import Path

from sources import SOURCES

OUT = Path(__file__).resolve().parent.parent / "site" / "fixtures.json"
REPO_URL = "https://github.com/USERNAME/REPO"  # <-- set to your repo

# ---- counties used to recognise team names in free text -------------------
COUNTIES = {
    "Antrim", "Armagh", "Carlow", "Cavan", "Clare", "Cork", "Derry", "Donegal",
    "Down", "Dublin", "Fermanagh", "Galway", "Kerry", "Kildare", "Kilkenny",
    "Laois", "Leitrim", "Limerick", "London", "Longford", "Louth", "Mayo",
    "Meath", "Monaghan", "Offaly", "Roscommon", "Sligo", "Tipperary", "Tyrone",
    "Waterford", "Westmeath", "Wexford", "Wicklow",
}

TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):[0-5]\d\b")
SCORE_RE = re.compile(r"\b\d+-\d{1,2}\b")  # GAA score format e.g. 1-14


def stable_id(*parts: str) -> str:
    return hashlib.sha1("|".join(p or "" for p in parts).encode()).hexdigest()[:12]


def normalise(fx: dict) -> dict | None:
    """Coerce a raw dict into the site schema; drop if no usable date/teams."""
    home, away = (fx.get("home") or "").strip(), (fx.get("away") or "").strip()
    date = (fx.get("date") or "").strip()
    if not date or not (home or away):
        return None
    out = {
        "id": fx.get("id") or stable_id(date, home, away, fx.get("competition", "")),
        "competition": (fx.get("competition") or "").strip(),
        "round": (fx.get("round") or "").strip(),
        "date": date,                       # ISO YYYY-MM-DD
        "time": (fx.get("time") or "").strip(),
        "home": home,
        "away": away,
        "home_score": fx.get("home_score"),
        "away_score": fx.get("away_score"),
        "venue": (fx.get("venue") or "").strip(),
        "referee": (fx.get("referee") or "").strip(),
        "broadcast": (fx.get("broadcast") or "").strip(),
        "status": fx.get("status") or "scheduled",
    }
    return out


# ---------------------------------------------------------------------------
# Strategy: rendered (headless Chromium)
# ---------------------------------------------------------------------------
def scrape_rendered(src: dict) -> list[dict]:
    from playwright.sync_api import sync_playwright
    from bs4 import BeautifulSoup

    rows_html: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(user_agent="Mozilla/5.0 (compatible; AshWireBot/1.0)")
        page.goto(src["url"], wait_until="networkidle", timeout=45000)
        # give the widget time to inject fixture rows
        page.wait_for_timeout(src.get("wait_ms", 5000))
        # try clicking any "Load more" buttons up to a few times
        for _ in range(6):
            try:
                btn = page.get_by_text(re.compile("load more", re.I)).first
                if btn and btn.is_visible():
                    btn.click()
                    page.wait_for_timeout(1200)
                else:
                    break
            except Exception:
                break
        html = page.content()
        browser.close()

    soup = BeautifulSoup(html, "lxml")
    selectors = [s.strip() for s in src["row_selector"].split(",")]
    nodes = []
    for sel in selectors:
        nodes = soup.select(sel)
        if nodes:
            print(f"   matched {len(nodes)} rows with selector: {sel}")
            break
    if not nodes:
        print("   ⚠ no fixture rows matched — inspect the page DOM and update row_selector")
        return []

    return [r for r in (parse_row_text(n.get_text(" ", strip=True), src["name"]) for n in nodes) if r]


def parse_row_text(text: str, comp_hint: str) -> dict | None:
    """
    Heuristic parser for a fixture row's visible text. The county widgets render
    rows roughly like:
        "<Competition> <Round> <Home> <score> <time> <score> <Away> Venue: X Referee: Y"
    This is intentionally forgiving; refine once you see your widget's exact text.
    """
    if not text or len(text) < 6:
        return None

    venue = ref = broadcast = ""
    m = re.search(r"Venue:\s*([^|]+?)(?:\s+Referee:|\s+Live via:|$)", text)
    if m:
        venue = m.group(1).strip()
    m = re.search(r"Referee:\s*([^|]+?)(?:\s+Live via:|$)", text)
    if m:
        ref = re.sub(r"\(.*?\)", "", m.group(1)).strip()
    m = re.search(r"Live via:\s*([A-Za-z0-9 ]+)", text)
    if m:
        broadcast = m.group(1).strip()

    tm = TIME_RE.search(text)
    time = tm.group(0) if tm else ""

    # Inter-county path: match county names and keep them in text order.
    # (Club fixtures use club names, not counties — for those, read the home/away
    #  out of the widget's DOM elements in scrape_rendered instead of this text.)
    found = [(text.find(c), c) for c in COUNTIES if re.search(rf"\b{re.escape(c)}\b", text)]
    found.sort()
    teams = [c for _, c in found]
    home = teams[0] if teams else ""
    away = teams[1] if len(teams) > 1 else ""

    scores = SCORE_RE.findall(text)
    hs = scores[0] if len(scores) >= 1 and scores[0] != "0-0" else None
    aw = scores[1] if len(scores) >= 2 and scores[1] != "0-0" else None
    status = "result" if (hs or aw) else "scheduled"

    comp = comp_hint
    m = re.search(r"(Allianz.*?League[A-Za-z0-9 ]*?)(?:\s*-?\s*Round|\s{2,}|$)", text)
    if not m:
        m = re.search(r"([A-Z][A-Za-z' ]+?Championship)", text)
    if m:
        comp = re.sub(r"\s*-\s*$", "", m.group(1).strip())[:60]
    rnd = ""
    m = re.search(r"\bRound\s*\d+\b", text)
    if m:
        rnd = m.group(0)

    return {
        "competition": comp, "round": rnd, "date": "", "time": time,
        "home": home, "away": away, "home_score": hs, "away_score": aw,
        "venue": venue, "referee": ref, "broadcast": broadcast, "status": status,
    }
    # NOTE: dates usually come from a row attribute or a date header in these
    # widgets. After inspecting your page, set fx["date"] from that element —
    # rows without a date are dropped by normalise().


# ---------------------------------------------------------------------------
# Strategy: json endpoint
# ---------------------------------------------------------------------------
def scrape_json(src: dict) -> list[dict]:
    import requests
    r = requests.get(src["url"], timeout=30, headers={"User-Agent": "AshWireBot/1.0"})
    r.raise_for_status()
    txt = r.text.strip()
    # strip JSONP wrapper if present:  callback({...});
    m = re.match(r"^[A-Za-z_$][\w$]*\((.*)\);?$", txt, re.S)
    data = json.loads(m.group(1) if m else txt)
    # >>> map the provider's fields to our schema here once you see the shape <<<
    out = []
    for item in (data if isinstance(data, list) else data.get("fixtures", [])):
        out.append({
            "competition": item.get("competition"),
            "round": item.get("round"),
            "date": item.get("date"),
            "time": item.get("time"),
            "home": item.get("home") or item.get("homeTeam"),
            "away": item.get("away") or item.get("awayTeam"),
            "venue": item.get("venue"),
            "referee": item.get("referee"),
            "status": item.get("status", "scheduled"),
        })
    return out


STRATEGIES = {"rendered": scrape_rendered, "json": scrape_json}


def main() -> int:
    if "--seed" in sys.argv:
        write(seed_fixtures(), source="bundled sample data", note=True)
        return 0

    collected: list[dict] = []
    for src in SOURCES:
        if not src.get("enabled", True):
            continue
        print(f"→ {src['name']} ({src['strategy']})")
        try:
            raw = STRATEGIES[src["strategy"]](src)
            good = [n for n in (normalise(x) for x in raw) if n]
            print(f"   kept {len(good)} fixtures")
            collected += good
        except Exception as e:
            print(f"   ✗ {type(e).__name__}: {e}")

    # de-duplicate by id
    dedup = {f["id"]: f for f in collected}
    fixtures = sorted(dedup.values(), key=lambda f: (f["date"], f["time"] or "99:99"))

    if not fixtures:
        print("No fixtures scraped — keeping existing fixtures.json untouched.")
        if not OUT.exists():
            write(seed_fixtures(), source="bundled sample data", note=True)
        return 0

    write(fixtures, source=", ".join(s["name"] for s in SOURCES if s.get("enabled", True)))
    return 0


def write(fixtures: list[dict], source: str, note: bool = False) -> None:
    payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        "repo": REPO_URL,
        "count": len(fixtures),
        "fixtures": fixtures,
    }
    if note:
        payload["note"] = "Sample data — replaced automatically on the first successful scrape."
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"✓ wrote {len(fixtures)} fixtures to {OUT}")


def seed_fixtures() -> list[dict]:
    """Realistic placeholder so the page renders before the first real scrape."""
    base = dt.date.today()
    raw = [
        ("Allianz Hurling League Div 1A", "Round 3", 1, "13:45", "Waterford", "Offaly",
         "Walsh Park, Waterford", "Chris Mooney", "TG4"),
        ("Allianz Hurling League Div 1A", "Round 4", 8, "14:00", "Offaly", "Galway",
         "St Brendan's Park, Birr", "", ""),
        ("Allianz Hurling League Div 1A", "Round 5", 15, "14:00", "Offaly", "Limerick",
         "Glenisk O'Connor Park", "", ""),
        ("Allianz Hurling League Div 1A", "Round 7", 22, "19:00", "Cork", "Offaly",
         "Páirc Uí Chaoimh, Cork", "", "RTÉ"),
    ]
    out = []
    for comp, rnd, offset, time, home, away, venue, ref, tv in raw:
        out.append(normalise({
            "competition": comp, "round": rnd,
            "date": (base + dt.timedelta(days=offset)).isoformat(),
            "time": time, "home": home, "away": away,
            "venue": venue, "referee": ref, "broadcast": tv, "status": "scheduled",
        }))
    return [o for o in out if o]


if __name__ == "__main__":
    raise SystemExit(main())
