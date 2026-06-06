# The Ash Wire — live hurling fixtures on GitHub Pages

A static fixtures site that stays fresh **without a server**. A scheduled
GitHub Action scrapes fixtures, writes `site/fixtures.json`, and deploys the
`site/` folder to GitHub Pages. The page just reads that JSON.

```
┌─────────────────┐   cron (hourly)   ┌──────────────────┐   commit + deploy   ┌──────────────┐
│ GitHub Actions  │ ────────────────► │ scraper/scrape.py│ ──────────────────► │ GitHub Pages │
│ (the "server")  │   headless Chrome │  → fixtures.json │   static hosting    │  index.html  │
└─────────────────┘                   └──────────────────┘                     └──────────────┘
```

## Why it's built this way

- **Pages can't scrape.** It only serves static files — no server-side code, and
  the browser can't scrape GAA sites directly (CORS). So the scrape happens in
  **GitHub Actions** on a schedule; "live" means *refreshed on a cron*, not real-time.
- **The official GAA Competitions API needs a whitelisted static IP** — Actions
  runners don't have one and Pages has no server, so that route isn't available
  here. This scrapes the public county fixtures pages instead.
- The county fixtures widgets are **JavaScript-rendered**, so the scraper uses
  headless Chromium (Playwright), not a plain HTTP GET.

## Deploy (5 minutes)

1. **Create a repo** and drop these files in. In `scraper/scrape.py` set
   `REPO_URL` to your repo.
2. **Settings → Pages →** Source: **GitHub Actions**.
3. **Settings → Actions → General → Workflow permissions →** Read and write.
4. Push to `main`. The workflow runs, scrapes, and deploys. Your site:
   `https://<username>.github.io/<repo>/`

Until the first successful scrape, the page shows bundled **sample** fixtures so
it's never blank.

## Point it at your source

Edit `scraper/sources.py`. For your county page (you're in Connacht — likely
`galwaygaa.ie/fixtures`):

1. Open the fixtures page, **DevTools → Elements**, and find the element that
   wraps **one** fixture. Put its class in `row_selector` (comma-separate
   several candidates; the parser tries each).
2. **Best option if you can find it:** DevTools → **Network → Fetch/XHR**,
   reload, and look for the request returning the fixture data as JSON. If you
   find it, switch that source to `"strategy": "json"`, paste the URL, and map
   the fields in `scrape_json()` — far more robust than DOM scraping.

The text parser in `parse_row_text()` handles **inter-county** rows (team names
are counties). For **club** fixtures, read the home/away team names from the
row's child elements in `scrape_rendered()` instead — club names aren't in the
county list.

> Be a good citizen: scrape hourly at most, set a clear User-Agent, and check
> the site's terms. This is for personal/club use, not redistribution.

## Run locally

```bash
cd scraper
pip install -r requirements.txt
python -m playwright install --with-deps chromium
python scrape.py          # real scrape → ../site/fixtures.json
python scrape.py --seed   # rewrite the sample file
cd ../site && python -m http.server 8000   # preview at localhost:8000
```

## Tuning the schedule

`cron: "17 * * * *"` in `.github/workflows/scrape.yml` runs hourly. For match
days you could go to `*/15` (every 15 min). Note GitHub's scheduled Actions can
be delayed under load and are paused after ~60 days of repo inactivity — a
`workflow_dispatch` button is included for manual runs.

## Files

```
.github/workflows/scrape.yml   cron → scrape → commit → deploy
scraper/sources.py             where + how to scrape (edit this)
scraper/scrape.py              scraper + normaliser → fixtures.json
scraper/requirements.txt       playwright, beautifulsoup4, lxml, requests
site/index.html                the page (reads fixtures.json)
site/fixtures.json             generated data (sample until first scrape)
```
