# CLAUDE.md

Context for Claude Code sessions on this repo. Read this first, every session.

## What this project is

`taiko-replay-analyzer` — a pygame-based desktop app for analyzing osu!Taiko `.osr` replays. Parses replays + beatmaps, computes hit accuracy / UR / playstyle / pattern stats, and visualizes everything in a real-time replay viewer with a per-player profile system.

Single-developer hobby project, used by other players too: an installer on Windows, from source on Linux (`docs/app.md`). Python 3.11+, pygame 2.x, no other runtime deps.

## Current state

The codebase is mid-rewrite. Replay parsing, beatmap parsing and UR computation are correct as far as we know. Hit judging (windows and note matching, spec §2.1) was rewritten on 2026-10-19 to osu!stable's rules. It reproduces the game's own 300/100/miss counts for 971 of 988 corpus replays (`pytest -m corpus` checks ≥97%). Check any judging change against that. Replays recorded by osu!lazer follow two extra rules (spec §2.1 item 6, added 2026-10-21); all 7 lazer replays on hand match. The **playstyle detection and pattern analysis are being rewritten from scratch** because the original implementation was assembled by trial-and-error threshold tuning and produces unreliable classifications.

A formal spec for the rewrite exists at `docs/playstyle-detection.md`. **Read it before doing anything in `analyzer.py` or pattern-related code.** Every change to playstyle / pattern code must trace back to a section of the spec.

## Direction

**From 2026-12-23: an app normal people can run** (`docs/app.md`, v1 done 2026-12-23): a Windows installer, a first launch that takes the player's own replays from osu!, and comparison numbers that come with the app. All of the author's practice tools stay in it and have to work on anyone's computer: no paths, names or folders of the author's in the code.

The practice tools (from 2026-12-04), roughly in order:

1. **Practice diffs** (`docs/practice-diffs.md`): one button turns a problem part (±15 s of context) into a new difficulty in the map's folder. Done in v1.
2. **Workspace 15 desk** (v1 done 2026-12-04): the app lives on Hyprland workspace 15 (Super+AltGr+5), like the author's Quickshell desks on 9 and 11–14 (`~/.config/quickshell/dashboard`, `widgets/Desk.qml`). A desk shows the analysis from a JSON CLI in this repo, and the pygame viewer opens on workspace 15 over it to watch replays.
3. **Why it went wrong** (`docs/deep-analysis.md`, v1 done 2026-12-18): the viewer's Deep tab explains each mistake by likely cause, with advice, and compares the two hands; the profile's Deep tab adds it up over all plays and lists the places they keep missing. The author's main question is whether their other hand is weaker.
4. **Nightmare maps** (`docs/nightmare-maps.md`, v2 done 2026-12-20): from the profile screen, pick a song and a kind (stamina, tech, gaps, everything) and get a new difficulty written from the player's weak spots, at a chosen star rating taken from their own last plays. v1 made up its own patterns and didn't play well; v2 puts together measures real mappers wrote (a study of the author's whole Songs folder, spec §5); its tech maps follow whole passages of real tech maps (§7). The speed kind is the song itself sped up to the player's limit, and the others can be written for the sped-up song too, at any speed on a slider (§14; needs ffmpeg). Checked with 13 other players, beginners and small Songs folders on 2026-12-23 (§17): test changes with their data too, not only the author's. Odd snaps (§15) is a tech map with 1/12, 1/16, 3/16, 1/5… groups set in where the mappers of the hardest tech maps put them (from the author's examples, 2026-12-21). Scroll speed changes as a mapper's do (§16, 2026-12-21).
5. **Problem/pattern profile → map scan:** find a player's likely problem parts in a map they haven't played, and make practice diffs from them.

Still true:
- **Not restructuring the file layout.** Modules stay flat in the repo root.
- **Spec first.** New analysis gets a spec section before code, and spec gaps go to the author.
- **No unrelated UI redesign.**

## Repo layout (current, flat)

