from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from triage.ai_review import (
    agreement,
    build_prompt,
    ensure_tables,
    latest_reviews,
    parse_review,
    rules_version,
    save_review,
    select_clips,
    run_report,
)
from triage.triage import Triage


class FakeClient:
    """Stand-in for GeminiClient: returns a canned review, no network."""

    def __init__(self, review: dict):
        self.review = review
        self.calls: list[Path] = []

    def analyze(self, path: Path, prompt: str) -> str:
        self.calls.append(path)
        return json.dumps(self.review)


def _fake_db(root: Path):
    medal_root = root / "medal"
    clip_dir = medal_root / "Clips" / "Game"
    clip_dir.mkdir(parents=True)
    db_path = root / "clip_data.sqlite"
    records = []
    for name in ("keep.mp4", "delete.mp4"):
        (clip_dir / name).touch()
        data = {
            "path": f"Clips/Game/{name}",
            "kind": "source",
            "analysis": {
                "usernames": {
                    "resolution": {"usernames": [{"name": "Friend", "group": "team"}]}
                }
            },
            "file": {"mtime_ns": len(records) + 1, "size_bytes": 1},
        }
        records.append((f"clips/game/{name}", json.dumps(data)))
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE records (clip_path TEXT, data TEXT)")
        conn.executemany("INSERT INTO records VALUES (?, ?)", records)
        conn.commit()
    finally:
        conn.close()
    return db_path, medal_root


REVIEW = {
    "verdict": "keep",
    "confidence": 0.9,
    "category": "clutch_survival",
    "description": "Health drops low, healing keeps the player alive.",
    "explanation": "At 12s health is nearly empty and the player survives.",
    "moment_start_s": 10.0,
    "moment_end_s": 14.0,
    "edit_idea": "Replay slowly and zoom toward the health bar.",
}


class ParseTests(unittest.TestCase):
    def test_valid_review_passes_through(self) -> None:
        self.assertEqual(parse_review(json.dumps(REVIEW))["verdict"], "keep")

    def test_bad_verdict_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_review(json.dumps({**REVIEW, "verdict": "maybe"}))

    def test_not_json_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_review("not json at all")

    def test_unknown_category_becomes_other(self) -> None:
        self.assertEqual(
            parse_review(json.dumps({**REVIEW, "category": "epic"}))["category"],
            "other",
        )

    def test_confidence_clamped_and_moments_ordered(self) -> None:
        parsed = parse_review(
            json.dumps({**REVIEW, "confidence": 2.5,
                        "moment_start_s": 14.0, "moment_end_s": 10.0})
        )
        self.assertEqual(parsed["confidence"], 1.0)
        self.assertEqual((parsed["moment_start_s"], parsed["moment_end_s"]), (10.0, 14.0))

    def test_rules_version_tracks_edits(self) -> None:
        self.assertEqual(rules_version("a"), rules_version("a"))
        self.assertNotEqual(rules_version("a"), rules_version("b"))

    def test_prompt_carries_game_and_friends(self) -> None:
        clip = {"path": "Clips/Game/keep.mp4", "game": "Game",
                "friends": [{"name": "Friend", "group": "team"}]}
        prompt = build_prompt("RULES", clip)
        self.assertIn("Game", prompt)
        self.assertIn("Friend (team)", prompt)


class AgreementTests(unittest.TestCase):
    def test_matrix(self) -> None:
        self.assertEqual(agreement("keep", "keep"), "agree")
        self.assertEqual(agreement("delete", "delete"), "agree")
        self.assertEqual(agreement("keep", "delete"), "disagree")
        self.assertEqual(agreement("delete", "keep"), "disagree")
        self.assertEqual(agreement("unsure", "keep"), "pending")
        self.assertEqual(agreement("keep", "defer"), "pending")
        self.assertEqual(agreement("keep", None), "pending")


class ReviewFlowTests(unittest.TestCase):
    def test_save_skip_and_ui_attach(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, medal_root = _fake_db(root)
            triage = Triage(db_path, medal_root)
            try:
                ensure_tables(triage.conn)
                triage.set_discard("clips/game/delete.mp4", True)

                class Args:
                    game = None
                    group = None
                    limit = 10
                    force = False
                    provider = "gemini"
                    model = "gemini-3.5-flash-lite"

                latest = latest_reviews(triage.conn)
                selected = select_clips(triage, Args(), latest, "rules-abc")
                self.assertEqual(len(selected), 2)
                fake = FakeClient(REVIEW)
                for clip in selected:
                    save_review(
                        triage.conn, clip, parse_review(fake.analyze(Path("x.mp4"), "")),
                        "gemini", "gemini-3.5-flash-lite", "rules-abc",
                    )
                # Same rules + same files: nothing left to review.
                latest = latest_reviews(triage.conn)
                self.assertEqual(select_clips(triage, Args(), latest, "rules-abc"), [])
                # New rules: both clips are due again.
                self.assertEqual(len(select_clips(triage, Args(), latest, "rules-def")), 2)

                # UI view: AI keep vs human delete shows as a disagreement.
                triage.conn.close()
                triage = Triage(db_path, medal_root)
                clips = triage.clips("Game", "team", show_sources=False, skip_marked=False)
                deleted = next(c for c in clips if c["key"] == "clips/game/delete.mp4")
                self.assertEqual(deleted["ai"]["verdict"], "keep")
                self.assertEqual(deleted["ai_agreement"], "disagree")
            finally:
                triage.conn.close()

    def test_report_counts_disagreement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path, medal_root = _fake_db(root)
            triage = Triage(db_path, medal_root)
            try:
                ensure_tables(triage.conn)
                triage.set_discard("clips/game/delete.mp4", True)
                clip = next(c for c in triage._clips if c["key"] == "clips/game/delete.mp4")
                save_review(triage.conn, clip, parse_review(REVIEW),
                            "gemini", "gemini-3.5-flash-lite", "rules-abc")

                mr = medal_root

                class Args:
                    workspace = root
                    medal_root = mr

                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(run_report(Args()), 0)
                self.assertIn("disagree: 1", out.getvalue())
                self.assertIn("Clips/Game/delete.mp4", out.getvalue())
            finally:
                triage.conn.close()


if __name__ == "__main__":
    unittest.main()
