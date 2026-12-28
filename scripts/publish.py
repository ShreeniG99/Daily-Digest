"""Publish step: turn the ranked store into the static artifacts the web app reads.

    python -m scripts.publish

Pipeline (deterministic, except one optional Gemini call for teaching content):
  1. select top-N current, not-yet-shown items per kind (sources.yaml `digest:`)
  2. attach a deterministic image URL (scripts.images) where one exists
  3. merge today's items into a rolling 7-day archive (web/data/archive.json)
  4. Gemini (one call): a single daily "to-do" + a 1-line "why it matters" per item;
     omitted gracefully if GEMINI_API_KEY is missing or the call fails
  5. write web/items.json (today) and web/week.json (7-day highlights)

The pipeline (ingestion) stays LLM-free; this build-time enrichment is consumption,
baked into the static artifact — consistent with the CLAUDE.md architecture rule.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

from . import store
from .images import image_for
from .run import load_config
from .schema import Item

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA_DIR = WEB / "data"
ITEMS_JSON = WEB / "items.json"
WEEK_JSON = WEB / "week.json"
ARCHIVE_JSON = DATA_DIR / "archive.json"

ARCHIVE_DAYS = 7
WEEK_HIGHLIGHTS = 24
GEMINI_MODEL = "gemini-2.5-flash"
SUMMARY_BATCH = 6  # items per Gemini summarization call (small = reliable, no truncation)

# Fields that are safe to publish (no status/summary/fetched_ts internal state).
PUBLISH_FIELDS = (
    "id", "kind", "source", "title", "url", "author",
    "published_ts", "raw_text", "tags", "domain", "score",
)


def _to_dict(item: Item) -> dict:
    d = {k: getattr(item, k) for k in PUBLISH_FIELDS}
    img = image_for(item)
    if img:
        d["image"] = img
    if item.extra.get("also"):
        d["also"] = item.extra["also"]
    # Opportunities carry an apply link / deadline / company the card surfaces.
    if item.kind == "opportunity" and item.extra:
        extra = {k: item.extra.get(k) for k in ("deadline", "company", "role", "apply_url")
                 if item.extra.get(k)}
        if extra:
            d["extra"] = extra
    return d


def _is_priority(d: dict, dcfg: dict) -> bool:
    """Owned by a configured priority org, or a priority keyword in the text."""
    if (d.get("author") or "").lower() in dcfg.get("priority_orgs", []):
        return True
    blob = f"{d.get('title', '')} {d.get('raw_text', '')}".lower()
    return any(k in blob for k in dcfg.get("priority_keywords", []))


def _is_current(it: Item, max_age_days: float, now: float) -> bool:
    """Recent enough to be news today. Items with a deadline store it as
    published_ts, so for them "current" means it hasn't passed."""
    if it.extra.get("deadline"):
        return it.published_ts >= now - 86400  # midnight UTC; keep the closing day
    return now - max_age_days * 86400 <= it.published_ts <= now + 86400


def select_today(cfg: dict) -> list[dict]:
    """Top-N ranked unread items per kind, image-attached, score desc overall.

    Driven by the `digest:` block of sources.yaml. Only current items qualify, and
    nothing shown on an earlier day of the archive is repeated (a same-day rebuild
    keeps today's items). Pinned orgs' top repo is exempt from both rules. No source
    takes more than max_per_source slots unless the kind would otherwise fall short."""
    dcfg = cfg["digest"]
    now = time.time()
    shown = {d["id"] for d in load_archive() if d.get("shown_on", "") < _today()}
    picked: list[dict] = []
    for kind, n in dcfg["limits"].items():
        ranked = store.get_ranked(kind, limit=100_000, status_filter="new")
        cands = [_to_dict(it) for it in ranked if it.id not in shown
                 and _is_current(it, dcfg["max_age_days"][kind], now)]
        chosen: list[dict] = []

        def take(d: dict) -> None:
            if d not in chosen and len(chosen) < n:
                chosen.append(d)

        # 1. pin the top repo from each explicitly-named org
        if kind == "repo":
            for org in dcfg.get("pin_orgs", []):
                top = next((it for it in ranked if (it.author or "").lower() == org), None)
                if top:
                    take(_to_dict(top))
        # 2. reserved slots for priority items (not already pinned above)
        prio = [c for c in cands if _is_priority(c, dcfg) and c not in chosen]
        for d in prio[:dcfg.get("priority_min", {}).get(kind, 0)]:
            take(d)
        # 3. fill by score, at most `cap` per source...
        cap = dcfg.get("max_per_source", {}).get(kind, n)
        per_source = Counter(d["source"] for d in chosen)
        for d in cands:
            if per_source[d["source"]] < cap and d not in chosen:
                take(d)
                per_source[d["source"]] += 1
        # ...then ignore the cap if there are still empty slots
        for d in cands:
            take(d)
        picked.extend(chosen)
    picked.sort(key=lambda d: d.get("score", 0), reverse=True)
    return picked


# ── rolling 7-day archive ───────────────────────────────────────────────────
def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def load_archive() -> list[dict]:
    if not ARCHIVE_JSON.exists():
        return []
    try:
        return json.loads(ARCHIVE_JSON.read_text(encoding="utf-8")) or []
    except (json.JSONDecodeError, OSError):
        return []


