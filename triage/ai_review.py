#!/usr/bin/env python3
"""AI review runner for Medal clips — separate from human review.

Sends clips to a video-capable model (Gemini by default, free tier) and
stores one review per clip in its own ai_reviews table in clip_data.sqlite.
Human marks in triage_flags are never touched, and medal-sorter's tables are
never written. The triage UI shows the latest AI review next to your mark,
plus whether the two agree — that agreement record is what later rule tuning
is built from.

    export GEMINI_API_KEY=...   # Google AI Studio key, free tier, no card
    uv run triage/ai_review.py --workspace E:\\GitHub\\medal_sorter --limit 10

Then restart triage.py to see the reviews in the UI. Other providers are a
later step: add a client in CLIENTS and keep the same review table.

Free-tier limits (check AI Studio for your project; they vary): Gemini 3.5
Flash-Lite is the bulk pick at roughly 500 requests/day; 3.8 Flash is roughly
20/day. One clip costs one request, so the default --limit 10 stays cheap.
Free-tier content may be used by Google to improve its products.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # imported as a package (tests, uv run -m): triage.triage
    from triage.triage import AI_REVIEWS_SQL, Triage, utc_now  # noqa: E402
except ImportError:  # run as a script (uv run triage/ai_review.py): triage.py
    from triage import AI_REVIEWS_SQL, Triage, utc_now  # noqa: E402

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_PROVIDER = "gemini"

VERDICTS = ("keep", "delete", "unsure")
CATEGORIES = (
    "clutch_survival",
    "clutch_kill",
    "impressive_play",
    "funny_spoken",
    "funny_visual",
    "glitch",
    "teammate_moment",
    "win_comeback",
    "accidental",
    "nothing_notable",
    "other",
    "unsure",
)

# Structured-output schema sent to the model; keys must match parse_review.
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "confidence": {"type": "number"},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "description": {"type": "string"},
        "explanation": {"type": "string"},
        "moment_start_s": {"type": "number"},
        "moment_end_s": {"type": "number"},
        "edit_idea": {"type": "string"},
    },
    "required": ["verdict", "confidence", "category", "description", "explanation"],
}


def rules_version(rules_text: str) -> str:
    """Hash of the rules file; editing the rules starts a fresh round."""
    return "rules-" + hashlib.sha256(rules_text.encode("utf-8")).hexdigest()[:8]


def build_prompt(rules_text: str, clip: dict) -> str:
    friends = ", ".join(f"{f['name']} ({f['group']})" for f in clip.get("friends", []))
    return (
        f"{rules_text}\n\n"
        f"Clip: {clip.get('path', '')}\n"
        f"Game: {clip.get('game', '')}\n"
        f"Friends in clip: {friends or 'none detected'}\n\n"
        "Review this clip and reply with JSON only, matching the schema: "
        "verdict, confidence (0-1), category, description, explanation, "
        "moment_start_s, moment_end_s, edit_idea."
    )


def parse_review(raw: str | dict) -> dict:
    """Validate one model reply; raise ValueError on anything unusable."""
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("AI review is not a JSON object.")
    verdict = data.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError(f"AI review has bad verdict: {verdict!r}")
    try:
        confidence = float(data.get("confidence", 0.0))
    except (TypeError, ValueError):
        raise ValueError("AI review has bad confidence.") from None
    category = data.get("category") or "unsure"
    if category not in CATEGORIES:
        category = "other"

    def _moment(value) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if number >= 0 else None

    start, end = _moment(data.get("moment_start_s")), _moment(data.get("moment_end_s"))
    if start is not None and end is not None and end < start:
        start, end = end, start
    return {
        "verdict": verdict,
        "confidence": min(1.0, max(0.0, confidence)),
        "category": category,
        "description": str(data.get("description") or "")[:2000],
        "explanation": str(data.get("explanation") or "")[:2000],
        "moment_start_s": start,
        "moment_end_s": end,
        "edit_idea": str(data.get("edit_idea") or "")[:2000],
    }


def human_verdict(clip: dict) -> str | None:
    if clip.get("keep"):
        return "keep"
    if clip.get("discard"):
        return "delete"
    if clip.get("defer"):
        return "defer"
    return None


def agreement(ai_verdict: str, human: str | None) -> str:
    """agree / disagree / pending, from the AI verdict and the human mark."""
    if human in (None, "defer") or ai_verdict == "unsure":
        return "pending"
    return "agree" if ai_verdict == human else "disagree"


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(AI_REVIEWS_SQL)
    conn.commit()


def latest_reviews(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT * FROM ai_reviews WHERE id IN "
        "(SELECT MAX(id) FROM ai_reviews GROUP BY clip_key)"
    ).fetchall()
    out = {}
    for row in rows:
        d = dict(row)
        d["stale"] = False
        out[d["clip_key"]] = d
    return out


def save_review(
    conn: sqlite3.Connection,
    clip: dict,
    review: dict,
    provider: str,
    model: str,
    prompt_version: str,
) -> None:
    conn.execute(
        "INSERT INTO ai_reviews (clip_key, provider, model, prompt_version, "
        "verdict, confidence, category, description, explanation, "
        "moment_start_s, moment_end_s, edit_idea, size_bytes, mtime_ns, "
        "raw_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            clip["key"],
            provider,
            model,
            prompt_version,
            review["verdict"],
            review["confidence"],
            review["category"],
            review["description"],
            review["explanation"],
            review["moment_start_s"],
            review["moment_end_s"],
            review["edit_idea"],
            clip.get("size"),
            clip.get("mtime"),
            json.dumps(review),
            utc_now(),
        ),
    )
    conn.commit()


class GeminiClient:
    """Thin wrapper over the google-genai SDK; imported lazily so tests and
    --report / --dry-run work without the SDK installed."""

    def __init__(self, api_key: str, model: str):
        from google import genai

        self._genai = genai
        self.model = model
        self.client = genai.Client(api_key=api_key)

    def analyze(self, path: Path, prompt: str) -> str:
        uploaded = self.client.files.upload(file=str(path))
        try:
            deadline = time.time() + 180
            while True:
                current = self.client.files.get(name=uploaded.name)
                state = getattr(current.state, "name", str(current.state))
                if state == "ACTIVE":
                    break
                if state == "FAILED" or time.time() > deadline:
                    raise RuntimeError(f"Gemini file processing failed: {state}")
                time.sleep(2)
            from google.genai import types

            response = self.client.models.generate_content(
                model=self.model,
                contents=[prompt, current],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=REVIEW_SCHEMA,
                ),
            )
            return response.text or ""
        finally:
            try:
                self.client.files.delete(name=uploaded.name)
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass


CLIENTS = {"gemini": GeminiClient}


def select_clips(triage: Triage, args, latest: dict, prompt_version: str) -> list[dict]:
    out = []
    for clip in sorted(triage._clips, key=lambda c: c["mtime"]):
        if args.game and clip["game"] != args.game:
            continue
        if args.group and args.group not in clip["groups"]:
            continue
        if clip["key"] not in triage._files:
            continue
        if not args.force:
            prev = latest.get(clip["key"])
            if (
                prev
                and prev["provider"] == args.provider
                and prev["model"] == args.model
                and prev["prompt_version"] == prompt_version
                and prev.get("size_bytes") == clip.get("size")
                and prev.get("mtime_ns") == clip.get("mtime")
            ):
                continue
        out.append(clip)
        if len(out) >= args.limit:
            break
    return out


def run_review(args, rules_text: str, prompt_version: str) -> int:
    db_path = args.workspace / "clip_data.sqlite"
    triage = Triage(db_path, args.medal_root)
    ensure_tables(triage.conn)
    latest = latest_reviews(triage.conn)
    clips = select_clips(triage, args, latest, prompt_version)
    print(f"Selected {len(clips)} clips for AI review ({args.model}).")
    if args.dry_run:
        for clip in clips:
            print(f"  would review: {clip['path']}")
        if clips:
            print("--- prompt for first clip ---")
            print(build_prompt(rules_text, clips[0]))
        return 0
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if args.provider == "gemini" and not api_key:
        print("error: set GEMINI_API_KEY first (Google AI Studio key, free tier).")
        print("Get one at https://aistudio.google.com/app/apikey")
        return 2
    client_cls = CLIENTS.get(args.provider)
    if client_cls is None:
        print(f"error: unknown provider {args.provider!r}; known: {', '.join(CLIENTS)}")
        return 2
    client = client_cls(api_key, args.model)
    done = failed = 0
    for index, clip in enumerate(clips, start=1):
        path = triage._files[clip["key"]]
        print(f"[{index}/{len(clips)}] {clip['path']}")
        try:
            raw = client.analyze(path, build_prompt(rules_text, clip))
            review = parse_review(raw)
        except Exception as error:  # noqa: BLE001 - one bad clip must not stop the run
            text = str(error)
            if "429" in text or "RESOURCE_EXHAUSTED" in text:
                print("  rate limit hit (free tier) — stopping, progress is saved.")
                break
            print(f"  failed: {error}")
            failed += 1
            continue
        save_review(triage.conn, clip, review, args.provider, args.model, prompt_version)
        done += 1
        print(f"  {review['verdict']} ({review['confidence']:.2f}) "
              f"{review['category']}: {review['description']}")
    print(f"Done. Reviewed {done}; failed {failed}.")
    return 1 if failed else 0


def run_report(args) -> int:
    db_path = args.workspace / "clip_data.sqlite"
    if not db_path.exists():
        print(f"error: no {db_path}; run medal-sorter init/usernames first.")
        return 2
    triage = Triage(db_path, args.medal_root)
    ensure_tables(triage.conn)
    latest = latest_reviews(triage.conn)
    counts = {"agree": 0, "disagree": 0, "pending": 0, "unsure": 0}
    disagreements = []
    for clip in sorted(triage._clips, key=lambda c: c["mtime"]):
        review = latest.get(clip["key"])
        if not review:
            continue
        human = human_verdict(clip)
        state = agreement(review["verdict"], human)
        counts[state] += 1
        if review["verdict"] == "unsure":
            counts["unsure"] += 1
        if state == "disagree":
            disagreements.append((clip, review, human))
    print(f"AI-reviewed clips: {len(latest)}")
    print(f"  agree: {counts['agree']}, disagree: {counts['disagree']}, "
          f"pending human review: {counts['pending']}, AI unsure: {counts['unsure']}")
    if disagreements:
        print("\nDisagreements (tune ai_rules.md against these first):")
        for clip, review, human in disagreements:
            print(f"\n- {clip['path']} [{clip['game']}]")
            print(f"  AI: {review['verdict']} ({review['confidence']:.2f}) "
                  f"{review['category']} — {review['explanation']}")
            print(f"  You: {human}; note: {clip.get('note') or '(none)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AI review for Medal clips (Gemini).")
    ap.add_argument("--workspace", type=Path, default=Path.cwd())
    ap.add_argument("--medal-root", type=Path, default=Path(r"W:\medal"))
    ap.add_argument("--provider", default=DEFAULT_PROVIDER)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--game", help="Only review one exact Medal game folder name.")
    ap.add_argument("--group", help="Only review clips in one friend group.")
    ap.add_argument("--limit", type=int, default=10,
                    help="Max clips this run (default 10; free-tier guard).")
    ap.add_argument("--force", action="store_true",
                    help="Re-review clips already reviewed under these rules.")
    ap.add_argument("--dry-run", action="store_true",
                    help="List selected clips and show the prompt; no API calls.")
    ap.add_argument("--report", action="store_true",
                    help="Agreement report (AI vs your marks); no API calls.")
    ap.add_argument("--rules", type=Path, default=None,
                    help="Rules file (default triage/ai_rules.md).")
    args = ap.parse_args(argv)
    if args.limit < 1:
        raise ValueError("--limit must be at least 1.")
    rules_path = args.rules or (Path(__file__).resolve().parent / "ai_rules.md")
    if args.report:
        return run_report(args)
    if not rules_path.exists():
        print(f"error: rules file not found: {rules_path}")
        return 2
    rules_text = rules_path.read_text(encoding="utf-8")
    return run_review(args, rules_text, rules_version(rules_text))


if __name__ == "__main__":
    raise SystemExit(main())
