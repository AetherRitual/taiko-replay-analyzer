# Deep analysis: what went wrong, and why

The **Deep** tab of the replay viewer explains a play in words: each mistake, its
likely cause, the evidence for it, and one line on what to practise. Code:
`presses.py` (§2), `hands.py` (§5), `explain.py` (§3, §4, §6). The profile's
**Deep** tab adds it up over all plays (§9).

Written 2026-12-18 from the author's answers (marked **author**) and from their own
replays: 2,414 plays since 2022, 3.2M notes, 47,769 misses.

## §1 Principle

1. **Say what happened first.** What the keys did is a fact. The cause is a reading of it, and the text gives the evidence.
2. **Judged against the player's own normal**, then against other players (as playstyle spec §5.1).
3. **One main cause per moment.** Anything else that fits is added as evidence.
4. **Recommendations are allowed here (author).** Playstyle spec §5.9 and §8.1 don't make any; that still holds for them.

## §2 The press meant for a note

The game gives each press to the earliest note still waiting (playstyle spec §2.1). A skipped note therefore takes the next press, and the presses after it all land one note off. Right presses turn into misses. To see what the player did, presses are lined up with notes as they were meant:

- In order, at the least total cost. Pairing costs |time error| / `TIME_SCALE_MS`, plus 1 for a wrong colour. A note without a press, or a press without a note, costs `UNPAIRED_COST`. Nothing pairs over `REACH_MS`.
- A big note's second key, and presses during drumrolls and dendens, are left out.
- Only parts with a 100 or a miss are lined up again, with `ANCHOR_NOTES` 300s on both sides. Elsewhere the game's pairing is used. On 250 plays this agrees with lining up everything for 99.95% of notes.

Each note gets a `Press` (key, offset, and its result by timing alone: 300, 100, off time, or wrong colour), or none. It is stored on the note record as `press`.

## §3 Mistakes

| Mistake | What the presses show | Share of misses |
|---|---|---|
| wrong colour | a press of the other colour | 17.7% |
| swapped | two neighbours of different colour, both pressed as the other | 15.8% |
| skipped | no press | 13.8% |
| off time | the right colour, but outside the 100 window | 9.5% |
| **knock-on** | the right colour, in time, and still a miss | 43.3% |

A knock-on miss isn't a mistake of its own. It belongs to the latest mistake (or extra press) at most `CHAIN_MS` before it. A mistake that cost no miss isn't shown.

Mistakes whose misses are less than `MOMENT_GAP_MS` apart make one **moment**. `TIMING_100S` or more 100s within `TIMING_SPAN_MS`, away from any such moment, make a timing moment.

## §4 Causes

The first that fits is the main cause.

1. **Misread (author: evidence decides).** Judged within the first `PATTERN_NOTES` notes of the moment, since wrong colours later on may only follow from having lost the pattern. Either of:
   - two or more wrong colours. A swap counts if the hands kept alternating: the hands did their job and the colours were wrong.
   - the same note pressed as the wrong colour on another play of the map. The author repeats a wrong colour on the same note 11× more often than chance.
2. **Stamina (author: hits get late, or one hand gives up).** At least `HEAVY_NPS` notes per second over the last `LOAD_MS`, and over the last `SIGN_MS` at least one sign:
   - hits at least `LATE_BOTH_MS` later than in the rest of the play, or one hand at least `LATE_HAND_MS` later
   - one hand's share of non-300s at least `HAND_GAP` above the other's
3. **Finger too slow (author).** A skipped note is physical. If the presses on both sides of the gap came from the same hand, the other hand is the one that didn't fire.
4. **Hands out of order.** A swap where the hands didn't alternate, or a mistake within two notes after a same-hand pair at `ALWAYS_STREAM_GAP_MS` or faster.
5. **Slip (author).** A lone wrong colour, never made there on another play.
6. **Timing.** Off-time presses and 100 clusters: late, early, or mixed (`ONE_SIDED` of them on one side).

Added as evidence when true: the same spot also went wrong on other plays (the latest `OTHER_PLAYS`), the speed is one the player is clearly worse at (the non-300 rate of its 5 ms bin is `HARD_SPEED` × their stream average), and all of several wrong keys came from one hand, which may mean its fingers rather than the reading.

**What comes out** (1,500 plays of the author, 33,129 misses, judged without other plays or a baseline): 99% of the misses get an explanation. By misses: too slow 29%, misread 21%, stamina 14%, timing 14%, hand order 12%, slip 10%. Stamina moments sit late in the map (median at 72% of it), although the rule doesn't look at the position.

**Evidence for the stamina signs** (a miss within the next 6 notes, by what the last 5 s looked like):

| Under load | Miss rate |
|---|---|
| hits 0–2 ms later than normal | 5.0% |
| 6–8 ms later | 11.0% |
| 12+ ms later | 24.3% |
| hands within 10 points of each other | 5.2% |
| one hand 10–20 points worse | 11.6% |

Speed alone doesn't explain it: at the same note gaps, the non-300 rate after 10 s at 14+ notes/s is 1.26× what the rest of the play predicts, and about 0.9× below 13.

## §5 The two hands

**The author's question: is my other hand really weaker?**

Counted: stream notes at most `ALWAYS_STREAM_GAP_MS` apart, hit by the other hand than the note before. Both hands then do the same work at the same speed. Per hand, under load (§4) and otherwise:
- the share of notes whose meant press wasn't a 300. Knock-on misses don't count against a hand.
- the average timing
- how often it **didn't fire**: no press, with the other hand on both sides of the gap