def merge_archive(existing: list[dict], today: list[dict]) -> list[dict]:
    """Add today's items, dedup by id (today wins — fresher score/why), drop
    anything last shown more than ARCHIVE_DAYS ago."""
    floor = time.strftime("%Y-%m-%d", time.gmtime(time.time() - ARCHIVE_DAYS * 86400))
    for d in today:
        d["shown_on"] = _today()
    by_id: dict[str, dict] = {}
    for d in existing + today:
        if d.get("shown_on", "") >= floor:
            by_id[d["id"]] = d
    return sorted(by_id.values(), key=lambda d: d.get("published_ts", 0), reverse=True)


def week_highlights(archive: list[dict]) -> list[dict]:
    return sorted(archive, key=lambda d: d.get("score", 0), reverse=True)[:WEEK_HIGHLIGHTS]


# ── Gemini enrichment (optional, graceful) ──────────────────────────────────
SUMMARY_INSTR = (
    "For each item write a teaching summary for the reader: 90-150 words, plain "
    "English, like a calm study partner explaining it — what it is, why it matters, "
    "and one thing they could try or take away. No hype, sentence case, address them "
    "as 'you'. Also give a one-line 'why' (<=15 words) on why it matters to them. "
    "Return ONLY a JSON object mapping each id to "
    '{"summary": "...", "why": "..."}, with an entry for every id.'
)


def _gemini_json(client, prompt: str):
    """One Gemini call returning parsed JSON, retrying transient 503/429. None on fail."""
    from google.genai import types
    cfg = types.GenerateContentConfig(
        response_mime_type="application/json", temperature=0.4)
    for attempt in range(4):
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL, contents=prompt, config=cfg)
            return json.loads(resp.text)
        except Exception as exc:  # network / quota / parse — never abort the build
            transient = isinstance(exc, json.JSONDecodeError) or any(s in str(exc) for s in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED"))
            if transient and attempt < 3:
                wait = 3 * (attempt + 1)
                print(f"  ~ Gemini transient (attempt {attempt + 1}) — retrying in {wait}s")
                time.sleep(wait)
                continue
            print(f"  ~ Gemini call failed ({exc})")
            return None
    return None


def _summarize(client, today: list[dict], owner: str) -> int:
    """Set a teaching `summary` and one-line `why` on each item via small batched
    calls (small batches avoid giant-JSON truncation). Returns count summarized."""
    got = 0
    for i in range(0, len(today), SUMMARY_BATCH):
        batch = today[i:i + SUMMARY_BATCH]
        payload = [{"id": d["id"], "kind": d["kind"], "title": d["title"],
                    "text": (d.get("raw_text") or "")[:500]} for d in batch]
        prompt = (f"{owner}\n\n{SUMMARY_INSTR}\n\n"
                  f"ITEMS:\n{json.dumps(payload, ensure_ascii=False)}")
        data = _gemini_json(client, prompt) or {}
        for d in batch:
            ent = data.get(d["id"]) or {}
            if ent.get("summary"):
                d["summary"] = ent["summary"].strip()
                got += 1
            if ent.get("why"):
                d["why"] = ent["why"].strip()
    return got


def _daily_todo(client, today: list[dict], owner: str) -> str:
    digest = [{"id": d["id"], "title": d["title"]} for d in today]
    prompt = (f"{owner}\n\nFrom today's digest titles, return ONLY JSON "
              '{ "todo": "<one consolidated, concrete next-action for the reader '
              'today, 1-2 sentences>" }.\n\n'
              f"DIGEST:\n{json.dumps(digest, ensure_ascii=False)}")
    data = _gemini_json(client, prompt) or {}
    return (data.get("todo") or "").strip()


def enrich(today: list[dict], owner: str) -> str:
    """Add a teaching `summary` + one-line `why` to each item (in place) and return a
    single daily to-do. Degrades gracefully if the key is missing or the API fails."""
    import os

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("  ~ GEMINI_API_KEY missing — shipping without summaries/why/to-do.")
        return ""
    try:
        from google import genai
    except ImportError as exc:
        print(f"  ~ google-genai not importable ({exc}) — skipping enrichment.")
        return ""

    client = genai.Client(api_key=key)
    got = _summarize(client, today, owner)
    todo = _daily_todo(client, today, owner)
    print(f"  + enriched: {got}/{len(today)} summaries, to-do {'set' if todo else 'empty'}")
    return todo


# ── write ───────────────────────────────────────────────────────────────────
def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1024} KB)")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")

    store.init_db()
    now = int(time.time())

    cfg = load_config()
    today = select_today(cfg)
    print(f"[publish] selected {len(today)} items "
          f"({sum('image' in d for d in today)} with images)")

    todo = enrich(today, cfg["digest"]["owner"])

    # Neural Indian-voice narration (edge-tts) baked from title + summary. Optional:
    # if edge-tts isn't installed or synthesis fails, ship without audio (the app
    # falls back to the browser voice) rather than aborting the whole build.
    try:
        from .audio import synthesize
        n_audio = synthesize(today, WEB / "audio")
        print(f"  + narrated {n_audio}/{len(today)} items (en-IN neural voice)")
    except ImportError as exc:
        print(f"  ~ edge-tts not installed ({exc}) — shipping without narration.")
    except Exception as exc:  # never let audio break the daily build
        print(f"  ~ narration step failed ({exc}) — shipping without audio.")

    archive = merge_archive(load_archive(), today)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_JSON.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
    print(f"  archive now holds {len(archive)} items (<= {ARCHIVE_DAYS}d)")

    write_json(ITEMS_JSON, {"generated_ts": now, "todo": todo, "items": today})
    write_json(WEEK_JSON, {"generated_ts": now, "items": week_highlights(archive)})
    print("[publish] done.")


if __name__ == "__main__":
    main()
