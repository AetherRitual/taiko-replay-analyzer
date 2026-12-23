# Practice Difficulties — Specification

> **Status:** v1 (2026-12-04). One button turns a problem part of a replay into a new
> difficulty of the same map, ready to play in osu!stable.

## §1 Purpose

A problem found in a replay (an issue in the viewer's Issues tab) is a part of a map worth practising. A **practice diff** is a copy of that map's difficulty that keeps only that part, with context around it, imported into the map's folder so osu! lists it in the same beatmap set.

## §2 The part

- **Problem part:** the issue's `start_ms`–`end_ms`, in map time.
- **Context:** `CONTEXT_S` seconds before and after it, in real time (what the player experiences). In map time that is `CONTEXT_S × 1000 × mod rate` ms (DT/NC 1.5, HT 0.75).
- **Window:** problem part + context on each side, clamped to the map.
- Issues spanning the whole replay (`off_style`) have no part and get no practice diff.

## §3 The difficulty

A practice diff is the original `.osu` file with only these changes:

1. **Hit objects:** only those whose start time is inside the window. A drumroll or denden that starts before the window is dropped, even if it reaches into it.
2. **Break periods** (`[Events]`): only those fully inside the window.
3. **`Version`:** the original's, plus ` (practice m:ss-m:ss)` with the problem part's start and end (` (practice m:ss)` when both fall in the same second).
4. **`BeatmapID`:** 0, so osu! treats it as a local, unsubmitted difficulty.
5. **`Tags`:** `practice` and `taiko-replay-analyzer` are added (since 2026-12-20; the second is on everything this app makes, nightmare maps too, and on nothing else). Searching either in song select finds them.

Everything else stays byte for byte: audio file, timing points (all of them, including those before the window), SV, kiai, colours, storyboard. The song plays from its start; osu! offers Skip up to shortly before the first note.

**Mods** are not baked in. A part from a DT replay is played with DT, and the confirmation says so.

## §4 Getting it into osu!stable

osu!stable doesn't notice a new `.osu` in a map folder it already knows: at startup it only compares the number of entries directly in `Songs`, and otherwise only a full rescan (F5) finds it. What it does pick up is an `.osz`. So the diff is packed as one:

- **The archive:** `Songs/<map folder>.osz`, holding just the new `.osu`. osu! unpacks it into the existing folder of that name, keeps what's there, and deletes the archive.
- **osu! running:** the archive is opened in it (`osu-wine --osuhandler`). osu! imports it at once and goes to the map, from the menu or song select.
- **osu! closed:** the archive waits in `Songs`; osu! imports it when it next starts or opens song select. More diffs of the same map made meanwhile are added to the same archive.
- **Folder names with dots:** osu! drops the dots when it unpacks, so the diff would land in a new folder without a song. Its archive therefore also holds the song and the background.
- **File name:** `Artist - Title (Creator) [Version].osu`, the name osu! itself uses, with the characters Windows doesn't allow removed, and the part before `[Version]` cut so folder + file stay within 230 characters (Windows' path limit).
- The same part made twice gives the same file.
- Only maps in an osu!stable `Songs` folder can get practice diffs, not lazer's hash store.

Verified 2026-12-18 against osu!stable b20261118.1 in an isolated copy.

## §5 Thresholds

| Threshold | Value | Notes |
|---|---|---|
| `CONTEXT_S` | 15 | seconds of context each side, real time (author's choice) |

## §6 What it doesn't do

- No rate changes, audio edits or looping (the original song is used).
- No practice diffs for parts that weren't found as issues in a replay. Parts found in a map the player hasn't played, from their problem profile, are a later step.
