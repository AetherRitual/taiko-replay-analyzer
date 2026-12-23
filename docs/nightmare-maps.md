# Nightmare Maps — Specification

> **Status:** v2 (2026-12-20). v1 (2026-12-19) made up its own patterns; the author found its maps
> didn't play well and asked for a study of their whole map library (§5). v2 is built on that. Their verdicts since:
> stamina and gaps fine; tech redone twice the same day (§5, §7), then aimed at star ratings (§9) because the
> maps had become watered down and their difficulty was inconsistent. Speed is no longer written: it's the song itself,
> sped up (§14).
>
> From a profile: pick a song and a kind of map, and get a new difficulty of that song made of what this player is worst at.

## §1 Purpose

Practice diffs (`practice-diffs.md`) repeat a part that already went wrong. A **nightmare map** is the other way round: it takes a song the player likes and writes a difficulty for it from their pattern data (`playstyle-detection.md` §8.1), so the weak spots come up far more often than in a normal map.

Author's decisions (2026-12-19):
- The rhythm is **built on an existing difficulty** of the song: its busy and calm parts and its main beats stay.
- The **level is picked per map**, and what it gives is shown before making it.

## §2 What the player picks

- **Song:** any map folder in the osu!stable `Songs` folder. The ones played most are listed first.
- **Kind:**

| Kind | What it's made of |
|---|---|
| Speed | the song's own difficulty, sped up to test how fast they can go (§14) |
| Stamina | long streams with few rests |
| Tech | odd rhythms on a 1/4 body, as in real tech maps |
| Gaps | short patterns with a gap between them |
| Everything | each section of the song is stamina, tech or gaps |
| Odd snaps | a tech map with odd snaps set into it, the way the mappers of the hardest tech maps do it (§15) |

- **Level:** the star rating aimed for, as osu! shows it (§9). The three levels come from the player's own plays: the star ratings (at the play's speed) of their last `PLAYS` plays, in order; `LEVELS` takes the middle one, the one two thirds up and the one four fifths up. Plays on rate edits and on difficulties made here don't count: otherwise playing nightmare maps makes the next ones harder.

| Level | Of their last 200 plays | The author's, 2026-12-20 |
|---|---|---|
| Like your usual maps | half are easier | 6.7 |
| Hard for you | 67% are easier | 7.4 |
| Nightmare | 80% are easier | 8.1 |

v1 and v2 aimed for an expected accuracy (95, 90, 85%) instead. The author found the hardest no different from the easiest, fast songs impossible and slow ones empty. Their plays agree: five tech maps made for 94–96% were anything from 6.9 to 7.9 stars, and they got 87–94% on them; two others were over 9. Star rating doesn't know this player, but it's the same scale for every song, and they know what it feels like. The generated map they liked best (Mynarco) is 8.17.

**Fast songs** get higher levels: from 180 BPM they rise evenly, by `RISE` (1 star) at 300 and no more after that (`RISE_BPM`; the BPM most of the song is at). The author found that one target for every speed holds fast maps back, since speed alone makes them harder, and asked for a gradual rise with a limit. Their own plays have it too:

| BPM as played | 140–165 | 165–185 | 185–205 | 205–230 | 230–260 | 260–300 | 300–360 |
|---|---|---|---|---|---|---|---|
| median stars where they got 93–96% (last 5,000 plays) | 5.6 | 6.4 | 6.6 | 6.9 | 7.5 | 8.1 | 8.4 |

Of their last 1,000 plays, the one four fifths up is 7.7 stars at 175–185 BPM and 9.2 from 290. Tech maps at the hardest level (8.1 at 180 BPM), medians of 32 of their songs:

| song's BPM | rise at 300 | stars | whole groups per 100 notes | rests | notes, × the original |
|---|---|---|---|---|---|
| 200–230 | 0 → 1 | 8.1 → 8.4 | 12 → 11 | 25 → 20 | 1.35 → 1.40 |
| 260–300 | 0 → 1 | 8.1 → 8.9 | 6.3 → 8.9 | 40 → 28 | 1.12 → 1.23 |
| 300 and up | 0 → 1 | 8.1 → 9.1 | 2.7 → 5.7 | 60 → 42 | 1.04 → 1.12 |

A rise of 1.5 gives 9.6 at 300 BPM, over what they play. The same chart sped up from 180 to 300 BPM would go from 8 to about 12, so fast maps are still simpler than slow ones.

**Slow songs** get lower levels: below 230 BPM they come down evenly, by `FALL` at 130 (`FALL_BPM`): 1.2, 0.9 and 0.6 stars. With one target, slow maps had only 1/8 left to find stars with, and the author found them spammed with it. The hardest level comes down least, because they want it to stay complex. This adds to the rise above, so between 180 and 230 BPM both count.

**Lower levels** (2026-12-23): both are made for 6–8 stars. A level under 6 (`FULL_CHANGE`) changes by that much less, in proportion; before, someone who plays 1 star was asked for 0 on a slow song.

**Song speed:** every other kind can also be written for the song sped up (§14). The level follows the speed it then has.

Maps are written for NoMod.

## §3 What's hard for the player

This decides which patterns are chosen (§6, §7). It no longer decides how hard the map is (§9).

The chance that a note isn't a 300, from the player's stored data:

```
p = 0.91 × speed × pattern^0.67 × position^0.65 × change^0.93 × gap^0.39 × (300 window / 29 ms)^−0.55
```

- `speed`: their non-300 rate at the real gap (`non300_curve`; neighbouring 5 ms bins are added until there are `RATE_MIN_NOTES` notes).
- The others are the note's ratios from §8.1: colour pattern or gap at one snapping, stream position, snapping change, gap. Each is `(observed + 10) / (expected + 10)`, so rare ones stay near 1. No data: 1.
- `p` is at most 0.9. The share of non-300s that are misses is the player's own.
- Accuracy = 1 − mean(p) × (misses + ½ × 100s).

