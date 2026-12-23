# Playstyle Detection — Specification

> **Status:** v2 — pattern layer, classifier and problem detection implemented.
> Built from a structured conversation between the project author (KDDK player, ~3000h)
> and Claude. Sections marked `[OPEN]` are decisions still pending input.
>
> **Scope:** KDDK only. This is a personal tool for a KDDK player; DDKK, KKDD and other
> layouts are out of scope. See §3.4 for why this matters.

---

## §0 Purpose

This document defines what playstyle detection means for the osu!Taiko replay analyzer, independent of any specific algorithm.

The goal: every line of code in the playstyle pipeline should trace back to a paragraph of this spec. If it doesn't, either the code is wrong or the spec is incomplete.

Two layers, specified separately:

1. **Pattern Layer** (§3) — turns the raw note + hit-event stream into a per-note structured record. No classification.
2. **Classification Layer** (§4) — consumes the pattern layer's output and produces a per-density profile + a best-fit label.

Keeping them separate matters because the pattern layer is reusable (per-BPM stats, weakness detection, pattern frequency all depend on it) while the classifier is a single consumer that may evolve independently.

---

## §1 Glossary

| Term | Definition |
|------|------------|
| **Note** | A scoreable hit object: Don, Kat, big Don, or big Kat. Rolls and spinners are not "notes" for playstyle purposes. |
| **Color** | Don (red) or Kat (blue). |
| **Big note** | A finisher requiring both same-color keys within ~30ms for the bonus. See §1a. |
| **Hand** | Which physical hand pressed a key. M2+M1 = left, K1+K2 = right. |
| **Finger** | A specific key (M2 / M1 / K1 / K2). Distinct from hand. |
| **Layout** | The player's key-to-color mapping. Always KDDK (see Scope). |
| **Snapping** | The rhythmic subdivision the player perceives a note as. For isolated notes this is the beat-phase position relative to the active timing point. When a neighbouring note is close enough to imply a finer subdivision, that finer subdivision applies — a note on the downbeat of a 1/4 stream is perceived as a 1/4 note, not a 1/1 note. |
| **Real gap** | Time between two notes as the player experiences it: chart gap ÷ mod rate (1.5 for DT/NC, 0.75 for HT). |
| **Stream link** | Two consecutive notes played at stream speed. Decided by real gap, with snap as tie-breaker in the transition zone. See §3.2. |
| **Density bucket** | Per-note grouping by real gap to the closest linked neighbour: **fast** (< `FAST_GAP_MS`), **main** (linked), **slow** (no link). See §3.2. |
| **Stream** | A maximal run of notes joined by stream links. Minimum length 3. |
| **Main hand** | The hand a player habitually starts streams with. Full-alt players have none. |
| **Hand-alt rate** | Fraction of consecutive hit note pairs where the hand changes (an `LR` note always counts as a change, §1a). Which pairs count depends on the metric. |
| **Colour-change roll** | Two consecutive in-stream notes of different colour hit with the same hand — in KDDK almost always d→k as K1→K2 or M1→M2. The defining motion of a roll player. |
| **Alt ceiling** | The real gap above which a player stops reliably alternating. |

### §1a Big note treatment (resolved)

A big note hit with both keys (`was_hit_double = true`, `hand = LR`) is a normal hit. Its hit quality, offset and both fingers count as usual (accuracy, UR, finger usage).

In hand-alternation metrics, `LR` counts as **both hands**. A pair is *same-hand* only when both notes are single-hand and on the same side. Any pair involving an `LR` note — including `LR`→`LR` — counts as alternated, and never as a colour-change roll. A stream that starts with an `LR` note has no start hand and is skipped for start-hand stats.

Big notes hit with a single key are ordinary single-hand hits.

### §1b Non-finishers hit double (resolved)

Same as §1a: any note with `hand = LR` is treated as both hands.

---

## §2 Input Data Model

The pattern layer consumes:

- **Note sequence** from `.osu`: ordered `(time_ms, color, is_big)`. Rolls/spinners excluded.
- **Hit events** from `.osr`: ordered `(time_ms, key_bitmask)` representing rising-edge transitions.
- **Timing points** from `.osu`: needed for beat-length / BPM lookup at any time.
- **Mods** from `.osr`: affect hit windows (HR/EZ); do not affect playstyle classification.

### §2.1 Hit-event → note matching

