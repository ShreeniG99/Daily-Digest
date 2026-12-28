"""Publish step: turn the ranked store into the static artifacts the web app reads.

    python -m scripts.publish

Pipeline (deterministic, except one optional Gemini call for teaching content):
  1. select top-N current, not-yet-shown items per kind (sources.yaml `digest:`)
  2. attach a deterministic image URL (scripts.images) where one exists
  3. merge today's items into a rolling 7-day archive (web/data/archive.json)
  4. editorial pass (scripts.editor): AI scoring, story merging, structured sections
     and the day's brief; omitted gracefully if GEMINI_API_KEY is missing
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
from .editor import open_editor
from .images import image_for
from .run import load_config
from .schema import Item

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATA_DIR = WEB / "data"
ITEMS_JSON = WEB / "items.json"
WEEK_JSON = WEB / "week.json"
ARCHIVE_JSON = DATA_DIR / "archive.json"
DAYS_DIR = DATA_DIR / "days"          # one permanent file per published day
VOTES_JSON = ROOT / "config" / "votes.json"  # written by api/votes.js

ARCHIVE_DAYS = 7
WEEK_HIGHLIGHTS = 24
POOL = 4  # candidates judged per published slot
TASTE_VOTES = 25  # latest votes in each direction shown to the editor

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
    for key in ("also", "hn_id", "points"):
        if item.extra.get(key):
            d[key] = item.extra[key]
    # published_ts is the deadline for these, or for repos a push date that goes stale,
    # so the app shows when the digest first found them instead.
    if item.kind == "repo" or item.extra.get("deadline"):
        d["found_ts"] = item.fetched_ts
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


def select_today(cfg: dict, editor=None, stats: dict | None = None) -> list[dict]:
    """Top-N ranked unread items per kind, image-attached, score desc overall.

    Driven by the `digest:` block of sources.yaml. Only current items qualify, and
    nothing shown on an earlier day of the archive is repeated (a same-day rebuild
    keeps today's items). Pinned orgs' top repo is exempt from both rules. No source
    takes more than max_per_source slots unless the kind would otherwise fall short.

    With an editor, the keyword ranking only shortlists; the editor's rubric score
    decides, and items under min_ai_score are dropped even if slots stay empty.
    `stats["considered"]` receives the number of current candidates."""
    dcfg = cfg["digest"]
    now = time.time()
    shown = {d["id"] for d in load_archive() if d.get("shown_on", "") < _today()}
    picked: list[dict] = []
    for kind, n in dcfg["limits"].items():
        ranked = store.get_ranked(kind, limit=100_000, status_filter="new")
        cands = [_to_dict(it) for it in ranked if it.id not in shown
                 and _is_current(it, dcfg["max_age_days"][kind], now)]
        if stats is not None:
            stats["considered"] = stats.get("considered", 0) + len(cands)
        if editor:
            prio = [c for c in cands[n * POOL:] if _is_priority(c, dcfg)][:3]
            cands = editor.judge(kind, cands[:n * POOL] + prio)
        chosen: list[dict] = []
        taken: set[str] = set()

        def take(d: dict) -> None:
            if d["id"] not in taken and len(chosen) < n:
                chosen.append(d)
                taken.add(d["id"])

        # 1. pin the top repo from each explicitly-named org
        if kind == "repo":
            for org in dcfg.get("pin_orgs", []):
                top = next((it for it in ranked if (it.author or "").lower() == org), None)
                if top:  # prefer the judged copy when it is also a candidate
                    take(next((c for c in cands if c["id"] == top.id), _to_dict(top)))
        # 2. reserved slots for priority items (not already pinned above)
        prio = [c for c in cands if _is_priority(c, dcfg) and c["id"] not in taken]
        for d in prio[:dcfg.get("priority_min", {}).get(kind, 0)]:
            take(d)
        cands = [c for c in cands if c.get("ai_score", 10) >= dcfg.get("min_ai_score", 0)]
        # 3. fill by score, at most `cap` per source...
        cap = dcfg.get("max_per_source", {}).get(kind, n)
        per_source = Counter(d["source"] for d in chosen)
        for d in cands:
            if per_source[d["source"]] < cap and d["id"] not in taken:
                take(d)
                per_source[d["source"]] += 1
        # ...then ignore the cap if there are still empty slots
        for d in cands:
            take(d)
        picked.extend(chosen)
    picked.sort(key=lambda d: (d.get("ai_score", 0), d.get("score", 0)), reverse=True)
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
    return sorted(archive, key=lambda d: (d.get("ai_score", 0), d.get("score", 0)),
                  reverse=True)[:WEEK_HIGHLIGHTS]


# ── permanent days + taste ──────────────────────────────────────────────────
def save_day(payload: dict) -> list[str]:
    """Keep today's digest forever, without audio (only today's MP3s are deployed) or
    source text that a summary already covers. Returns every kept date, newest first."""
    items = [{k: v for k, v in d.items() if k != "audio"
              and not (k == "raw_text" and d.get("summary"))} for d in payload["items"]]
    write_json(DAYS_DIR / f"{_today()}.json", {**payload, "items": items})
    return sorted((p.stem for p in DAYS_DIR.glob("*.json")), reverse=True)


def load_taste() -> dict:
    """{"liked": [...], "disliked": [...]}: the owner's latest votes, as titles looked
    up in the kept days. Empty when nothing was voted on or the file is unreadable."""
    try:
        votes = json.loads(VOTES_JSON.read_text(encoding="utf-8"))["votes"]
        latest = sorted(votes, key=lambda i: votes[i]["ts"], reverse=True)
        seen = {d["id"]: d for p in sorted(DAYS_DIR.glob("*.json"))
                for d in json.loads(p.read_text(encoding="utf-8"))["items"]}
        titles = lambda v: [f"{seen[i]['title']} ({seen[i]['kind']}, {seen[i]['source']})"
                            for i in latest if votes[i]["v"] == v and i in seen][:TASTE_VOTES]
        return {k: t for k, t in (("liked", titles(1)), ("disliked", titles(-1))) if t}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"  ~ votes not used ({type(exc).__name__}: {exc})")
        return {}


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
    editor = open_editor(cfg["digest"]["owner"])
    if editor:
        editor.taste = load_taste()
        print("  + taste: " + (", ".join(f"{len(v)} {k}" for k, v in editor.taste.items())
                               or "no votes yet"))
    stats: dict = {}
    today = select_today(cfg, editor, stats)
    print(f"[publish] selected {len(today)} items "
          f"({sum('image' in d for d in today)} with images)")

    brief: dict = {}
    if editor:
        earlier = [d for d in load_archive() if d.get("shown_on", "") < _today()]
        try:
            got = editor.write(today, earlier)
            brief = editor.brief(today)
            print(f"  + edited: {got}/{len(today)} written, brief {'set' if brief else 'empty'}")
        except Exception as exc:  # never let the editor break the daily build
            print(f"  ! editor failed ({type(exc).__name__}: {exc}) — shipping what was written.")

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

    payload = {"generated_ts": now, "todo": brief.pop("todo", ""),
               "brief": brief, "stats": stats, "items": today}
    write_json(ITEMS_JSON, {**payload, "days": save_day(payload)})
    write_json(WEEK_JSON, {"generated_ts": now, "items": week_highlights(archive)})
    print("[publish] done.")


if __name__ == "__main__":
    main()