Shown for this play, for the player's usual (stored with the playstyle profile, per half-year too) and for other players. For one play the gap is only called real when it is at least `HAND_Z` standard errors.

**Confound checked:** the author starts streams on the left, so the left hand usually plays the 1st, 3rd, 5th… note. It is later than the right hand in both roles, so it is the hand, not the position (average timing, gaps under 75 ms):

| Note of the stream | Left | Right |
|---|---|---|
| odd-numbered (1st, 3rd, …) | +2.9 ms | +0.4 ms |
| even-numbered | +3.9 ms | −1.2 ms |

**The answer for the author** (5,090 plays since 2022, 2026-12-18): yes, the left hand.
- 6.0% of its stream notes aren't 300s, against 4.7% (1.28×), it lands 4 ms later, and it stays silent twice as often (3,553 against 1,767).
- Under load the gap grows from 1.21× to 1.32×. It shrinks or stays the same for 9 of the 11 other players.
- All 11 other players have a weaker left hand too, 1.14–1.73×, so the size is ordinary.
- It grew from 1.10× (2022 H1) to 1.48× (2025 H1). Harder maps over the years may be part of that.

## §6 The text

- **Summary:** how many mistakes caused how many misses, how many of those were knock-on, and the causes by misses lost.
- **What to work on:** at most three causes with at least 2 misses, the costliest first. Then recovering, if knock-on misses are at least 3 and 30% of all, and the weaker hand, if the gap in this play is real.
- **Moments:** the costliest first: what happened, why, the evidence, and what to practise.

**How a chain ends** (from the judging rules): after a skipped note the presses stay one note behind until a gap longer than the miss window, or until one extra tap. After an extra press it is the other way round: leaving one note out ends it.

## §7 Thresholds

| Threshold | Value | Notes |
|---|---|---|
| `REACH_MS` | 130 | real ms |
| `TIME_SCALE_MS` | 60 | |
| `UNPAIRED_COST` | 1.3 | above 1, so a wrong colour on time is a wrong colour, not a skip plus an extra press |
| `ANCHOR_NOTES` | 4 | |
| `CHAIN_MS` | 3000 | |
| `MOMENT_GAP_MS` | 1000 | |
| `TIMING_100S` / `TIMING_SPAN_MS` | 4 / 2000 | |
| `PATTERN_NOTES` | 5 | as playstyle spec §8.1 |
| `HEAVY_NPS` / `LOAD_MS` | 13 / 10000 | |
| `SIGN_MS` | 5000 | with at least `SIGN_HITS` = 10 hits per hand |
| `LATE_BOTH_MS` / `LATE_HAND_MS` | 6 / 8 | about 2× the miss rate |
| `HAND_GAP` | 0.10 | |
| `HARD_SPEED` | 1.5 | in bins of at least `HARD_MIN_NOTES` = 1000 notes |
| `ONE_SIDED` | 0.75 | |
| `OTHER_PLAYS` | 10 | |
| `HAND_Z` | 2 | |

## §8 What it doesn't do

- It doesn't know why a misread happened (density, scroll speed, skin).
- Other plays are only those in the player's profile whose replay files still exist.
- It isn't proof. Two causes can look the same in the key presses.

## §9 Over all plays: the profile's Deep tab

The same analysis added up over the player's replays (the ones their playstyle data is built from). Code: `deep_stats.py`, drawn by `profile_deep.py`.

**Per replay** the misses, the knock-on misses, and each moment with its cause are kept in the replay's summary. The viewer judges a wrong colour against the player's other plays of the map (§4.1), so the sum does too: a moment that starts with a wrong colour the player also pressed on that note in another of their latest `OTHER_PLAYS` plays is a misread. A play then has the same causes in both tabs. Moments without a miss aren't counted.

The other players have far fewer plays per map (and misses), so fewer of their misreads show by repetition; their share is a rough guide.

The tab shows:
- **Where your misses come from:** misses by cause, and how many were knock-on.
- **What to work on:** the three costliest causes, with the share of misses they cost, next to the other players' median share (with at least `MIN_CAUSE_PEERS` of them). Then recovering, if knock-on misses are at least 30% of all.
- **Your hands:** §5, for all plays.
- **Over time:** the causes' share of the misses, misses per 1,000 notes, and the weaker hand's ratio, per half-year. Misses per 1,000 notes also depend on how hard the maps were; the shares much less.
- **Places you keep missing:** see below. Clicking one opens the latest play that missed it, at that moment, in the Deep tab, where the practice diff button is.

**A place you keep missing:** in the latest `OTHER_PLAYS` plays of a map, notes missed in at least `REPEAT_PLAYS` of them and in at least `REPEAT_SHARE` of them. Notes less than `MOMENT_GAP_MS` apart are one place. It is left out once the latest `REPEAT_RECENT` plays both got through it. Its cause is the most common one among those plays' moments there. Listed by when the map was last played, newest first, then by misses.

| Threshold | Value |
|---|---|
| `MIN_CAUSE_PEERS` | 3 |
| `KNOCK_ON_SHARE` | 0.3 |
| `REPEAT_PLAYS` | 3 |
| `REPEAT_SHARE` | 0.5 |
| `REPEAT_RECENT` | 2 |