`analyzer.py::_match_hits_to_notes` judges the replay as osu!stable taiko does. The source is the osu! wiki, *osu!taiko judgement system* (https://osu.ppy.sh/wiki/en/Gameplay/Judgement/osu%21taiko), confirmed against the corpus. Key presses are processed in time order:

1. **Notes are judged in order.** A press goes to the earliest note not yet judged. A note that is still waiting when the time passes its late miss window is a miss.
2. **What a press does to that note:**
   - more than the miss window early → nothing; the press is ignored
   - wrong colour → miss
   - strictly inside the 300 window → 300
   - otherwise strictly inside the 100 window → 100
   - otherwise (still inside the miss window, early or late) → miss
3. **Windows**, each side, in song time, rounded down to whole ms. OD is adjusted for HR/EZ. Each is interpolated by OD through its value at OD 0 / 5 / 10:

   | Window | OD 0 | OD 5 | OD 10 |
   |---|---|---|---|
   | 300 | 50 | 35 | 20 |
   | 100 | 120 | 80 | 50 |
   | miss | 135 | 95 | 70 |

   The 300 and 100 windows exclude their edge; the miss window includes it. These are the wiki's formulas: GREAT 50 − 3×OD; OK 120 − 8×OD up to OD 5, then 110 − 6×OD; MISS 135 − 8×OD up to OD 5, then 120 − 5×OD. They match its table for every OD.

   The *osu! Difficulty Value Tables* for osu!taiko (OD in 0.1 steps, every mod combination) agree for all 101 OD rows and 9 mod columns. They list what the client shows:
   - Without DT/HT: the truncated window − 0.5 ms, e.g. ±28.5 at OD 7, because the error is rounded before the strict comparison. That is the same rule as "whole-ms error < truncated window".
   - With DT/HT: the truncated window ÷ rate in real ms, with no half ms.

   On replay data, whole-ms song-time offsets with "< truncated window" is still right for DT/HT: 607 of 619 such replays match the game exactly, against 16 when the edge is included. The viewer's "Hit windows" row shows the client's numbers.
4. **Presses:**
   - Keys pressed in the same frame are one press.
   - Don and kat pressed in the same frame do nothing.
   - Presses during a drumroll or denden (spinner) go to it, not to notes.
5. **Big notes:** one press judges the note. A second press of the same colour less than `BIG_NOTE_WINDOW` (30) ms after it is part of the same note, and doesn't go to the next one.
6. **osu!lazer replays** (replay version ≥ 30000000) are judged with the same rules and windows, except for two:
   - **A note is missed once its late 100 window passes.** A later press doesn't miss it but goes to the next note. Early presses inside the miss window are still misses.
   - **Only the first press in a frame hits a note.** Lazer records each key change as its own frame, so two presses in one frame are two frames with the same time. The note the first press judged takes the others, except a big note's second key, which still counts for the big note.

   Lazer exports of scores set on stable keep their stable version and their stable rules.

   *Evidence (2026-10-21):* the 7 lazer replays available, from client 2026.1005.0. With stable rules, 3 reproduce the game's counts. With these two rules, all 7 do. The late-100 rule alone fixes 2, the same-frame rule alone fixes the other 2. One of them is a tester's report: Sugar Loli [7LOLI], header 4 misses, the viewer showed 3. Kat then don were pressed at 52862 ms; the don was meant for the note at 52867 ms, and lazer missed it. Unrounded windows with `≤` match 0 of the 4 failing replays, so lazer's windows are the truncated stable ones. Ignoring early presses outside the 100 window instead of missing them changes no judgement in these replays, so stable's rule is kept.

Produces a `NoteResult` per note: `(note, result, offset, hit_time, key_used, note_index)`. A miss has no offset, hit time or key, even when a press caused it. **This is the input to the pattern layer.**

**Evidence.** Every replay stores the game's own 300 / 100 / miss counts. On the 988 corpus replays with beatmaps:
- These rules reproduce all three counts exactly for 971 (98.3%).
- The previous matcher reproduced them for 35. It matched each press to the earliest unmatched note of the press's colour within the 100 window. It skipped notes of the other colour, ignored presses that were too early, and used too narrow a 100 window above OD 5. In total it judged about 8,800 of 2.16M notes differently from the game: its miss count was off by 862 against the game's 2,122. The new rules differ on about 30.
- Each rule was chosen against the counts, by agreement with them:
  - a note stays hittable until its late *miss* window passes, not its 100 window: 828 → 934;
  - ignoring don + kat in one frame: 934 → 960;
  - the miss window including its edge: 960 → 971.
- Rejected variants:
  - unrounded windows: 528;
  - same-colour keys in one frame counted as two presses: 912;
  - other big-note windows: 966 at 20ms, 970 at 40ms.
- The remaining 17 replays are each off by 1–5 notes. The wiki gives the reason: the game rounds each hit's live, fractional error, but a replay stores only whole-ms press times, so a hit at a window edge can be judged differently from the replay. Every one of the 17 has more hits within 1ms of a 300/100 edge than notes off. The differing replays have about twice as many edge hits as the matching ones (median 29 vs 15). This can't be fixed from replay data.
- A tester's report found the problem: GamersDecision, POISON (DT), header 3 misses, the viewer showed 2. The new rules give the game's 1288 / 90 / 3, including the double miss at 49.0–49.1s map time.

Evidence elsewhere in this spec measured before 2026-10-19 used the previous matcher. Where it was re-measured, the new numbers replace the old ones.

Produces a `NoteResult` per note: `(note, result, offset, hit_time, key_used, note_index)`. **This is the input to the pattern layer.**

---

## §3 The Pattern Layer

The pattern layer turns `(replay, beatmap)` into a structured per-note record. No classification, no judgement.

### §3.1 The note record

For each scoreable note in the beatmap, produce:

```
NoteRecord {
  time_ms              # absolute time in song
  color                # don | kat
  is_big               # bool, finisher in chart

  snapping             # 1/1 | 1/2 | 1/3 | 1/4 | 1/6 | 1/8 | ...
  gap_snap             # the gap from the previous note as a part of a beat (§3.2); null if it fits none
  density_bucket       # slow | main | fast (derived from stream links per §3.2)

  hit_quality          # 300 | 100 | miss
  offset_ms            # signed; NaN for miss
  was_hit_double       # both same-color keys fired in one frame (regardless of is_big)

  fingers_pressed      # frozenset of Finger — canonical key record
                       #   empty set  → miss
                       #   {M1}       → single normal hit
                       #   {M1, K1}   → double-key Don hit
  finger               # Finger | None — convenience alias
                       #   None on miss; None on double-hit (use fingers_pressed instead)
                       #   set to the single Finger on normal hits
  hand                 # L | R | LR | null
                       #   derived from fingers_pressed per §3.4
                       #   LR when was_hit_double; null on miss

  in_stream            # bool
  stream_id            # int or null
  stream_position      # int, 0-indexed within stream
  is_first_in_stream   # bool
  is_last_in_stream    # bool

  press                # the key press meant for the note, also on a miss; null if there was none
                       #   (docs/deep-analysis.md §2; used only by the deep analysis and the hand counts)
}
```

`finger` is a convenience accessor for the common single-key case. Code that needs to
handle double-hits correctly must use `fingers_pressed`. Downstream metric code
(finger_usage in §4.2) should iterate `fingers_pressed`, not read `finger`.

The note record is the atomic unit. Everything downstream operates on the note record stream.

### §3.2 Snapping and density buckets

**Snapping** is the rhythmic subdivision the player *perceives* each note as. It is the finest subdivision implied by either (a) the note's phase relative to the active timing point, or (b) the chart gap to an adjacent note. A note on the downbeat of a 1/4 stream is a 1/4 note, not a 1/1 note. Snapping is informational — it serves pattern consumers (§8) — and does **not** drive density or streams.

**Gap snapping** (`gap_snap`) is the rhythm of one gap: the chart gap from the previous note as 1/1, 1/2, 1/3, 1/4, 1/6, 1/8, 1/12 or 1/16 of the beat active at the previous note, within `GAP_SNAP_TOLERANCE` (6%). A gap longer than a beat, or one that fits none of them, has none. The note's own snapping can't be used for rhythm: a 1/4 note after a 1/2 gap is a 1/4 note.

**Density bucket** is determined mainly by physical speed, not notation. Hand behaviour depends on how many milliseconds the player has between notes: a 1/8 on a half-BPM-mapped chart is a normal stream, and 1/4 at 250 BPM is alternated exactly like 1/4 at 180 BPM. Only in a narrow transition zone does the perceived rhythm also matter.

**Stream link.** Two consecutive notes are *linked* (played at stream speed) when:

| Real gap | Linked? |
|----------|---------|
| ≤ `ALWAYS_STREAM_GAP_MS` | yes |
| > `NEVER_STREAM_GAP_MS` | no |
| in between (transition zone) | yes if the chart gap snaps to 1/3 or finer relative to the active beat length; no if 1/2 or coarser |

The snap in the transition zone uses chart time and the active timing point's beat length (rate-independent, like snapping).

**Density bucket** of a note comes from its links to the previous and next note:

| Bucket | Rule |
|--------|------|
| **fast** | linked to a neighbour with real gap < `FAST_GAP_MS` |
| **main** | linked to at least one neighbour, none faster than `FAST_GAP_MS` |
| **slow** | not linked to either neighbour (isolated notes, slow patterns) |

Density is **per-note**, not per-stream. No smoothing, no per-stream majority vote.

Rationale (28 replays of the author, ~39k note pairs, real gaps):
- Under ~86ms: hand-alt rate is 99–100% on every map, at every BPM.
- 86–110ms: mixed and map-dependent (30–81%). Within this zone, 1/4-snapped pairs alternate 76% and 1/3 98%, but 1/2-snapped pairs only 48% — the perceived rhythm decides.
- Above ~110ms: ~50% and below, falling with gap.

`ALWAYS_STREAM_GAP_MS` and `NEVER_STREAM_GAP_MS` bracket that zone. The data shows no behavioural change inside the sub-80ms range, so `FAST_GAP_MS` is a placeholder (§4.6).

### §3.3 Streams

A stream is a maximal run of notes where every consecutive pair is a stream link (§3.2).

**Minimum stream length: 3 notes.** Two adjacent notes is a pair, not a stream.

Notes outside any stream still appear in the note record list with `in_stream = false`. They contribute to slow-density analysis but not to alt-rate calculations.

### §3.4 Hand and finger resolution

The `.osr` key bitmask records **game actions**, not physical keys: M1 and K1 are the two Don actions, M2 and K2 the two Kat actions. Which physical key fires each action depends on the player's keybindings, which the replay does not store.

Under KDDK, actions and physical positions coincide, which is why this tool is KDDK-only:

| Key bit | Action | Physical position | Hand |
|---------|--------|-------------------|------|
| M2 | Kat | outer-left | L |
| M1 | Don | inner-left | L |
| K1 | Don | inner-right | R |
| K2 | Kat | outer-right | R |

- **Finger** is read directly from the bitmask. For double-hits, `fingers_pressed` is the frozenset of keys pressed in the same event.
- **Hand** is derived from finger: M2, M1 → L; K1, K2 → R.
- **Color** comes from the beatmap, not the replay.

When `was_hit_double = true`, `hand = LR`.

### §3.6 What the pattern layer does NOT do

- Does not classify playstyle
- Does not compute aggregate metrics (alt rate, etc.)
- Does not detect "rolls" or "alt breaks"
- Does not judge whether a note was played well

All downstream concerns. The pattern layer produces a faithful per-note record, period.

---

## §4 The Classification Layer (v2)

> v2 rewritten from a labelled corpus: 11 KDDK players, ~1015 replays, folder labels
> full-alt / semi-alt / singletap / roll (`player profile replays/`; the plain `kddk` folders are semi-alt). v1 rules
> (key-count singletap, alt-rate roll, same-hand runs, cross-stream continuity) were tested
> against it and failed — see §4.7.

### §4.1 Core principle

Playstyle is not a category. It's a behavioural profile. Labels ("Semi-alt", "Roll", …) are shorthand for *where in a multidimensional space* the player sits — not discrete buckets.

The classifier produces:

1. **A profile** — measurements describing what the player did.
2. **A label** — derived summary string for badges and quick reference.

The profile is the truth; the label is convenience.

**Unit of classification: the player, not the replay.** Aggregating a player's replays into one profile is part of the classifier. A profile can be computed over any set of replays (one replay, or all of a player's replays), but labels are only reliable over many replays. Per-replay labels on the corpus agree with the player's label 50–95% of the time depending on the player (§4.7). A single-replay label is reported as indicative.

