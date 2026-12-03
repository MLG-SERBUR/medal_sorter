# Clip triage UI

Phone-friendly quick review for Medal clips, TikTok/Reels-style. It reads
`clip_data.sqlite` but never writes to medal-sorter's tables; all triage
state (collections, review marks, and notes) lives in its own `triage_*` tables
in the same database file.

## Run

```powershell
cd E:\GitHub\medal_sorter
uv run triage/triage.py
```

The Medal root defaults to `W:\medal`, matching the `medal-sorter` commands.
Pass `--medal-root <path>` only if your Medal folder is elsewhere.

Then open [http://localhost:8765](http://localhost:8765) on this PC. On your phone,
use the PC's LAN address (same LAN, no auth). Desktop
works too.

## Flow

1. Pick a game, then a friend group (groups narrow to the selected game).
2. Clips play one at a time, chronological, autoplaying with sound on loop
   when the browser permits autoplay with sound. If the browser blocks it,
   start playback with the player controls.
3. Quickly mark a clip Keep, Delete, or Later. These marks are mutually
   exclusive and advance to the next clip. Delete is mark-only; no files are
   moved or deleted. Later is a persistent defer mark, not a deletion.
4. The default-on "Skip marked" checkbox hides Keep, Delete, and Later clips;
   turn it off to revisit or change a mark, then turn it back on to skip them.
   The arrow buttons move through clips without marking them.
5. Use the always-visible "Notes & edit idea" fields to jot down what happened
   and how you might want to edit it. Both fields autosave; neither is required
   to keep, defer, or discard a clip. Notes are plain text so they can be
   reviewed or categorized later.
6. File a clip into any of your own collections (toggle buttons, tap again to
   remove) whenever you want; collections are independent of the review mark
   and optional notes.
7. When a source clip has a linked edit, the edit is shown and the raw source
   is hidden unless you toggle "sources".

Triage marks and notes are stored in the app-owned `triage_*` tables in
`clip_data.sqlite`; the medal-sorter records are not changed. Everything is one
file and stdlib-only, so it runs anywhere Python 3.12+ exists. Landscape mode
switches to a side-by-side layout; the video always fits the screen.

## AI review (Gemini)

A separate runner sends clips to Gemini and stores its verdict in its own
`ai_reviews` table. It never touches your marks, and your marks never change
the AI review. The viewer shows both side by side: the AI verdict
(Keep/Delete/Unsure) with confidence, category, description, explanation,
moment window, and edit idea, plus whether it agrees with your mark.

Setup (one time):

```powershell
# Free key from Google AI Studio, no card: https://aistudio.google.com/app/apikey
$env:GEMINI_API_KEY="..."
uv sync   # installs google-genai
```

Run it on a small batch first:

```powershell
uv run triage/ai_review.py --limit 10
uv run triage/ai_review.py --report
```

The default model is `gemini-3.5-flash-lite` (the bulk pick, roughly 500
free requests/day); `gemini-3.8-flash` is roughly 20/day — pass
`--model gemini-3.8-flash` to use it. `--limit` defaults to 10 so one run
cannot burn the daily quota. Clips already reviewed under the current rules
are skipped; `--force` re-reviews them, and a changed clip (new size or
mtime) is re-reviewed and its old review is shown as outdated in the UI.
`--dry-run` lists the selected clips and prints the prompt without calling
the API. `--game` / `--group` narrow the run. Restart `triage.py` to see new
reviews in the UI.

The rules the model follows live in `triage/ai_rules.md`. Edit that file to
change what it looks for; the rules version is a hash of the file, so an edit
automatically starts a fresh review round and old reviews stay around for
comparison. `--report` prints agree/disagree/pending counts and lists the
disagreements with both explanations — tune the rules against those first.
That comparison, not the raw verdicts, is what improves the rules over time.

Free-tier note: content sent on the free tier may be used by Google to
improve its products. Other providers are a later step; the review table is
provider-agnostic (`provider`/`model` columns), so a new client plugs into
the same storage and UI.