```
main.py              # CLI tools; with no tool option starts the app
version.py           # the version; a release's tag must match it
app.py               # the app: window, top bar menus, dialogs, background jobs, start page
compare_view.py      # two plays of one map side by side
osu_install.py       # where osu! is and who is signed in — docs/app.md §3
osu_replays.py       # the replays osu! keeps of every score, and new ones — docs/app.md §4
osr_parser.py        # .osr binary parser (correct, leave alone)
osr_header.py        # .osr header only (fast); separate because osr_parser.py's source keys the summary cache
osu_parser.py        # .osu beatmap parser + hit windows (spec §2.1)
analyzer.py          # hit judging (spec §2.1); old playstyle/problem analysis (BEING REPLACED)
pattern_reader.py    # pattern layer — spec §3 (new)
classifier.py        # classification layer — spec §4 (new)
problems.py          # problem detection — spec §5 (new)
pattern_stats.py     # pattern weakness — spec §8.1 (new)
presses.py           # which key press was meant for which note — docs/deep-analysis.md §2
hands.py             # left hand vs right hand — docs/deep-analysis.md §5
explain.py           # deep analysis: causes of mistakes, in words — docs/deep-analysis.md
deep_view.py         # the viewer's Deep tab
deep_stats.py        # the deep analysis over all plays — docs/deep-analysis.md §9
profile_deep.py      # the profile's Deep tab
pattern_view.py      # the viewer's Pattern Analysis tab, and what it shares with the profile's
profile_patterns.py  # the profile's Patterns tab
practice.py          # practice diffs — docs/practice-diffs.md
mapping.py           # how mappers write: every measure of the Songs folder's hard maps — docs/nightmare-maps.md §5
stars.py             # osu!'s star rating for taiko — docs/nightmare-maps.md §9
scroll.py            # scroll speed: changes kept out of patterns, and made as mappers do — docs/nightmare-maps.md §10, §16
passages.py          # tech maps: passages of real ones, woven to fit a song — docs/nightmare-maps.md §7
ffmpeg.py            # finds ffmpeg, or downloads it on Windows — docs/app.md §7
speedup.py           # a chart and its song at a higher speed (ffmpeg) — docs/nightmare-maps.md §14
snaps.py             # odd snaps: tech with odd groups set in as hard tech mappers do — docs/nightmare-maps.md §15
nightmare.py         # nightmare maps: a song's difficulty written from weak spots — docs/nightmare-maps.md
                     #   (its Weakness class predicts a player's accuracy on any chart)
desk.py              # JSON for the workspace-15 Quickshell desk (~/.config/quickshell/dashboard/replay/)
profile.py           # profiles (SQLite), stored playstyle data, per-replay summary cache
                     #   (note: shadows stdlib `profile`)
profile_viewer.py    # profile UI
viewer.py            # replay viewer UI
audio.py             # song playback at any speed (pitch follows speed)
skin.py              # skin asset loading
ui_common.py         # shared font/color constants
config.py            # config.txt key=value reader
examples.py          # makes examples.json.gz, the numbers of the players everyone is compared with — docs/app.md §5
                     #   (run it after any change to the analysis)
mass_add.py          # batch helpers: one scan of the beatmap folders, many replays read at once
windows/             # the installer: build.py, PyInstaller and Inno Setup — docs/app.md §8
.github/workflows/   # release.yml: a v1.2.3 tag becomes a draft release with the installer
run.bat              # running from source on Windows
skin/                # default skin assets
docs/                # specs, the user manual, the README's pictures
tests/               # unit tests + fixtures; `pytest -m corpus` validates the classifier
                     #   against `player profile replays/` (local only, needs Songs folder)
```

## Conventions

- Python 3.11+. Use modern syntax: `X | None`, `list[int]`, etc.
- Type hints on public functions and dataclasses. Internal helpers can skip them when obvious.
- `dataclass` for data containers. `@dataclass(frozen=True)` for immutable records.
- No external deps beyond pygame for runtime. Test deps (pytest) are fine.
- Code must run on both pygame 2.x and pygame-ce. `requirements.txt`, `run.bat` and the installer use pygame-ce, because pygame 2.6.1 has no Windows wheels past Python 3.13. Verified on Windows Python 3.15 under Wine, 2026-10-19.
- Avoid local imports inside function bodies — they usually mean a module structure problem. If you hit a circular import, surface it for discussion rather than papering over it.
- Format with whatever; don't bikeshed.

## How to work in this repo

**Before writing code:** read the relevant spec section. If the spec is silent or ambiguous on what you're building, **stop and ask** — don't guess. Spec gaps are decisions that need a human, not problems to solve creatively.

**Tests first when possible.** New computational code lands with unit tests against fixtures. Pure functions that don't touch pygame should be testable without pygame.

**Small commits.** One logical change per commit. Keep them reviewable.

**Don't add config flags or modes "in case we need them later."** YAGNI hard.

**Match existing style.** When editing a file, look at how similar things are done elsewhere first.

## Domain notes (important for playstyle work)

- **Layout** = KDDK only. This is a personal tool; DDKK/KKDD are out of scope. The .osr key bits are game actions (M1/K1 = Don, M2/K2 = Kat), which match physical positions M2/M1/K1/K2 left-to-right only under KDDK.
- **Hand** = which physical hand pressed a key. M2+M1 = left, K1+K2 = right.
- **Finger** = the specific key pressed (one of M2/M1/K1/K2). Distinct from hand.
- **Snapping** = the beat subdivision a note lands on (1/2, 1/4, 1/6, etc.). Informational only.
- **Real gap** = chart gap ÷ mod rate (DT/NC 1.5, HT 0.75).
- **Stream link** = two consecutive notes at stream speed: real gap ≤ 85ms always, > 110ms never, in between only if snapped 1/3 or finer. See spec §3.2.
- **Density bucket** = from stream links: fast (linked, gap < 50ms), main (linked), slow (unlinked).
- **Stream** = a maximal run of linked notes. Minimum length 3 notes.

## The spec is the source of truth

If the spec at `docs/playstyle-detection.md` and the existing code disagree, **the spec wins** and the code is wrong. If the spec is unclear, ask the human — don't pick an interpretation.