### §4.2 The profile

All pair-based metrics use consecutive notes that were both hit (`hand` not null). A miss breaks the pair. An `LR` note counts as both hands (§1a), so any pair involving one counts as alternated. Gaps are real gaps (§1).

```
PlaystyleProfile {
  # Core — these drive the label (§4.3)
  colour_change_roll_rate   # same-hand fraction of in-stream colour-change pairs
                            #   with real gap < ROLL_MAX_GAP_MS (see below)
  gap_alt_rate              # hand-alt rate over pairs with real gap > NEVER_STREAM_GAP_MS
                            #   (§3.2): slow notes and the steps into and out of streams
  slow_alt_rate             # hand-alt rate over pairs where both notes are slow
  transition_band_alt_rate  # hand-alt rate over pairs with real gap in
                            #   [BAND_LOW_MS, BAND_HIGH_MS]
  start_hand                # L | R — hand that starts the most streams
  start_hand_bias           # fraction of streams starting on start_hand
  slow_right_hand_share     # fraction of single-hand slow notes hit with R

  # Descriptive — reported, not used for the main label
  alt_curve                 # hand-alt rate per 5ms real-gap bin (all pairs)
  roll_curve                # per 5ms real-gap bin: (in-stream colour-change pairs, same-hand)
                            #   for gaps < ROLL_MAX_GAP_MS; used by §5.5
  non300_curve              # per 5ms real-gap bin (gap to the previous note):
                            #   (notes, non-300s) — all notes, misses included; used by §5.6
  alt_ceiling_ms            # lower edge of the first bin >= 40ms with
                            #   >= CEILING_MIN_PAIRS pairs and alt rate < CEILING_ALT_RATE;
                            #   null if none
  by_density: {slow, main, fast} → { note_count, hand_alt_rate, finger_usage }
                            # main/fast alt: in-stream pairs whose later note is in the bucket
                            # finger_usage iterates fingers_pressed (§3.1)
}
```

Each core metric has a minimum sample (`MIN_PAIRS`). If it is below that, the metric is null and any rule that needs it is skipped.

**Why the roll rate has a speed limit.** At and above their alternation ceiling, semi-alt and singletap players hit colour changes with the same hand as part of their style, not as rolling. Without a limit, a map whose streams sit at that speed reads as Roll. Example: the author's Ren'ai Heiki! Lethal Weapon-chan, 175 BPM 1/4 at 85–86ms, roll rate 14% → `Roll`; Antti's play of the same map → `Roll` too. Same-hand rate on in-stream colour changes, by real gap:

| Player | < 60ms | 60–75 | 75–84 | 84–88 | 88–110 |
|---|---|---|---|---|---|
| author (semi-alt, ceiling ~85ms) | 0.7% | 1.5% | 5.8% | 20.6% | 56% |
| 351 (singletap, ceiling ~75ms) | 0.5% | 1.0% | 76% | 60% | 85% |
| GamersDecision (roll) | 16.8% | 2.2% | 1.5% | 17.1% | 20% |
| mikku1 (roll) | 18.8% | 16.6% | 22.5% | 25.7% | 29% |
| Pied wagtail (roll) | 64% | 61% | 60% | 51% | 30% |

Rollers roll at the fastest speeds too; the others don't. Counting only colour changes faster than `ROLL_MAX_GAP_MS` keeps every player's label and removes false Roll replays (§4.7). It also keeps the 85–110ms transition zone out of the metric. There, whether notes form a stream depends on the map's snapping (§3.2), so a map timed at double BPM could otherwise turn 1/2-feel notes into stream colour changes.

**Why Full-alt uses every gap over 110ms, not only slow notes.** A full-alt player keeps alternating across every gap: between slow notes, and from the end of one stream to the start of the next. A semi-alt player alternates inside streams but starts each stream with their main hand, whatever hand ended the last one. `slow_alt_rate` only sees slow→slow pairs, so it misses that reset. It also can't tell the speeds apart: 1/2 notes on a DT map are 110–150ms apart, a speed many semi-alt players alternate. Example: ekumea's POISON (DT, 1/2 notes at 133ms) alternated 117 of 122 slow pairs → `Full-alt`. The same replay started 64 streams on the hand that ended the note before, nearly all on the right hand, so it alternated only 78% of all pairs over 110ms → `Semi-alt`. Dense DT maps have few slow notes, but plenty of stream starts, which keeps Raiden's DT replays judgeable.

