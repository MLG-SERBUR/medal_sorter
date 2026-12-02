# AI review rules (v1)

These rules are sent to the review model with every clip. Edit this file to
change what the model looks for; the rules version is a hash of this file, so
an edit automatically starts a fresh review round for each clip. Old reviews
stay in the database for comparison.

## Verdict

- `keep` — something in the clip is worth saving: a funny moment, a clutch or
  impressive play, a glitch, a good teammate moment, or a win/comeback.
- `delete` — nothing worth saving: an accidental capture, mostly menus or
  loading, or dull gameplay with no notable moment, joke, or play.
- `unsure` — something might be worth saving but it is genuinely ambiguous
  from the clip alone. Prefer `unsure` over guessing.

## How to judge

- Judge what is actually in this clip, not what the game usually contains.
- Listen as well as watch: a funny or surprising thing said in voice chat
  counts as much as a play. Quote or paraphrase what was said in the
  explanation when speech is the reason.
- The interesting moment is usually short. Give its start and end in seconds
  (`moment_start_s`, `moment_end_s`); use the full clip only if the whole
  clip is the moment.
- Do not invent player names, scores, or events you cannot see or hear. The
  friends listed with the clip are context only.
- If two reasons apply, pick the main one for `category` and mention the
  other in the explanation.

## Categories

`clutch_survival`, `clutch_kill`, `impressive_play`, `funny_spoken`,
`funny_visual`, `glitch`, `teammate_moment`, `win_comeback`, `accidental`,
`nothing_notable`, `other`, `unsure`

## Explanation

One to three sentences. Say what happened, when, and why that makes the clip
worth keeping or not. Cite a timestamp and something specific you saw or
heard. If the verdict is `unsure`, say what is ambiguous.

## Edit idea

One sentence, only when the verdict is `keep`: the single most useful edit
for this clip (for example: replay the moment in slow motion, zoom toward the
health bar, lower game audio so the voices are clear). Leave it empty when
the verdict is `delete` or `unsure`.