**Evidence.** The exponents are a Poisson fit to 914 of the author's replays (1.19M notes, 2022–2026). By tenths of predicted difficulty, predicted → real: 2.6 → 2.6%, 3.1 → 2.9%, 4.2 → 4.4%, 5.8 → 5.8%, 9.4 → 8.2%, 14.1 → 15.2%. Above 25% it's too kind (33 → 38%). A single play varies much more than that (correlation 0.44 per replay): it's the average over many tries, not a promise.

Long streams hardly need a term: in these replays the rate stops rising after about 16 notes. The exception is past 128 notes at gaps under 50 ms, where it's 1.5× higher, so `p` is multiplied by that.

## §4 Backbone

- The difficulty in that folder with the most notes whose star rating isn't over the level (none: the one with the lowest). If even the mildest rewrite of it ends up more than `OFF` over the level, the next one is tried. Taiko difficulties come first; a song without any uses its osu!, mania or catch ones, in that order.
- From those, every object's start (and a slider's end) is one note, kat if it has a whistle or clap.
- Not used:
  - **Rate edits:** the tag `osutrainer`, or a name with a rate or BPM (`1.1x`, `(330bpm)`); a rate of 1 (`x1.0`) is the song's own speed. They have the most notes and the highest speed, so v1 kept picking them, and it wasn't the song the author chose. Some don't say so in their name (`od10` on `Freedom Dive120.mp3`), so the folder's song files are compared too (`rate_edit_songs`): one is a rate edit when its name has a rate and another's hasn't (any difficulty's, a named rate edit's too), or when a chart on it is also on another at a different speed. Every difficulty on it is left out. The song most difficulties use is the original, or the slower. A set uploaded only at a higher speed is a song of its own. It finds 205 difficulties in 64 of the author's folders, besides the 2,452 that say so. Until 2026-12-21 `x1.0` counted as a rate edit too: in KawaiiBass's Sugar Loli (`x1.0`–`x1.4`, and stream maps only on the 1.2x and 1.3x songs) that left only the stream maps, and the 1.2x one was taken for the song. Six folders' own-speed difficulties were lost that way.
  - **Parts of the song:** less than `MIN_SPAN` of the longest difficulty (the author's own practice cuts).
  - Difficulties this app made. They're told by the tag `taiko-replay-analyzer`, or by name: those from before 2026-12-20 don't have it, and real maps have the tags `practice` and `nightmare` too. The library (§5) leaves out both kinds as well, and songs with nothing else aren't listed.

## §5 How mappers write

A study of the author's `Songs` folder on 2026-12-20: 32,043 taiko difficulties, 35M notes. "Hard maps" below are the 18,556 with at least 300 notes, 20% of them in streams, at the song's own speed.

**Rhythm**
- 60% of hard maps use nothing finer than 1/4. 15% add 1/6. All four of 1/3, 1/4, 1/6 and 1/8: 1%.
- 1/4 patterns have an odd number of notes: 3 (49%), 5 (19%), 7 (6%). 91% end on a beat or half-beat.
- 1/6 patterns have 4 notes (64%), then 2, 7 and 13. Their real gaps are mostly 45–70 ms (74%); under 35 ms is 3%.
- Long streams start (47%) and end (46%) on a downbeat, and are 4, 8, 16 or 32 beats long. After one comes a 1/2 gap (67%).
- Finer than 1/4 among the fast notes: 1/6 is over 21% in a tenth of the maps and over 38% in 3%.

**Colours**
- The colour changes on the beat 87% of the time, on the half-beat 63%, between them 35%: `DDK`, `KKDDK`, `KKKD` (1/6).
- Runs of one colour in streams: 1–2 notes 84%, 3–4 15%, longer about 1%.

**From an easier difficulty to a harder one** (5,684 pairs, same song)
- 97.5% of the notes on beats stay, 96% on half-beats, 82–85% on the 1/4s between. 75% keep their colour.
- 1/4s are added where they join notes: 22–27% of the places between two notes, 3–5% of those beside none.
- The further from the nearest note, the less is added: on empty beats and half-beats 37% within a beat, 10–25% from 1.5 beats on, 8–13% from 3.

**Repetition.** A busy measure has the rhythm of the one 4 before it 18% of the time (8% for any two measures of the map), and its colours too 6%.

**The music itself adds little.** Onset strength in four bands of the audio tells a 1/4 with a note from one without (AUC 0.70 within a map, 499 songs), but hardly a don from a kat (0.53). Knowing the easier difficulty, it improves the guess of where a harder one adds 1/4s from 0.768 to 0.782 (500 pairs). So the app doesn't listen to the song: the backbone already has the music.

**The library.** Every measure of the hard maps with fast notes is kept, from its downbeat up to and including the next: which ticks have notes, their colours, and how many songs use it per tempo (12% bands). Measures of only 1/4 and slower need `MIN_SONGS` songs; those cover 61% of all measures ever mapped. It's 361,000 measures in 84,000 rhythms. With the tech maps below it's read once (under a minute) and stored as `measures.gz` next to the profiles. Delete the file to read the Songs folder again.

**Tech maps.** The author's first example was BUZZ CUTZ [Null] (Raphalge, 193 BPM). It showed that 1/8s between 1/4s without rests are an ordinary map at half its BPM, and that a section has a theme that holds and develops. But it's "literally the hardest tech map in the game": the maps made from maps like it got too dense and were full of its 1/12 double. The examples to follow are these (2026-12-20):

| per 100 notes | whole groups | broken groups | changes | rests | 1/4 |
|---|---|---|---|---|---|
| Infernoplextratone [Alice's Hell Oni] | 4.0 | 0 | 6 | 31 | 81% |
| Synthesis.transcendence() | 6.5 | 0.3 | 11 | 20 | 74% |
| Breakcore KakumeiZenya [Hell Oni] (the author's own) | 6.5 | 0.5 | 12 | 11 | 71% |
| they besties [hell oni] (150 BPM) | 17.8 | 0 | 33 | 6 | 49% |
| FM Synthesis Experiment [Catalyst] (150 BPM) | 11.8 | 4.5 | 26 | 12 | 44% |
| Velvet Hammer [Oni] (145 BPM, swung) | 8.5 | 3.4 | 50 | 15 | 23% |
| BUZZ CUTZ [Null] | 6.9 | 5.2 | 16 | 24 | 61% |
| the Mynarco map made first, up to 2:52.9 (liked) | | 2.5 | | | |
| all of it (full of 1/12 doubles after that) | 13.4 | **7.4** | 30 | 15 | 49% |

- A **group** is a run of one odd rhythm (under half a beat, not 1/4). It's **whole** when it fills 1/4s exactly: four notes of 1/6 fill a half-beat, three of 1/8 a 1/4. (Pairs are counted with the whole ones in this table.)
- A **pair** is two different gaps that fill a half-beat, neither finer than 1/8: 3/8 + 1/8, or 1/3 + 1/6. The liked part of the Mynarco map has 3.2 per 100 notes.
- The rest are **broken**: lone 1/12 doubles, single 1/6s and the like. They're rare accents.
- Tech the author likes is 1/4 patterns with whole groups and pairs set into them, at places that keep changing.
- 32–90% of the examples' busy measures have an odd rhythm in them, and 96% in the liked part of the Mynarco map.

The version between called pairs broken too, so the maps lost what had made the first Mynarco good, and the author found them watered down.

**Swing.** Velvet Hammer's body is 5/16 + 3/16 instead of 1/4 + 1/4. Those count as 1/4 here, and a song with at least `SWUNG` of them for each straight 1/4 is swung. Measures with swing are only used in swung songs, and runs of straight 1/4 only in straight ones. It's rare: 2 of 1,200 of the author's songs, and 909 measures in the library. So it gives data mostly for the whole groups it has.

`is_tech` finds maps like these: at least 400 notes, 40% of the gaps in patterns 1/4 or pairs, 3 whole groups per 100 notes, at most 7 broken ones, 5 changes, 5% rests, and no long runs of 1/8. In the library 1,731 songs have such maps, with 294,000 measures. They're kept whole, measure after measure.

## §6 Choosing a measure (stamina, gaps)

Every measure of the backbone may be replaced by one from the library. It isn't when a drumroll or denden touches it, or a note is off the 1/4, 1/6 and 1/8 grid.

**Joining.** Measures share their downbeat note: the next one starts with the colour the last one ended in. So a pattern that resolves on the downbeat still does, and every measure on the map is one a mapper wrote.

**The rhythm** comes first. Those used around this tempo are scored, and one of the best `SHORTLIST` is drawn:

```
score = 0.8 ln(songs) + what the kind wants − changes × (1 + calm) × (1.2 − 0.3 force)
        − finer notes × (by kind) − notes in silence × 1.6 + (2 force − 0.5) × ln(expected non-300s per note)
```

- **Main beats stay:** no note on a beat is lost, and at most one on a half-beat.
- `changes`: −ln(odds) of each added or lost note from §5 (`ADD_*`, `DROP_*`). `calm` is 0 in the busiest parts and 1 where the song is quiet, so the map is busy where the song is.
- **What the kind wants:** stamina, notes linked into streams; gaps, a gap after a short pattern, at most 5 notes. Gaps don't let a stream run over the downbeat, stamina does.
- **Finer notes** (between the 1/4s, and not in the backbone) are off the music in most songs, so they cost by kind, and the cost doesn't go away at the harder levels. Without it, 90% maps of 1/4 songs came out 40–55% 1/6 and 1/8, and gap maps had the author's `K·K` 8 times per 1,000 notes instead of 50–60.
- **Only speeds they've played:** a pattern of `n` notes is allowed when its gap is no faster than their **fastest** at that position in a stream. Going faster in 5 ms bins from the one they play most (under 110 ms), that's the last one with `FASTEST_MIN_NOTES` notes and at most `FASTEST_MAX_RATE` non-300s. For long streams (8 notes in and later) it also needs `LONG_SHARE` of those notes. A shorter run is never slower than their long streams. See §17.
- **The song repeats, so the map does:** where the backbone has the rhythm of 4, 2, 8 or 1 measures before, the new rhythm from there is used again (80%).

**The colours** are then drawn from those mappers give that rhythm:

```
score = 0.7 ln(songs) + (2 + force) × weakness − (0.5 − 0.2 force) × notes that change colour
        − notes over MAX_RUN in a row − AGAIN × times used in the last RECENT measures
```

`weakness` adds up ln(ratio) of §3's colour patterns and gaps in the measure; the same one again adds only a little, or the map would be one pattern over and over. In gap maps, gaps count three times.

Notes that stay with their colour are the backbone's own lines, hitsounds and all. A finisher that gets a fast note after it becomes a normal note.

## §7 Weaving tech

Choosing measure by measure can't give a map themes. Tech follows passages of the tech maps instead, a measure after the one before it in the same map, for as long as they fit the song.

The way through the song with the best total is picked, `WINDOW` measures at a time:

```
a measure = INTEREST × what it offers − what it does to the song's notes − how far it is from the stars wanted
            − tempo difference × 3 − AGAIN × times used before − wear + STING × sting
next      = the following measure of the same map: free
            another passage: JUMP (5 at an 8-measure line, 7 at a 4-measure line, 10 elsewhere)
            the song's own measure: OWN
```

- **Stars wanted:** every measure has **local stars**, about the star rating of a map that repeats it for ever (`local_stars`: speed and rhythm terms fitted to §9's on 2,500 measures; correlation 0.98, 0.35 stars off on average). The busiest measures aim for `(GOAL + GOAL_FORCE × force) × the level`, the calmest for `CALM` of that. Each star under costs `EASIER`, each star over `STRONGER`. This is what keeps a slow song from being empty and a fast one from being impossible: the same number of notes isn't the same difficulty at another tempo.
- **What it offers:** whole groups, best at one to three in a measure and bad from six on (`WHOLE`); more than one kind; pairs (`PAIRS`); a little for rests and changes. Each broken group takes off as much as one whole group gives (`BROKEN`). It counts for less where the song is calm.
- **What it does to the song's notes:** lost beats 3, lost half-beats 1.2; added beats 1.1, half-beats 0.5, notes over 1.25 beats from any other 1.2 each; a little for notes over one more than the song has there (`BUSIER`) and for far fewer (`EMPTIER`).
- **1/6 before 1/8:** each whole group of 1/6 is worth `SIXTHS` more (up to 4 in a measure), and each gap of 1/8 or finer after the first `FREE_EIGHTHS` costs `EIGHTHS`. Author's decision (2026-12-20): the two lower levels should be mainly 1/6, and the highest lean that way too. Real tech maps have as many 1/8 groups as 1/6 or more at 130–190 BPM, so this is on purpose not like them. At `EIGHTHS` 0.8 without any free there was no 1/8 left at all. Medians of 36 songs, groups per 100 notes, 1/6 and 1/8:

| song's BPM | lowest level | middle | highest |
|---|---|---|---|
| under 165 | 4.0, 1.7 → 5.7, 0.5 | 6.5, 3.5 → 9.5, 0.8 | 10.1, 3.5 → 12.6, 0.7 |
| 165–190 | 3.8, 1.8 → 4.3, 0.4 | 7.0, 2.2 → 7.1, 1.3 | 9.1, 3.8 → 11.1, 0.9 |
| 190–230 | 3.5, 1.2 → 5.2, 0.5 | 5.3, 2.3 → 6.4, 0.8 | 8.0, 2.7 → 9.7, 1.9 |
| 230–310 | 1.9, 0.6 → 2.3, 0.5 | 3.3, 1.4 → 4.7, 0.6 | 6.9, 1.6 → 6.9, 0.7 |

- **No offbeat 1/8:** a measure where a group of 1/8 or finer starts anywhere but on a beat or half-beat is never used (`is_offbeat`). The author can't read them (a 1/8 double from the second 1/4 of a beat, Egret and Willow at 00:32:881). Mappers do write them: 33% of the 1/8 groups in tech maps at 130–165 BPM, 21% at 165–190, 4% over 230. `is_whole` only looks at how long a group is.
- **Wear:** a measure whose odd rhythm came up more than twice in its passage's last 8 measures costs `WORN` for each time over. Real maps do this too, but the author found it spammy.
- **Sting:** ln of how much worse than its speeds alone the measure is for this player (§3's patterns, gaps and snapping changes). Speed is left out on purpose: the stars look after that.
- Sources are within ±35% of the tempo, never faster than their **fastest** (§6), and never maps of the same song.
- Ticks are 1/480 beat here, so 1/5, 1/7 and 1/12 survive.
- **Fewer rare colours** (author, 2026-12-21: tech is "really good, just needs some nerfing of non standard coloring that makes it really hard to read", and then "i like the uncommon colourings, just make them a bit less common"). A group of 2–4 notes (from the note before its first odd gap to the one after its last) has a **common** colouring when it and its mirror (D and K swapped) are among those that make up 80% of the groups of its snapping and length in all hard maps (`COMMON_COLOURS`, from 24,920 maps). For 1/6 quads those are KKKD, DDDK, KDDK, DKKD, KKKK and DDDD; for 1/8 doubles KK and DD; 1/8 triples KKD, DDK, KKK, DDD. The rest are 10–18% of real groups, and as many of the made maps' (17% of their 1/6 groups). Half the groups with another colouring (`RECOLOUR`) get a common one, drawn by how common it is among those starting with the group's first colour, which stays (it belongs to the 1/4s before it). Longer groups and the 1/4s around them keep their colours. On 36 songs, a median of 6% of the groups have another colouring now (p90 12%).

The result (18 songs, medians; before 1/6 came first):

| per 100 notes | whole groups | pairs | broken | changes | rests | 1/4 | busy measures with an odd rhythm | notes, × the original |
|---|---|---|---|---|---|---|---|---|
| made, 6.9 stars | 6.6 | 1.2 | 0.1 | 9 | 32 | 74% | 59% | 1.20 |
| made, 7.5 stars | 11.2 | 1.9 | 0.2 | 17 | 21 | 67% | 76% | 1.31 |
| made, 8.2 stars | 13.1 | 2.1 | 0.3 | 21 | 12 | 58% | 86% | 1.51 |

Mynarco at 8.2 has 1.43 × the notes, as many as the one the author liked, and 0.2 broken groups.

In "everything", the tech sections come from a tech map woven for the whole song.

## §8 Does it read like a real map?

Checked with a model of how maps go on (the gap and colour of the next note, given the beat and up to 8 notes before), trained on 5,000 hard maps. It gives how surprising each note is, in bits. None of the songs below were in its training.

| | median bits per note |
|---|---|
| all hard maps (499 drawn) | 2.45 (a tenth under 2.1, a tenth over 3.2) |
| the originals of the songs tested | 1.9 |
| v1 on those songs: speed, stamina, tech, gaps | 2.6, 1.9, 3.1, 3.7 |
| v2 on those songs: speed, stamina, gaps | 2.0, 1.3, 1.8 |

v2 picks measures partly for being common, so it was bound to score well. The score says its patterns are ordinary ones, not that the map is fun; only playing it tells. Stamina's 1.3 means its streams are more predictable than a mapper's.

## §9 Hitting the level

**The star rating** is osu!'s own for taiko (the version of 2026-07-06, which osu!stable shows), rewritten in `stars.py` from its source (ppy/osu, MIT): speed, rhythm, colour and reading. Against the ratings in the author's `osu!.db` it's off by less than 0.003 for 90% of 2,998 random maps and by 0.02 at the 99th percentile. The rest are maps with scroll speed tricks.

`force` goes from 0 to `MAX_FORCE` and is searched: it starts at `FIRST_FORCE`, steps by `STARS_PER_FORCE` until the level is between two tries, then goes where a line between them crosses it. Within `CLOSE_ENOUGH` is done. When that ends more than `OFF` away, it's tried once more with another random draw.

| 108 random songs | within 0.2 stars |
|---|---|
| tech at 8.2 | 89 |
| tech at 6.7 | 82 |
| everything at 7.5 | 88 |
| stamina at 7.5 | 19 |
| gaps at 6.7 | 16 |

- Tech misses when the song's only difficulties are very easy (under about 4.5 stars: too few notes to build on) or all harder than the level.
- Stamina and gaps are 1/4 at the song's tempo, so the song decides how hard they can get: a median of 6.6 and 5.3 stars, whatever was asked. Their three levels are often nearly the same map. The dialog says when a level is out of reach.

The same song, kind, level and data give the same map. Making it again while it exists gives a new one, numbered (2), (3), …

## §10 The difficulty

As a practice diff (`practice-diffs.md` §3–4): the backbone's file with new hit objects, `BeatmapID` 0 and the tags `nightmare` and `taiko-replay-analyzer`, imported as an `.osz`.
- **`Version`:** `Nightmare Stamina 6.6`, with the star rating it really has, not the level asked for.
- OD, HP and tempo are the backbone's.
- **Tech's scroll speed:** 1.15 at 160 BPM and slower, down to 1.05 at 260 and faster (`SCROLL`, `SCROLL_BPM`), on a slider multiplier of 1.4. Author's decision (2026-12-20): the original's was "way too low", mostly 1.0 with parts at 0.75–0.9. Until 2026-12-21 that was the whole map's one speed; now it's the main speed of §16. Where the tempo changes, notes keep moving as fast as at the song's main BPM. Volume and kiai stay, and drumrolls are drawn longer or shorter so that they last as long as before.
- **Scroll speed** in the other kinds is the backbone's when it has its own changes between sections (§16), but its changes are moved out of patterns. A mapper puts them between the patterns of their own difficulty; with other notes there, 20–60% of them cut through one, against a median of 6% in ranked maps. `scroll.py`:
  - A pattern (gaps under 0.46 beats) has one speed: the one most of its notes had.
  - That goes for long streams too. They used to change bit by bit over a beat, but stamina maps are nearly all long streams, and the author saw it as changes in the middle of patterns. Mappers hardly ever do it (after 0.4% of the gaps inside patterns at 165 BPM, 6% of those over half a beat).
  - Drumrolls and dendens keep their speed, because their length depends on it. Maps with scroll speed tricks (no speed, or an infinite one) are left alone.
  - Checked on 12 songs, stamina and tech: no change inside a pattern, except at spinners.
- From a non-taiko backbone: `Mode` 1, `SliderMultiplier` 1.4 and no scroll speed changes (they were made for sliders). §16 isn't written for those either.

## §11 What the dialog shows

Per level the star rating, with the one wanted beside it when it's more than `OFF` away. For the chosen one: notes, backbone, longest stream, the speeds in its streams, and the three weak spots it adds most of, with how many the backbone has.

For Speed: the difficulties with streams to choose from (at most 4), the three speeds, and the fastest long streams they've really played. For the others: a slider for the song's speed (§14). With no long streams played enough to tell a limit, the three speeds are called "a bit faster", "faster" and "faster still".

**Copies:** a map with under `COPY` of its notes changed is only its backbone again. The dialog says so, with the reason (the song has no easier difficulty, the level is the backbone's own, or the Songs folder has too few hard maps to learn from), and doesn't save it.

All kinds and levels at the chosen song speed are written in the background, and the dialog stays open after "Make it", so several can be made in a row. A choice that's been made is written again as another version (§9), after all the others. So is one whose map had the same name. The song list and the levels are kept until there are new maps or plays.

osu! deletes an `.osz` once it has imported it, so the next one for the same song waits for that (at most 10 s).

## §12 Thresholds

| Threshold | Value | Notes |
|---|---|---|
| `RATE_MIN_NOTES` | 2000 | notes behind a speed's rate |
| `FASTEST_MIN_NOTES` / `FASTEST_MAX_RATE` | 200 / ⅓ | per 5 ms bin |
| `LONG_SHARE` | 0.75% | of the notes 8 or more into a stream |
| `FULL_CHANGE` | 6 stars | below it, levels rise and fall less with the song's speed (§2) |
| `TOP_SPEED` / `SPEED_STEP` | 1.5x / 0.05 | the song speed slider (§14) |
| `COPY` | 5% | of the notes changed: with less, a map is a copy (§11) |
| `MIN_SPAN` | 0.8 | of the longest difficulty |
| `MIN_SONGS` | 2 | for measures of only 1/4 and slower |
| `MAX_COLOURINGS` | 120 | per rhythm. 400 took half as long again and wasn't better |
| `MAX_RUN` | 4 | notes of one colour; more cost, but aren't ruled out |
| `SILENCE` / `ADD_SILENT` | 1.5 beats / 1.6 | from the nearest note |
| `RECENT` / `AGAIN` | 16 measures / 1.5 | against repeating colours |
| `SHORTLIST` | 40 | one of these is drawn |
| `PLAYS` | 200 | the last plays the levels come from |
| `CLOSE_ENOUGH` / `OFF` | 0.15 / 0.2 stars | §9 |
| `KEPT` / `SAME` | 60 / 2 | rhythms looked at per measure and measures of each; 100 / 3 took half as long again and wasn't better |
| `INTEREST` | 0.55 | at 0.35, 6% of the measures at 8.2 were dull stretches; now 3% |
| `RECOLOUR` | 0.5 | §7: rare colourings made common; the author wants them less common, not gone |
| `THIRDS_INTEREST` | 0.3 | §15: per 1/3 in a measure, up to 3, when weaving odd snaps' tech. 0.25 gave 6% of the gaps in patterns, 0.5 13% |
| `ODD_TARGET` | 12% | §15: of the gaps in patterns, odd snaps, less by the share of groups too fast for the player. The author's examples have 6–15%, Menstrual blood diffs 6–26% |
| `WOBBLE` / `RAMP` / `ACCENT` | 0.03 / 25% / 11% | §16 |

The weights in §6 were set by measuring 16 of the author's songs: bits per note (§8), the level, the weak spots, and the share of each snapping.

## §13 What it doesn't do

- It doesn't listen to the song (§5).
- Outside tech it doesn't plan beyond a measure, apart from repeating what the song repeats.
- No mods or scroll speed tricks of its own (Null has 4,741 scroll speed changes). §16's changes are a mapper's ordinary ones.
- No map for a song that isn't in the Songs folder.

## §14 Speed

Author's decision (2026-12-20): Speed should **test the player's top speed**, so it's the song's own difficulty at three higher speeds, with nothing rewritten. The bursts v2 wrote are gone, from "everything" too.

**Their limit** is the fastest they've really played long streams (§6's *fastest*, 8 notes in and later; the middle of its 5 ms bin). The tests (`TESTS`) are at 80, 90 and 100% of it. The author's is 37.5 ms, 1/4 at 400 BPM:

| 1/4 at | 207 | 240 | 286 | 316 | 353 | 400 |
|---|---|---|---|---|---|---|
| their non-300s 8 notes into a stream and later | 10% | 9% | 11% | 15% | 18% | 32% |

So 320 is where it starts to get worse, 360 is near the fastest rate edits they play (93–95%), and at 400 a third of the notes aren't 300s.

- **The map's speed** is the gap in its streams that the fastest fifth (`TEST_FASTEST`) of them has, so a map of 1/6 streams is sped up less than its BPM says.
- A song that's nearly there already is still sped up: each test is at least 5% (`FASTER`) faster than the one before, the first than the song.
- **Which difficulty:** any with at least `TEST_STREAMS` (10%) of its notes in streams. It starts on the hardest whose slowest test isn't over the player's highest level at that speed (§2); the player can pick another.
- **With the other kinds** the speed is a slider (author, 2026-12-23; it was the same three speeds): from the song's own to where its 1/4s are at the player's limit, or 1.5x (`TOP_SPEED`) if that's more, in steps of 0.05x. Marks show where 80, 90 and 100% of the limit are. Nothing is written while it's held; letting go stops what was being written for the old speed, and what's finished is kept. The map is written for the faster song as for any other. On 12 songs tech and gaps mostly get the stars wanted; stamina at 360–400 BPM is over them when the song has only a hard difficulty.

**The file** (`speedup.py`): all times divided by the rate, in whole ms. OD, HP and scroll speed settings stay, so notes scroll faster with the BPM, as with DT: a 1.4 map ends up at 560 (BPM × multiplier) at 400 BPM, and the author's plays at 380–460 BPM have a median of 546. Videos and storyboards in the file go, as they'd be out of time.

**The song** goes in the `.osz` as `<name> 1.45x.mp3`, with its pitch kept (as three quarters of the author's osu!trainer songs have it). ffmpeg makes it, with its `rubberband` filter: without ffmpeg there are no sped-up maps, and everything else works (on Windows the app offers to download it, docs/app.md §7). Against plain resampling (8 songs, 1.05–2.2×), where the beats end up:

| filter | late by |
|---|---|
| `atempo` | 0–14 ms, depending on the rate |
| `rubberband` | 2–12 ms |
| `rubberband`, short window (used) | 2–5 ms |

**`Version`:** `Nightmare Speed 1.45x (319 BPM) Moonlight`; the other kinds get the BPM too, `Nightmare Tech 9.1 (320 BPM)`.

## §15 Odd snaps

Author's request (2026-12-20): a kind of "bullshit snappings", where nothing's off the table unless it's unplayably fast, with nerfed colouring. Their answers:
- **Rhythm:** any snapping, and gaps that line up with none (off the grid was dropped on 2026-12-21, below).
- **Colours:** simple patterns, like DDK, KKD and DDKK. Nothing tricky, and their weak patterns aren't looked for.
- **Speed:** no gap faster than their fastest (§6), "but doubles & triples can be faster than i can play actual patterns at that speed". The author's fastest double is 20 ms, triple 30 ms, long stream 35 ms.

**What mappers do** (24,916 taiko difficulties of 300 notes or more in the author's Songs folder): 1/4, 1/2 and 1/1 are 85% of the gaps; 1/6, 1/8 and 1/3 9%; everything else 2.6%, and half of that lines up with no snapping. A few maps are made of the rest: 1/5 and 2/5 (Shirayama Hime no Kami), 1/5, 2/5, 1/10 and 3/10 (Asteroid Field of DECAPLETS, *Belt of Polyrhythms*), 1/9 and 2/9 (Decoy, Op.3), 2/7 and 3/14 (PURE SILVER), off the grid (summersick, A Fool Moon Night). How many notes a group of each has:

| snap | 2 notes | 3 | 4 | 5 | 6 | 7+ |
|---|---|---|---|---|---|---|
| 1/5 | 33% | 19 | 12 | 3 | 26 | 7 |
| 1/7 | 35 | 27 | 14 | 10 | 3 | 11 |
| 1/9 | 25 | 19 | 41 | 6 | 3 | 6 |
| 1/10 | 75 | 10 | 3 | 1 | 11 | 1 |
| 1/12 | 68 | 9 | 18 | 1 | 0 | 3 |
| 1/16 | 87 | 8 | 1 | 2 | 0 | 1 |
| 2/5, 2/7, 2/9 | 56–69 | 12–15 | 5–21 | 4–7 | 0–6 | 3–8 |

The 1st percentile of a double's gap is 18 ms, of a triple's 37 ms.

**v1 (2026-12-20)** wrote each measure as groups and rests drawn at random. The author found it "way too far from real maps": nothing repeated, nothing led anywhere, and the difficulty jumped from one measure to the next (local stars, §7, of neighbouring busy measures: a median of 0.66 apart, against 0.47 in hard maps and 0.42 in tech). **v2 (2026-12-21, morning)** was tech whose groups were snapped again: a third of them off any snapping, half to an odd snap. It played better but still wasn't it.

**What the author wants** (2026-12-21), by example: their own "Nightmare Tech 95%" of Mynarco Addiction and "Nightmare Tech 96% 2" of Shinsekai (made by an early tech, before levels were star ratings), and every "Menstrual blood" difficulty; good mappers for it are syaron105, aHTaoN and KawaiiBass. Their answers: the odd parts are **placed by rule** on a tech map; **nothing off the grid**; scroll speed as tech's (§16), not the gimmick SV some Menstrual blood diffs have.

**What those maps are:**

| | 1/4 | 1/6 | 1/8 | odd snaps (gaps in patterns on neither the 1/8 nor the 1/6 grid) | off any snapping |
|---|---|---|---|---|---|
| the author's two examples | 43–49% | 24–27% | 7–15% | 6–15% | 0–2% |
| Menstrual blood diffs (10 that are tech) | 20–52% | 16–35% | 7–26% | 6–26%, median 16% | 0–3% |

The odd snaps aren't anywhere: in 74 hard maps of the three mappers with at least 5% odd gaps, a group of one odd gap starts on the grid (a 1/8 or 1/6 tick) and the note after it is back on the grid. The note before it is further away. Its colours are simple, and a double is mostly one colour. 20 kinds of group (a span, a gap and a number of notes, each with its colourings) make up 86% of them (`GROUPS`), by the time from the group's first note to the note back on the grid:

| from first note to the grid | what's in it, most common first |
|---|---|
| 1/4 (46%) | 1/16 double (DD 255‰, DK 41), 1/12 double (DD 139, DK 41) |
| 1/2 (24%) | 1/12 double, 1/16 double, 3/16 triple (DKD, DDK), 1/12 quad (DDKK, DDDK, DDDD), 1/12 triple, 1/5 and 1/7 doubles |
| 1/3 (11%) | 1/12 double and triple, 1/9 double, 2/9 double |
| 3/8 (5%) | 1/12 quad (DDDK, DKKD), 1/16 double |
| 2/3, 5/8 | 5/12 double, 3/16 triple |
| a beat | 1/12 double, 3/16 quintuple, 1/5 quintuple landing on the next beat |

**More 1/3** (the author, 2026-12-21, after playing it: "REALLY fun to play. incorporate more 1/3 in to them & i think it might be perfect"). The maps had a median of 4% 1/3 in their gaps in patterns, all from tech; their Shinsekai example has 7–9%, Unsan-musho 15%. In the 74 maps, 1/3 is mostly inside 1/6 patterns (a 1/6 before it 45% of the time, after it 51%).

First try: 1/3 set in by rule like the odd groups, to 10%. The author: "now the patterns just feel random. the earlier version had that better". An odd group adds notes to a rhythm that stays; a 1/3 moves notes, so it broke 1/4 runs and the whole 1/6 groups tech took from real maps, differently in every measure. Then: **real bars with 1/3 are preferred in the weave** (§7): each 1/3 in a measure, up to 3, adds `THIRDS_INTEREST` to its interest. 5.9% of the tech bars have 1/3, so there are plenty, and they come with the measures around them and repeat where the song does. Tech itself is woven as before.

Weaving alone can't make it: only 1.5% of the tech bars (§7) at a tempo have odd snaps, and preferring them got 2% of the gaps.

**Writing it** (`snaps.py`):
- The map is tech (§7, §9's force and level), woven with more 1/3 (above). Then odd groups are set into it until `ODD_TARGET` of its gaps in patterns are odd snaps, less by the share of `GROUPS` (by how often they're written) that are too fast for the player at the song's main tempo (the speed rule below). Real odd maps are slow: of the three mappers' hard maps, half of those under 170 BPM have at least 8% odd gaps; at 200–230 BPM 7 of 49 have 5%, from 260 none of 235. For the author everything fits up to 165 BPM, 89% to 185 (1/12 triples and quads are too fast), 50% to 250 (the 1/16 double too) and 9% from there.
  - A kind is drawn from the table by how often the mappers write it, then a place for it: a note on the grid, with a note on the grid as far after it as the kind needs. Every object between them is a note, and none is on a beat; they make way for the group. Its first note and the note after it stay. A kind with no place left isn't drawn again.
  - The note before the group is further from its first note than the group's gap, so it reads as a group. Groups don't overlap, but one can start where the last one landed.
  - **Speed:** the group's gap is no faster than the player's fastest for a run of its own notes (§6; with the note it lands on when that's one more gap of the same). The author: "doubles & triples can be faster than i can play actual patterns at that speed". v2 counted the notes before it in its run too, which ruled out the flams in a 1/4 stream that their examples are full of (1/16 at 181 BPM is 21 ms).
  - **Colours:** one of the kind's colourings, by how often, the first note's colour kept (mirrored if needed). Big notes at the start of a group become small.
- **Scroll speed:** as tech (§16).
- **Level:** §9's search over tech's force. The new notes make a map harder than its tech was, and the search takes that into account.
- **The dialog** shows the share of gaps in patterns that are odd snaps, and the most common ones.

**Checked** (2026-12-21, the author's weak spots): 36 songs at 130–300 BPM, three levels each (105 maps). 94 are within 0.2 stars of the level (tech: 91); the rest can't get easier or harder on their backbone. Odd snaps in the gaps in patterns, medians: 12.1% under 170 BPM, 6.1% at 170–230, 3.7% at 230–270, 1.3% above. Most common overall: 1/12, 3/16, 1/16, then 1/5 and 5/12. Neighbouring busy measures are a median of 0.51 local stars apart (v2 0.54, tech 0.43, hard maps 0.47), and no scroll speed changes inside a pattern. Mynarco at 8.2: 10.7%, with 1/16 flams on the beat, 1/12 doubles back to the 1/6 and 3/16 triples, as in the author's example. With 1/3 preferred in the weave (same day): 1/3 is a median of 7.1% of the gaps in patterns (p10 2.7%, p90 17.5%; was 4%), the odd snaps as above, 93 within 0.2 stars, 0.51 local stars between neighbouring busy measures.

## §16 Scroll speed like mappers'

Author's request (2026-12-21): "figure out how sv works & make that a thing too", tech too: "tech maps can also follow the normal mapping sv, speedups slowdowns". Their answers: like mappers do, slower in calm parts and faster in intense parts and kiai, always between patterns; build-ups step at pattern starts; stamina, gaps and everything keep the song's own when the backbone has it.

**What mappers do** (13,083 ranked taiko difficulties of 300 notes or more in the author's Songs folder; 7% have scroll tricks, ×3 off their main speed, and are left out):
- 66% change the speed, and 92% of those at 5.5 stars or more. By changes a minute: none 34%, under 6 26%, 6–20 22%, more 18% (those change inside a third of their measures, in waves that start each phrase faster). The harder the map, the more.
- **Sections:** stretches of one speed last 4–15 measures (median 8). Changes between them are on a measure line 62% of the time (an 8-measure line 27%), and after a gap of half a beat or more 95%.
- **Kiai is faster.** Outside kiai (2,467 maps of 5.5 stars or more with kiai), a measure goes at a share of the kiai's speed that depends on how many notes it has, of the busiest tenth's:

| notes | under 40% | 40–60% | 60–80% | 80% and over |
|---|---|---|---|---|
| speed, of the kiai's | 0.82 | 0.87 | 0.91 | 0.95 |

- **Into a kiai** (7,503 of them): a step up 43%, a rise over the last 4 measures 18%, the same speed 26%, slower 13%. 11% have a fast accent on the measure before (median ×1.22 over both neighbours). After a kiai, half slow down and 37% stay.
- The main speed is 1.0 (on a slider multiplier of 1.4) at every tempo up to 270 BPM, 0.9 above.

**Writing it** (`scroll.mapped_scroll`):
- **The main speed** is that of the busy parts outside kiai: tech's for tech and odd snaps (§10); the backbone's own for the others.
- **Sections** start at each kiai's start and end, and at 4-measure lines (counted from there) where the next 4 measures of the map written have another of three amounts of notes, of its busiest tenth's: under 40%, 40–75%, more. Their speeds, of the main speed: kiai ×1.05, busy ×1, middle ×0.93, calm ×0.87, each times e^N(0, `WOBBLE`) once for the map (mappers give every kiai the same speed: the median difference is 0) and rounded to 0.05 on the multiplier 1.4, as mappers' are; a calmer kind is never faster. A section as fast as the one before is part of it.
- **Into a kiai** after at least 4 measures without: a **build-up** `RAMP` (25%) of the time, where each pattern of the last 2–4 measures is a step nearer the kiai's speed; an **accent** `ACCENT` (11%), where the last pattern starting in the measure before is 1.1–1.35 × the kiai's speed. The kiai's own speed starts with its first pattern.
- **Only where a pattern begins** (§10's patterns: gaps under 0.46 beats). A pattern goes at the speed of its first note. Where the tempo changes, notes keep moving as fast as at the main BPM. Volume and kiai lines stay, as their own timing points.
- **Stamina, gaps and everything** keep the backbone's speed changes (moved out of patterns, §10) when at least 5% of its notes (`OWN_SHARE`) move at another speed than most of them (2% or more off), or it has scroll tricks. Otherwise they're written as above, around the speed most of its notes have. Speed (§14) keeps the song's own as it was.
- From a non-taiko backbone there's none (§10).
- The star rating's reading skill sees scroll speed, so §9's search is done with it.

**Checked** (2026-12-21, the same 36 songs, three levels): no speed change inside a pattern in tech and odd snaps (210 maps). A median of 5–6 changes a minute (p10 2, p90 9), 4–5 speeds, the fastest ×1.21 the slowest; 57% of the notes at the most common speed. Tech still hits the level as before (91 of 105 within 0.2 stars). Stamina, gaps and everything keep their backbone's in most songs; where it has scroll tricks, those are left alone as before (§10), with a few changes inside patterns.

## §17 Other players

Checked on 2026-12-23, because everything until then was tried with the author's data only: 13 other players (85–104 replays each, 7–10.7 stars), beginners made of the author's plays from 2019 (5–60 replays, 1–6 stars), and Songs folders of 0, 20, 40 (easy only) and 100 songs. 5 songs of 140–256 BPM, all kinds.

**The fastest they play** (§6) went wrong for all but the author. It went down from 110 ms and stopped at the first bin with too few notes. The author's 6.9M notes leave no such bin, but 90 replays only have the speeds of their songs. What it said, against the fastest they really keep up (8 even gaps in a row; 200 notes, at most a third not 300s):

| | keeps up | said before | now |
|---|---|---|---|
| Eriha | 45 ms | 85 | 35 |
| GamersDecision | 50 | 100 | 35 |
| BCM | 50 | 105 (and 105 for a double) | 50 |
| 351 | 40 | 75 | 35 |
| a 10.7-star player | 30 | 20 | 25 |
| the author | 45 (last 400 plays) | 35 | 35 |

It's still faster than what they keep up, by 0–15 ms, and by 10 for the author, whose tests (§14) were set with it. Tech for the first four of the players tried was 0.1–3.2 stars too easy (medians; one map came out as the unchanged original); now it's within 0.1. The author's maps are the same as before (30 compared).

- **Stamina and gaps** stay 1–5 stars under the level for players of 8 stars and more: they're 1/4 at the song's tempo (§9). The slider is the way out.
- **Beginners:** most songs have no difficulty as easy as their level, and then there's nothing to write.
- **Small Songs folders:** 100 songs are enough for maps like those from all of the author's. With 20, faster songs get copies; with none or only easy ones, everything is a copy.