Per-replay `Full-alt` labels over the corpus, at `FULL_ALT_GAP_ALT` = 0.85 (§4.7):

| Full-alt metric | Raiden (full-alt) | Other players' replays labelled Full-alt |
|---|---|---|
| `slow_alt_rate` (until 2026-10-20) | 72/85 | 37 |
| slow pairs only, slow = gap ≥ 150ms | 58/85 | 2 |
| `gap_alt_rate` | 82/85 | 9 |

A gap threshold of 120ms instead of 110ms gives 75/85 and 3; 100ms gives 83/85 and 12. 110ms is `NEVER_STREAM_GAP_MS`, the point above which notes are never a stream (§3.2).

### §4.3 Labels

Format: `"{main_style}, {modifiers}"`.

**Main style.** Rules are checked in order and the first match wins:

| # | Condition | Main style | Corpus evidence |
|---|-----------|------------|-----------------|
| 1 | `colour_change_roll_rate ≥ ROLL_RATE` | **Roll** | rollers 6.6–64%; everyone else ≤ 3.0% |
| 2 | `gap_alt_rate ≥ FULL_ALT_GAP_ALT` | **Full-alt** | full-alt 94%; next highest 65% |
| 3 | `transition_band_alt_rate < SINGLETAP_BAND_ALT` | **Singletap** | singletap 10%; next lowest 53% |
| 4 | otherwise | **Semi-alt** | alternates streams, resets to a main hand |

Roll comes first because a roller can otherwise look like any of the others. Full-alt comes before Singletap because a player who alternates across gaps can't be a singletapper.

**Modifiers.** All that apply, in this order:

| Modifier | Condition |
|----------|-----------|
| `left-hand start` / `right-hand start` | `start_hand_bias ≥ MAIN_HAND_BIAS`, and main style ≠ Full-alt |
| `right-hand singletap on slow` / `left-…` | main style is Semi-alt or Roll, `slow_alt_rate < SLOW_SINGLETAP_ALT`, and `slow_right_hand_share` (or its complement) ≥ `SLOW_HAND_SHARE` |
| `light roll` | main style ≠ Roll and `colour_change_roll_rate ≥ LIGHT_ROLL_RATE` |
| `rolls fast bursts` | (main alt − fast alt) > `BURST_DEGRADATION` |

The corpus players in the plain `kddk` folders (Antti, Eriha, ekumea) are semi-alt, confirmed by the author. All three reset each stream to a main hand (83–98% start bias), which is the semi-alt pattern.

### §4.4 Worked examples (from the corpus, player-level)

| Player (folder label) | Key metrics | Label |
|---|---|---|
| Raiden (full-alt) | gap alt 94%, start bias 50% | `Full-alt` |
| Project author (semi-alt) | slow alt 11%, start L 99%, slow R 93%, roll 0.8% | `Semi-alt, left-hand start, right-hand singletap on slow` |
| BCM (semi-alt) | start L 100%, slow alt 51% | `Semi-alt, left-hand start` |
| mangomizer (semi-alt) | start R 91% | `Semi-alt, right-hand start` |
| 351 (singletap) | band alt 11%, roll 2.2% | `Singletap, right-hand start` |
| GamersDecision (roll) | roll 6.6%, main 97% vs fast 81% | `Roll, right-hand start, rolls fast bursts` |
| mikku1 (roll) | roll 18.0% | `Roll, right-hand start` |
| Pied wagtail (roll) | roll 64% | `Roll, left-hand start` |
| Antti (semi-alt) | roll 3.0%, start R 89% | `Semi-alt, right-hand start, light roll` |

### §4.5 What the classifier doesn't do

- **Quality judgement.** Never says one playstyle is better than another.
- **Mid-song style switching detection.** Profile aggregates over the whole input.
- **Recommendations.** No "you should switch to alt at this BPM."
- **Anomaly detection.** Comparing a player's profile against others or against their own history is problem detection (§5), a separate consumer of the profile.

### §4.6 Numerical thresholds

Fitted to 11 players. Several boundaries are narrow — see the margin column. Expect to revisit them as the corpus grows.

| Threshold | Value | Margin in corpus |
|-----------|-------|------------------|
| `ROLL_RATE` | 0.05 | 3.0% (Antti, not a roller) vs 6.6% (GamersDecision, roller). Was 0.065 (5.7% vs 7.2%) before the speed limit; re-centred so GamersDecision isn't on the edge. Split confirmed by the author |
| `ROLL_MAX_GAP_MS` | 80 | real gap; below the author's ~85ms ceiling, above 351's ~75ms (whose 75–80ms pairs still count) |
| `LIGHT_ROLL_RATE` | 0.03 | very narrow: 2.2% (351) vs 3.0% (Antti, just above) |
| `FULL_ALT_GAP_ALT` | 0.85 | 65% (ekumea) vs 94% (Raiden). Was `FULL_ALT_SLOW_ALT` on `slow_alt_rate` (72% vs 91%) until 2026-10-20, see §4.2 |
| `SINGLETAP_BAND_ALT` | 0.35 | 10% vs 53% |
| `BAND_LOW_MS` / `BAND_HIGH_MS` | 75 / 110 | where alters and singletappers diverge most |
| `MAIN_HAND_BIAS` | 0.65 | full-alt 50% vs everyone else ≥ 83% |
| `SLOW_SINGLETAP_ALT` | 0.30 | — |
| `SLOW_HAND_SHARE` | 0.85 | author 93%, GamersDecision 83% |
| `BURST_DEGRADATION` | 0.15 | GamersDecision 16 points; everyone else ≤ 7 |
| `CEILING_ALT_RATE` | 0.75 | descriptive only |
| `CEILING_MIN_PAIRS` | 20 per replay, 100 per player | descriptive only |
| `MIN_PAIRS` | 30 | minimum pairs per core metric (streams for start-hand bias, notes for slow-hand share). Below it the metric is null. Not tuned. |

### §4.7 Validation against the corpus

The corpus folders are the test set. Player-level labels must match the folder label for every labelled player.

The author's Ren'ai Heiki! Lethal Weapon-chan replay (85ms streams at their alt ceiling) must be `Semi-alt` on its own, not `Roll` (§4.2 roll speed limit).

ekumea's POISON replay (DT, alternated 1/2 notes at 133ms, every stream restarted on the main hand) must be `Semi-alt` on its own, not `Full-alt` (§4.2). Per replay, Raiden must be `Full-alt` at least 90% of the time and the other players at most 2%.

Per-replay agreement with the player label, current thresholds:

