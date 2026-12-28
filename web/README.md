# Daily Digest — web app

The live reading surface. A static React app (no build step — Babel compiles in the
browser) that reads `items.json` (today's digest + a single to-do) and `week.json`
(weekly highlights), both produced daily by `scripts/publish.py`.

## What it does
- **Daily brief** — the day's main signal in two short paragraphs, linked to the items,
  beside one to-do and how many items were sifted.
- **Ranked list** — every item in one list with its age, site and a 0–10 score given at
  build time against the rubric in `config/editorial/<kind>.md` (edit those to tune taste).
- **Votes** — ▲ more like this, ▼ less like this. Synced to `config/votes.json` through
  `/api/votes`; the next build scores with your latest votes in view. Unsynced votes wait
  on the device.
- **Past days** — every digest is kept in `web/data/days/` and can be paged back to.
- **Failure alerts** — a failed workflow opens a GitHub issue (closed by the next good
  run), and the app says so when its digest is more than 36 hours old.
- **Full-screen reading view** — a teaching summary written from the full article, plus
  background, what commenters are saying and something to try, where there is material.
- **Listen aloud in a warm Indian voice** — narration is pre-baked with edge-tts
  (`en-IN-NeerjaNeural`) and plays as real audio with play/pause/seek; falls back to
  the browser voice if a file is missing.
- **Add YouTube channels in-app** (Spotify-style) — managed via the `/api/channels`
  function; new channels' videos join the next build.
- **Opportunities** (internships / hackathons / good-first-issues) as their own filter.
- **GSoC priority** — INCF & DeepChem repos are pinned daily; GSoC news is boosted.
- **Images** on news/papers/videos/repos where one exists; a missing or failed image
  collapses to a clean **text-only** card (no blank space).
- **Save for 30 days** — saved items are snapshotted to `localStorage` (per device) and
  auto-purged after a month.
- **Share** to WhatsApp (native share sheet on mobile, `wa.me` link elsewhere).
- **Weekly highlights** from a rolling 7-day archive.
- **Installable PWA** with offline reading (network-first service worker — the daily
  refresh always wins when online).

## Run locally
```bash
python -m scripts.run news --since 2      # (and papers / youtube / github) to fetch
python -m scripts.publish                  # writes web/items.json + web/week.json
python -m http.server 8733 --directory web # then open http://127.0.0.1:8733
```

## Deploy on Vercel (one-time setup)
GitHub Actions does the heavy daily build (ingest → Gemini summaries → edge-tts audio)
and deploys the result to Vercel; Vercel also hosts the `/api/channels` function.

1. **Create the Vercel project** — import the repo at vercel.com. Set **Framework
   Preset → "Other"** (the repo also forces this via `vercel.json` `framework: null`, so
   Vercel serves `web/` statically and never tries a Python/FastAPI build). Then get the
   org + project ids:
   ```bash
   npm i -g vercel
   vercel link            # log in + pick the project you just created
   cat .vercel/project.json   # copy "orgId" and "projectId"
   ```
   Vercel's own git auto-deploy is disabled in `vercel.json` (`git.deploymentEnabled`),
   so the GitHub Action is the only deployer — no empty deploys on push.
2. **GitHub → Settings → Secrets and variables → Actions** — add:
   - `GEMINI_API_KEY` — teaching summaries + daily to-do (free tier is plenty).
   - `YOUTUBE_API_KEY` — videos adapter.
   - `VERCEL_TOKEN` — Vercel → Account Settings → Tokens.
   - `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` — from step 1.
   - (`GITHUB_TOKEN` is provided automatically.)
3. **Vercel → Project → Settings → Environment Variables** (for `/api/channels` and
   `/api/votes`):
   - `GH_TOKEN` — a fine-grained PAT with **Contents: read/write** on this repo (lets
     the app commit `config/channels.json` and `config/votes.json`).
   - `GH_REPO` — `ShreeniG99/Daily-Digest`.
   - `GH_BRANCH` — your deploy branch (e.g. `main`).
   - `DD_WRITE_KEY` — any secret string; the app must send this to add/remove channels
     or sync votes.
     Enter the same value once in the app when prompted (stored on your device).
4. Trigger the workflow once (**Actions → Daily Digest → Run workflow**) to verify, then
   it runs every morning — and again whenever you add a channel in the app.

## Notes
- `_ds_bundle.js` is the design-system component library (the demo app it shipped with
  was removed so it doesn't double-mount).
- `web/items.json`, `web/week.json`, and `web/audio/` are build artifacts (gitignored);
  `.vercelignore` re-includes them so they ship in the deploy. The rolling
  `web/data/archive.json` and `web/data/days/` are committed, so they persist across runs.
- Adding a channel writes to `config/channels.json` (kept separate from the commented
  `sources.yaml` so nothing is clobbered); the YouTube adapter merges both.
- Bump the `?v=` query on the asset URLs in `index.html` when you change app code, to
  push fresh code through any intermediate HTTP cache.
