# Recall review on the forgetting curve

kb schedules with FSRS-6, the fitted successor of Ebbinghaus' curve:
recall after t days is `R = (1 + F t / S) ^ -0.1542` with `F` chosen so that
recall is 90% when t equals the stability S. Each review updates S and a
difficulty D; the next review is when R would drop to the desired retention
(0.9 by default).

## What gets reviewed

A concept with `x-kb-learned: YYYY-MM-DD` and a `## Recall` section. The
learned day counts as a first review rated good.

## The daily loop

```bash
$KB review                 # what is due today, most forgotten first, 5 at most
$KB review --write         # add them to today's daily note under ## Review
```

In the daily note, answer each item's recall questions from memory, open the
note to check, then fill the rating:

```markdown
## Review

### [KV cache](../resources/notes/kv-cache.md)

**Rating:** good
```

Ratings: `again` (forgot), `hard`, `good`, `easy`. Older notes with
`**Result:** pass` or `miss` count as good and again.

Nothing else is stored. kb replays every daily note's ratings, so editing a
rating by hand changes the schedule, and the schedule is the same on every
computer. Settings in `kb.json` `review`: `daily_limit`, `desired_retention`,
and `weights` (21 FSRS-6 numbers, for example from an optimiser run
elsewhere).