| Player | Agreement | Main confusion |
|---|---|---|
| Eriha (semi-alt) | 93/93 | — |
| Pied wagtail (roll) | 93/93 | — |
| author (semi-alt) | 91/94 | Singletap 2, Roll 1 |
| BCM, mangomizer (semi-alt) | 86/87, 88/89 | Roll 1, Full-alt 1 |
| ekumea (semi-alt) | 85/93 | Full-alt 8 |
| mikku1 (roll) | 83/89 | Semi-alt 6 |
| Raiden (full-alt) | 82/85 | Semi-alt 3 |
| 351 (singletap) | 68/95 | Semi-alt 20, Roll 7 |
| GamersDecision (roll) | 62/92 | Semi-alt 30 |
| Antti (semi-alt) | 62/78 | Roll 16 |

With `gap_alt_rate` for Full-alt (§4.2), 893/988 replays agree, up from 856: false Full-alt replays dropped from 37 to 9 and Raiden went from 72 to 82. ekumea's remaining 8 Full-alt replays alternate 87–97% of their gaps over 110ms, so they really were played alternating.

With the roll speed limit (§4.2), false Roll replays dropped for the alternators and singletapper: author 6 → 3 off-style, BCM 6 → 3, Antti 27 → 19, 351 33 → 27. Antti's remaining Roll replays are real fast rolls (2.8% of their colour changes under 60ms).

