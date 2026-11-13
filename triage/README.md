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
5. Optionally open "Notes & edit idea" to jot down what happened and how you
   might want to edit it. Both fields autosave; neither is required to keep,
   defer, or discard a clip. Notes are plain text so they can be reviewed or
   categorized later.
6. File a clip into any of your own collections (toggle buttons, tap again to
   remove) whenever you want; collections are independent of the review mark
   and optional notes.
7. When a source clip has a linked edit, the edit is shown and the raw source
   is hidden unless you toggle "sources".

Triage marks and notes are stored in the app-owned `triage_*` tables in
`clip_data.sqlite`; the medal-sorter records are not changed. Everything is one
file and stdlib-only, so it runs anywhere Python 3.12+ exists. Landscape mode
switches to a side-by-side layout; the video always fits the screen.