v1 rules that failed and were dropped:
- **Singletap = ≤ 2 keys at main density.** The singletap player uses all four keys evenly (18/25/27/30%).
- **Roll = main hand-alt < 0.85.** Only catches the heaviest roller. The other two alternate 90–97% overall, because rolling only happens on colour changes.
- **Same-hand runs ≥ 3.** Rolls are same-hand *pairs*.
- **Cross-stream continuity** (does the next stream continue the last one's alternation). Low (11–43%) for every non-full-alt player. On its own it separated nothing `slow_alt_rate` didn't; it now counts as part of `gap_alt_rate`, which fixes per-replay labels (§4.2).
- **Finger usage per colour.** Near 50/50 for everyone at main density. It's still reported, but no rule uses it.

---

## §5 Problem Detection (v1)

> Built from the same corpus as §4 (11 KDDK players, ~1015 replays). The original §5
> (classifier shape choice) was superseded by §4 and removed.

### §5.1 Principle

A **problem** is something in a player's gameplay worth their attention. It is judged against one of two baselines:

1. **The player's own baseline**: their profile (§4) built from all their replays.
2. **Peers**: the profiles of the other players in the labelled corpus.

**Playstyle is never a problem.** A same-hand pair is normal for a roller and a slip for an alternator. Rolling, singletapping or any other style choice is only flagged when it deviates from the player's *own* habits, or when it comes with an accuracy cost. This follows §4.5: no quality judgement, no recommendations.

### §5.2 Inputs and outputs

**Inputs:**
- The replay under analysis: `NoteRecord`s plus mod rate.
- The player's **baseline profile** (§4.2). It is built beforehand from a batch of the player's replays, and the replay under analysis is **not** part of it — new replays are compared against the stored baseline.
- Peer profiles: one per player in the labelled corpus, built the same way.

**Requirements:**
- Baseline-dependent findings need at least `MIN_BASELINE_REPLAYS` replays.
- Peer findings need at least `MIN_PEERS` peers.
- If a requirement isn't met, that finding type is skipped, not guessed.

Two kinds of output:

- **Replay problems.** Located in time, same shape as the existing `ProblemSection` in `analyzer.py`, so the viewer can show them unchanged later: `(start_ms, end_ms, kind, description, severity 0–1)`.
- **Player findings.** Not located in time; about the player as a whole: `(kind, description, evidence)`.

### §5.3 Existing accuracy problems — unchanged

Miss clusters, 100-clusters, UR spikes and timing drift (`analyzer.py::_find_problems` items 1–4) don't depend on playstyle and stay as they are. The old `double_tap` check (item 5) is replaced by §5.4.

### §5.4 Alternation breaks (replay problem)

**Definition.** A **break** is a pair of consecutive notes, both hit single-handed on the same side, at a real gap where the player normally alternates:
- **Expected alternation:** a 5ms `alt_curve` bin of the player's baseline with ≥ `BREAK_MIN_BIN_PAIRS` pairs and alt rate ≥ `BREAK_EXPECTED_ALT`.
- **Pairs involving `LR`** never count as breaks (§1a).

Players with no such bin (heavy rollers) have no expected alternation and therefore no breaks.

**Output.**
- Each break is a replay problem of kind `alt_break`, spanning the two notes.
- Breaks within `BREAK_MERGE_MS` of each other merge into one problem.
- **Severity:**
  - `BREAK_SEVERITY_COSTLY` if the second note or any of the next 3 notes is non-300
  - `BREAK_SEVERITY_CLEAN` otherwise

**Evidence:** breaks are costly. Non-300 rate on the note after a break vs the same speeds without a break:

| Player | Breaks / 1k pairs | Non-300 after break | Baseline | Next 3 notes |
|---|---|---|---|---|
| Project author | 4.3 | 14.0% | 2.4% | 7.3% |
| BCM | 2.4 | 11.6% | 0.9% | 10.1% |
| Raiden (full-alt) | 10.6 | 4.7% | 2.0% | 3.9% |
| 351 (singletap) | 2.7 | 23.8% | 2.0% | 18.6% |
| GamersDecision (roll) | 14.5 | 12.5% | 2.4% | 12.2% |
| Pied wagtail (roll) | — | no expected-alt bins | — | — |

This is an association, not proof of cause. A break may be the *result* of a fumble rather than its cause. Descriptions say "alternation break, followed by N non-300s", not "caused".

### §5.5 Off-style replay (replay problem)

**Definition.** A replay whose single-replay main style (§4.3) differs from the player's baseline main style, **and** that the replay's speeds don't explain. Kind `off_style`; it spans the whole replay.

**Speeds that explain it.** Each core metric of a replay depends on the speeds its map asks for, not only on the player. A roller who rolls fast bursts but alternates 60–80ms streams has a low roll rate on a map without fast bursts; a singletapper who doubles up at 75–80ms "rolls" on a map full of 75–80ms streams. So the replay is compared with its **speed-expected profile**: the replay's own profile with `colour_change_roll_rate`, `gap_alt_rate` and `transition_band_alt_rate` replaced by what the player's baseline habits give at the replay's speeds:

```
expected rate = Σ over 5ms bins (replay's pairs in the bin × baseline rate in the bin) / replay's pairs
```

- Roll: bins of `roll_curve` (§4.2). Gap alternation: `alt_curve` bins from 110ms up. Band alternation: `alt_curve` bins from 75ms up to 110ms.
- A baseline bin with fewer than `OFF_STYLE_MIN_BIN_PAIRS` pairs uses the baseline's overall rate for that metric.
- Bin edges approximate the metrics' exact gap ranges (e.g. a pair at exactly 110ms is in the 110 bin but not in `gap_alt_rate`). It is an expectation, so this is accepted.

If the speed-expected profile has the same main style as the replay, the player's usual habits at these speeds would have played like that too: not off-style.

**Severity:** `OFF_STYLE_SEVERITY`.

**Description:** names the metric that drove the different style. For example: "played like Roll (colour-change roll rate 9% vs your usual 2%)".

**Evidence:** off-style replays per player, leave-one-out baselines (2026-10-20, Full-alt from `gap_alt_rate`):

| Player | Style differs | Off-style (speeds don't explain it) |
|---|---|---|
| Pied wagtail | 0/93 | 0 |
| Eriha | 0/93 | 0 |
| BCM | 1/87 | 1 |
| mangomizer | 1/89 | 1 |
| Project author | 3/94 | 3 |
| Raiden | 3/85 | 3 |
| mikku1 | 6/89 | 6 |
| ekumea | 8/93 | 8 |
| Antti | 16/78 | 15 |
| 351 | 27/95 | 8 |
| GamersDecision | 30/92 | 10 |

The speed check removes 40 of 95, almost all from the two players whose style depends most on speed. GamersDecision rolls 17% of colour changes under 60ms but alternates 60–80ms streams, so a map without fast bursts reads Semi-alt. 351 doubles up at 75–80ms, so a map full of 75–80ms streams reads Roll. Kept: the author's Camellia – Blackmagik Blazing (Roll), ekumea's alternated maps (Full-alt), Antti's fast rolls.

Single-replay labels are noisy for some players (§4.7). This is accepted: players do deviate from their style from time to time, and these rates match that (confirmed by the author).

### §5.6 Weak speed zone (player finding)

**Rule.** Accuracy is compared **per speed against peers**, not against the player's own average: very fast notes are hard for everyone, so they aren't a personal weakness.

- **Windows:** 10ms wide, stepping 5ms, over real gaps 30–155ms.
- **Measure:** the non-300 rate of the second note of each pair.
- **Flag:** a window is weak when, with ≥ `WEAK_MIN_NOTES` notes on both sides:
  - the player's rate ≥ `WEAK_RATIO` × the median peer rate, and
  - the difference is ≥ `WEAK_MIN_DIFF`.
- **Output:** overlapping weak windows merge into one zone, and each zone is one finding. If the player's alt ceiling (§4.2) lies within `WEAK_CEILING_NEAR_MS` of the zone, the description says so.

**Evidence:**
- **Project author:** 75–85ms (5.8% vs peer median 2.0%), right at their ~85ms alt ceiling. Also 135–155ms.
- **351 (singletap):** 65–85ms, around their ~75ms ceiling.
- **No zones:** Antti, Eriha, ekumea and BCM.
- **Rollers:** broad zones.

**Known confound:** each player picks their own maps, so peer comparison mixes skill with map selection.

### §5.7 Peer comparison (player finding)

Players don't group neatly by label. The author, for example, has no other player with the same playstyle. So peers are compared by **profile similarity**, not by main style.

**Similarity space.** Each profile becomes a vector of five values in [0, 1]:

| Component | Value |
|---|---|
| roll | `min(colour_change_roll_rate / ROLL_SCALE, 1)` |
| slow alternation | `slow_alt_rate` |
| band alternation | `transition_band_alt_rate` |
| start-hand consistency | `start_hand_bias` |
| slow single-hand share | `max(slow_right_hand_share, 1 − slow_right_hand_share)` |

Distance is Euclidean. A profile with any component null is left out of the comparison.

**Handedness is ignored on purpose.** Only *how consistently* a player starts on one hand or singletaps with one hand counts, not *which* hand. Left vs right is a mirror choice, not a different style.

**Output.**
- The nearest peer(s) and their distance.
- The metrics where the player differs most from the nearest peer, largest first.
- For every core metric (§4.2) and the alt ceiling: the player's value next to the median and range of all peers.
- A metric outside the range of all peers is flagged **unusual**.
- If the nearest peer is further than `NO_CLOSE_PEER_DIST`, the finding says "no close peer".

**Evidence (corpus, nearest peer distance):**
- **Typical:** 0.18–0.30 (the semi-alt and plain-kddk players cluster together; mikku1 ↔ Pied wagtail 0.28).
- **Author ↔ 351:** 0.43, each other's nearest. This matches the author's own view that 351 is the closest but not the same. The differences:
  - alternation at 75–110ms: 53% vs 11%
  - colour-change rolls: 0.8% vs 2.2%
  - handedness (L vs R stream starts, ignored in the distance)
- **Without the handedness rule:** the author's nearest would be BCM (0.85) and 351 only second (1.09). The start-hand flip dominates.

### §5.8 Thresholds

| Threshold | Value | Notes |
|---|---|---|
| `MIN_BASELINE_REPLAYS` | 20 | |
| `MIN_PEERS` | 3 | peers with a complete profile needed for §5.6/§5.7 |
| `ROLL_SCALE` | 0.2 | roll rate that maps to 1.0 in the similarity space |
| `NO_CLOSE_PEER_DIST` | 0.35 | `[OPEN]` initial guess: typical nearest distance is 0.18–0.30; author and 351 are 0.43 |
| `BREAK_EXPECTED_ALT` | 0.95 | |
| `BREAK_MIN_BIN_PAIRS` | 100 | |
| `BREAK_MERGE_MS` | 2000 | |
| `BREAK_SEVERITY_COSTLY` / `_CLEAN` | 0.8 / 0.3 | |
| `OFF_STYLE_SEVERITY` | 0.5 | |
| `OFF_STYLE_MIN_BIN_PAIRS` | 20 | baseline bin size below which the overall rate is used (§5.5). Not tuned |
| `WEAK_RATIO` | 2.0 | |
| `WEAK_MIN_DIFF` | 0.01 | absolute non-300 rate |
| `WEAK_MIN_NOTES` | 300 | per window, each side |
| `WEAK_CEILING_NEAR_MS` | 10 | |

### §5.9 What problem detection doesn't do

- No recommendations or fixes ("try alternating here"). The deep analysis makes them (docs/deep-analysis.md).
- No pattern-level weakness: that is §8.1.
- No UI. Feeding `alt_break` and `off_style` into the viewer is a later UI change.
- Doesn't change the existing accuracy problems (§5.3).

### §5.10 Validation

Corpus checks (`pytest -m corpus`):
- Pied wagtail gets zero `alt_break`s.
- The author gets at least one `alt_break` across five replays (leave-one-out baselines).
- The author's Camellia – Blackmagik Blazing replay is flagged `off_style` as Roll.
- The author gets a weak zone overlapping 75–85ms, and its description mentions the alt ceiling.
- The author's nearest peer is 351 and vice versa, with "no close peer".
- Building the baseline excludes the replay under analysis. Corpus checks use leave-one-out.
- No weak zone for Antti, Eriha, ekumea or BCM.

### §5.11 Open questions

1. `NO_CLOSE_PEER_DIST` is an initial guess.

Resolved:
- Off-style noise is accepted as real deviation (§5.5).
- Peers are the labelled corpus, compared by similarity rather than style (§5.7).
- The baseline is a stored profile that excludes the new replay (§5.2).

---

## §6 [REMOVED]

(Original §6 covered layout handling and inference — out of scope, see Scope.)

---

## §7 Edge Cases

| Case | Behavior |
|------|----------|
| Every core metric below `MIN_PAIRS` | `Unknown — insufficient data` |
| Map with no streams (all isolated notes) | No colour-change or start-hand data; rules needing them are skipped. Likely `Unknown` for a single replay. |
| Map with only one color | `colour_change_roll_rate` is null, so the Roll rule and `light roll` are skipped |
| DT/HT replays | Stream links use real gaps (chart gap ÷ mod rate), since hand behaviour depends on physical speed. Snapping and the transition-zone snap check stay in chart space. |
| Replays with miss% > 30% | Still classified, but label gets `[low-quality play]` annotation since data may be unreliable |
| Extreme BPM swings / gimmick timing points | Real-gap bounds apply first, so absurd BPMs only affect pairs inside the transition zone. Aggregation happens per density bucket. |

---

## §8 Pattern Layer — Other Consumers

The pattern layer is built so the classifier isn't its only client. Future consumers (some already partially implemented):

1. **Per-BPM accuracy** — group notes by BPM bucket, compute hit accuracy per bucket
2. **Pattern frequency** — count occurrences of N-gram color patterns (DKDK, DDKK, etc.)
3. **Pattern weakness** — accuracy per N-gram, identify low-accuracy patterns
4. **Stream-length comfort** — accuracy as a function of stream length
5. **Burst detection** — locate fast-density notes embedded in slower streams

The note record (§3.1) carries enough information to support all of these without re-parsing.

Items 3 and 4, plus a speed-change breakdown, are specified in §8.1. It replaces the old 4-note window analysis (`pattern_analysis.py`).

### §8.1 Pattern weakness (v2)

**Purpose.** Find the stream patterns a player hits worse than their speed alone explains, and show how they were played.

**Why the old analysis is replaced.** It slid a 4-note window over every note and kept windows whose gaps were all ≤ ¼ beat + 5ms (chart time). Measured on 38 corpus replays:
- 25% of stream notes (§3.3) were never in a counted window: every 3-note stream (12.3k notes), and every 1/2- and 1/3-snapped stream.
- Each window was scored by its worst note, so one 100 counted against up to 4 overlapping patterns.
- Long streams produced one window per note and swamped the counts.
- Speed wasn't controlled for, and a pattern was shown after 3 occurrences.

#### Principle

1. **Each note is judged once.** Every stream note is attributed to the context it was played in. The note is the only one whose result counts for that context.
2. **Speed is controlled for.** Fast notes fail more for everyone. A note's **expected** non-300 rate is the player's own non-300 rate at the same real gap to the previous note: the `non300_curve` of §4.2, 5ms bins. A context is compared with the sum of its notes' expected rates, not with the overall accuracy.
3. **Weakness needs evidence.** A context is flagged only when its excess over expectation is statistically clear (see Flagging).
4. **Hard for everyone is not a weakness** (§5.1, §5.6). A flagged context must also be worse than for other players, measured as the same ratio.

#### Notes and contexts

v2 (2026-12-18, the author asked for more information, other snappings and gaps) adds the last five rows. The first three count stream notes (§3.3) only, the first note of a stream included.

| Breakdown | Key of a note | Values |
|---|---|---|
| **Colour pattern** | the colours of the note and up to `PATTERN_NOTES − 1` notes before it, within the same stream | e.g. `KDDKD`; shorter when the stream started less than `PATTERN_NOTES` notes ago, marked as such (`\|DK` = the stream's 2nd note) |
| **Stream position** | the note's 0-based position in its stream, capped | 0, 1, …, `POSITION_CAP`+ |
| **Speed change** | real gap into the note ÷ the previous gap, notes at position ≥ 2 only | faster < `CHANGE_FASTER`, slower > `CHANGE_SLOWER`, else even |
| **Snapping** | the `gap_snap` of the gap into the note, in streams or not | `1/2`, `1/4`, `1/6`, … |
| **Snapping change** | the previous gap's snapping → this gap's, when they differ; stream notes at position ≥ 2 | `1/4→1/6` |
| **Gap** | the last note of a burst, the empty steps, the first note after it | `K·K` (one empty step), `D··K` (two), up to `MAX_EMPTY_STEPS` |
| **Finger** | the finger that plays the note and the one its hand played two notes earlier | left kat after left kat |
| **Colour pattern or gap at one snapping** | as above, but every gap has the same snapping | `1/6 KDDKD`, `1/4 K·K` |

- **Gap.** A burst is two or more notes at stream speed (real gap ≤ `NEVER_STREAM_GAP_MS`). The gap after it is 2, 3 or 4 of the burst's steps long (±`EMPTY_STEP_TOLERANCE` of a step), so 1, 2 or 3 steps are empty, and another burst follows: the next note comes within one step. (A lone note after a gap is played differently, usually by the other hand.) The judged note is the first one after the gap. The author's own worst spot is the reason for it: a pattern ending in K, one empty 1/4, and the next one starting with K.
- **Finger.** Stream notes at position ≥ 2 played strictly by turns (hand A, B, A), with gaps within 15% of each other. The finger is that of the press meant for the note (docs/deep-analysis.md §2), so a miss counts for the finger that made it.
- **At one snapping.** The run of notes with that gap snapping takes the stream's place: the pattern is cut and marked (`|`) where the run starts. It doesn't have to be at stream speed, so 1/2 and 1/3 patterns count at any speed. Kept for `PATTERN_SNAPS`. These are shown, and flagged, only when that snapping is chosen: the same notes are already in the first rows.
- A snapping is what the map says. Maps with half the BPM write 1/4 streams as 1/8, so the real speed is shown next to it.
- **Big notes** count as their colour. Separating them added no predictive value (held-out test below).
- **Rhythm** is covered by speed (expected rate) and speed change in the stream-wide colour patterns. They are also kept per snapping.
- **The judged note** is the last of the pattern. Its result is the only one counted. A pattern's earlier notes are its lead-in. Patterns are shown as the lead-in, an arrow, then the judged note (`KDDK → D`).

#### Flagging

For a context with `n` notes, `observed` non-300s and `expected` = Σ expected rates of its notes:
- `ratio = observed / expected`
- **Flag** when all of these hold:
  - `observed − expected ≥ PATTERN_MIN_EXCESS`
  - `P(X ≥ observed) < PATTERN_ALPHA`, with X ~ Poisson(`expected`)
  - when at least `MIN_PEERS` peers have the context with `expected ≥ PATTERN_PEER_MIN_EXPECTED`: `ratio ≥ PATTERN_PEER_RATIO × median peer ratio`. With fewer peers, `ratio ≥ PATTERN_PEER_RATIO` and the finding says so: with millions of notes even 1.05× is statistically clear.

Flags are ordered by excess (`observed − expected`), largest first.

#### Hand breakdown

For a flagged **full-length** colour pattern, the notes are split by the hand sequence of the lead-in (§3.4; a missed lead-in note shows as `?`). For each hand sequence with at least `HAND_MIN_SHARE` of the pattern's notes:
- its share of the pattern's notes
- its ratio

For a gap it is the hand before the gap and the hand after it (`L→L`).

This shows whether a pattern is weak in general or only when played a certain way. For example, the same pattern may be fine when started from the other hand.

#### What is kept per context

Notes, non-300s, expected non-300s, misses, and the average timing of the hits (real ms). For the player's stored stats also the notes and non-300s per speed (5ms bins), so a pattern can be shown at each speed next to what that speed predicts.

#### Outputs

- **Player (profile):** built with the stored playstyle profile (§5.2) from the same batch of replays, stored with it. Expected rates use that batch's `non300_curve`. Output: the flags of all breakdowns, each with `n`, `observed`, `expected`, ratio and median peer ratio; hand breakdowns for flagged colour patterns; the ratio of every snapping, finger, stream position and speed change, flagged or not; the ratio per half-year, where `expected ≥ TREND_MIN_EXPECTED` (fewer notes only show noise).
- **Replay:** the same breakdowns for the one replay. Expected rates use the replay's **own** `non300_curve`, so a hard map doesn't make every pattern look weak. A snapping is the exception: in one replay nearly all notes at a speed have the same snapping, so it would be compared with itself. Its expected count is what the player usually loses at that snapping and those speeds (their stored counts per speed). Peers are compared by their stored player ratios. Next to it: the player's flagged contexts from their stored profile, with this replay's `n` / `observed` / `expected` for each.

#### Thresholds

| Threshold | Value | Notes |
|---|---|---|
| `PATTERN_NOTES` | 5 | 4 lead-in notes + the judged note (author's choice: reads more naturally than 3 + 1) |
| `POSITION_CAP` | 8 | positions ≥ 8 share one key |
| `CHANGE_FASTER` / `CHANGE_SLOWER` | 0.85 / 1.18 | gap ratio; 1/4→1/6 is 0.67, 1/4→1/3 is 1.33 |
| `PATTERN_ALPHA` | 0.001 | |
| `PATTERN_MIN_EXCESS` | 5 | non-300s above expected |
| `PATTERN_PEER_RATIO` | 1.25 | |
| `PATTERN_PEER_MIN_EXPECTED` | 5 | a peer's ratio counts only from this much expectation |
| `HAND_MIN_SHARE` | 0.05 | rarer hand sequences are stored together as "other" |
| `TREND_MIN_EXPECTED` | 10 | a half-year's ratio is ±30% by chance at this point |
| `USUAL_MIN_NOTES` | 50 | at one speed; with fewer, the player's average at that snapping is used |
| `MAX_EMPTY_STEPS` | 3 | |
| `EMPTY_STEP_TOLERANCE` | 0.12 | of a step |
| `PATTERN_SNAPS` | 1/2, 1/3, 1/4, 1/6, 1/8 | |

#### Evidence (corpus: 11 players, 988 replays with beatmaps)

**Colour context matters beyond speed.** Every player has 4-note contexts at 1.3–3.3× their speed-expected non-300 rate, and 5-note contexts up to 4.7×. The weak contexts differ by player: KKKKK for the full-alt player (4.7×), DKDDD for the singletapper (2.9×).

**Which key.** Held-out test: fit on even replays, score log-likelihood on odd ones, gain over speed alone per 1000 stream notes:

| Key | Gain |
|---|---|
| 4-note colour context | 0.3–4.4 |
| 5-note colour context | 0.5–5.1, better than 4 notes for all 11 players |
| 6-note colour context | 0.7–5.2 |
| 4-note context + position + speed change | 0.8–5.3; matches or beats 6 notes for 7 of 11 players |
| big-note flag | adds nothing (≤ 0.04) |

So colour, position and speed change are kept as separate breakdowns, and the colour pattern is 5 notes: 4 lead-in notes plus the judged one, as the author asked.

**Position and speed change** (ratio to speed-expected, all players):
- Positions 1–4 are hit better than expected: 0.4–0.9×.
- Position 8+ is hit worse for every player: 1.1–2.0×.
- A stream that slows down is 1.6–6.8× for everyone. With the peer condition it remains flagged only where a player is far above the others: the full-alt player at 6.8× (peers 2.9×), and two semi-alt players.

**Flagging is not noise** (5-note patterns).
- Shuffling outcomes within each speed bin (null) flagged 2 contexts in 110 shuffled players (0.018 per player, 10 shuffles; judging of §2.1 as of 2026-10-19). Real data gives about 8 per player.
- On real data, 19% of replays (190/988) have at least one flag.
- Split-half (even vs odd replays): fewer flags reproduce than with 4 notes, since each pattern has half the data. For example, Pied wagtail 6 of 10/10, the author 5 of 10/7, GamersDecision 2 of 5/11. A player-level flag needs the whole batch. A single half isn't enough.

**Snappings, gaps and fingers** (v2, 12 players' stored replays, 2026-12-18):
- Not noise: the shuffled corpus gives 0–0.07 flags per player for all streams and for each snapping (5 shuffles).
- The author's K, one empty step, K is 1.51× (55k notes) against 1.03× for other players, and 1.69× when the left hand plays both sides of the gap (0.85× for the right). One empty step is flagged for a K after the gap only.
- 1/3 notes are the author's largest single loss: 1.92× against 1.21×.
- Changing from 1/6 back to 1/4 is hard for everyone (author 3.7×, others 6.2×), so it isn't flagged.

**Peer condition.** It keeps personal weaknesses and drops shared ones:
- Singletapper: DKDDD 2.9× vs peers 1.3×.
- Full-alt player: KKKKK 4.7× vs 1.9×, DDKDK, KDKKK.
- Patterns ending KKKD, which are 1.4–1.5× for the median player, drop out for most players.

**Hands explain some weak patterns** (lead-in hands, share, ratio):
- GamersDecision KDDK → D: L-R-L-R 76% at 1.6×, R-R-L-R 18% at 2.1×, R-L-R-L 6% at 0.9×.
- Pied wagtail KKDK → D: L-R-L-L 71% at 2.2×, L-R-R-L 17% at 1.2×.
- Full-alt KKKK → K: 6.2× and 4.3× from either hand. The pattern itself is weak.

#### Validation

Corpus checks (`pytest -m corpus`):
- The singletapper has a flagged colour pattern ending KDDD.
- The full-alt player has one ending KKKK.
- Shuffling outcomes within speed bins flags at most 0.1 contexts per player, averaged over 5 shuffles, for all streams and for each snapping on its own. The many tests at α = 0.001 make the odd chance flag expected.

#### What it doesn't do

- No recommendations ("start KKDKD from the left").
- The profile doesn't say where in which map. In a replay, clicking a pattern goes to the next place it wasn't a 300.
- Notes outside streams are left to the speed curve and weak zones (§5.6).

---

## §9 Out of Scope

- UR / accuracy / hit-window math (separate, correct as far as we know)
- Rendering / UI
- Difficulty / star rating estimation

---

## §10 Open Questions

Tracked in one place:

1. §5.11 — `NO_CLOSE_PEER_DIST` initial guess

---

## §11 Process

For any new addition:

1. State the behavior in plain language in this spec
2. Update the spec section
3. **Then** design the algorithm
4. **Then** write the code
5. **Then** add tests

Resist algorithm-first thinking. The previous implementation went algorithm-first and produced unreliable code that was hard to defend.
