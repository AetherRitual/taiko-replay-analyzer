# Manual

Getting started is in the [README](../README.md).

## The menus

| Menu | What's in it |
|---|---|
| **Replay** | Open a replay (`Ctrl+O`), find a replay of this profile (`Ctrl+F`), check for new replays (`Ctrl+N`), back to the replay or the profile, compare with another play of this map, remove this replay from the profile, quit (`Ctrl+Q`) |
| **Profiles** | Switch profile (`Ctrl+P`), new profile, add another username to this profile, rebuild playstyle and pattern data, delete this profile |
| **Tools** | Get my replays from osu! (`Ctrl+G`), add a folder of replays (`Ctrl+I`), beatmap folders, open the folder of my replays |
| **Help** | Keyboard shortcuts (`F1`), the website, about |

Long jobs show their progress; **Hide** keeps them running in the background (shown at the top right) while you keep using the app.

## Replays

- **Get my replays from osu!** takes every osu!taiko replay osu! keeps on this computer. osu! keeps one of every score you set, also the ones you never saved. The app makes its own copies and changes nothing in osu!'s folders. Run it again any time: it only adds what's new.
- **New replays:** while the app is open it looks for new plays. When there are some, the button at the top right turns into **↓ new replays**: add them all, open the newest, or ignore them.
- **One replay:** drag a `.osr` file onto the window, use **Replay → Open replay…**, or (Windows) right-click the file → **Open in Taiko Replay Analyzer**.
- **Someone else's:** drag a folder of replays onto the window, or **Tools → Add a folder of replays…**.
- A replay is saved to its player's profile. For a player without one, the app asks: create a profile, add it to an existing profile (e.g. your old username), or just view it.
- A replay can only be used when its map is in your osu!.

**Beatmaps** come from osu!stable's `Songs` folder, osu!lazer's `files` folder, or both. The app finds them itself; **Tools → Beatmap folders…** changes them. Maps that are only in lazer play without music: lazer stores songs under names only it can match to a map.

## Profiles

Profiles, settings and the copies of your replays are kept outside the app, so updating or uninstalling never touches them:

- **Windows:** `%APPDATA%\taiko-replay-analyzer`
- **Linux:** `~/.local/share/taiko-replay-analyzer`

**Playstyle and pattern data** is worked out from all of a profile's replays. Adding replays keeps it current. **Profiles → Rebuild playstyle and pattern data** asks from which date on to use your replays (e.g. `2022`) and remembers it. The more replays the better: some checks need at least 20.

The Patterns, Playstyle and Deep tabs compare you with 11 other players, whose numbers come with the app.

## Controls

**Replay viewer**
- `Space` — play / pause
- `←` `→` — seek 5 s; `Shift` + `←` `→` — seek 30 s; `Home` / `End` — start / end
- Mouse wheel — glide through the song (down = forward). Over the Issues tab's list it scrolls the list
- `,` `.` — playback speed. The music speeds up and pitches up with it, like Nightcore. For a DT/NC replay, 1.50× is real time
- `[` `]` — note scroll speed
- **Issues** tab (or `I`): everything worth a look in this replay (miss and 100 clusters, UR spikes, alternation breaks, off-style play, timing drift).
  - Chips at the top filter by kind. Minor alternation breaks, which cost no accuracy, are listed under Alt breaks.
  - `↑` `↓` select an issue and `Enter` jumps there, or click one. **Play from there** starts playback; **↔ Loop this part** repeats it.
  - The detail card shows the notes in that part with their judgement and hand, its accuracy, UR, timing and speed against the whole replay, and what happened. Examples: what the keys did at each miss; whether the 100s were early or late; for an alternation break, how often you normally alternate at that speed.
  - The side panel lists the counts per kind; click one to open it in the tab
- Click or drag the timeline (along the bottom, on every tab) to seek; drag the **Music** and **Hits** sliders for the song and hitsound volume (kept for next time, like the note scroll speed)
- `L` — loop a part: press at the start, again at the end, and the playback repeats that part; once more stops it. The Issues tab's **↔ Loop this part** loops an issue
- **Accuracy by section** (right panel): accuracy for each eighth of the map, scaled to the map's own range. Click a bar to jump there; the outlined bar is where you are. Your UR is green when it beats your usual UR
- Click **Data** / **Pattern Analysis** / **Key Overlay** to switch tabs. **Key Overlay** shows how long each key (K D D K) is held. A bar grows while a key is down, then scrolls up with its hold time in ms, like an osu! key overlay. A bar outlined in yellow hit a 100; a greyed bar hit no note; a red × is a missed note. Beside it: your combo, accuracy, 300/100/miss counts, keys per second, UR and average offset so far, the hands of the last notes, the latest judgements with their key and offset, and each key's median hold time
- Above each note: its hit offset in ms (lavender = early 300, orange = late 300, yellow = 100, red = miss). Below it: the hand that hit it. An orange bracket under two notes marks a roll (same hand on a colour change); a pink ring marks an alternation break (same hand where you normally alternate)
- The hit error bar shows each hit as a tick when its note is hit, fading out over 3 seconds (red dot = miss). The gold line is the replay's average offset
- Each hit plays a hitsound: red notes `hitsound/taiko-normal-hitnormal.wav`, blue notes `taiko-normal-hitclap.wav`. Replace them with your own skin's. Hitsounds keep their pitch at any speed
- `P` — open this player's profile; `Esc` — back to the profile (or the start page); `Q` — quit

**Profile viewer**
- `Tab` or click — switch tabs (Overview / Patterns / Playstyle / Deep / Progress / Search)
- **Overview**: your recent accuracy and UR against your all-time median, comfort by BPM (hover a bar for its numbers; faded bars have little data), monthly accuracy and UR trends (hover for a month), mods, and your most and least comfortable BPMs. Click a recent replay to open it
- Mouse wheel or `↑` `↓` — scroll the replay list
- Click a replay or press `Enter` — open it
- **Search** tab (or `Ctrl+F` / `/` from anywhere): your replay list, with a summary of what matches (count, median accuracy and UR, full combos)
  - Type words from the map title or date, e.g. `camellia` or `2026-03`
  - Mods match only mods: `hd`, `dt` (also finds NC), `nm`, …
  - Numbers: `acc>99`, `ur<100`, `miss=0`, `combo>=1000`, `100<10`
  - `fc` = full combo, `off` = off-style replays; combine freely, e.g. `camellia dt acc>98`
  - Click a chip under the box to add or remove its filter; click a column heading to sort by it, again to reverse
  - `↑` `↓` (`PgUp` `PgDn` `Home` `End`) select, `Enter` opens, `Esc` clears, then leaves the search box
  - `Delete` — remove the selected replay from the profile (asks first; the file stays)
  - A map you played more than once has a **compare** link: two plays side by side, note by note (where each hit better, accuracy per section, timing, playstyle). Click the difference strip to watch that moment
- **Deep** tab: why you miss over all your plays, what to work on, your two hands compared, and the places you keep missing (click one to see the latest miss). The viewer's **Deep** tab (or `D`) explains the mistakes of one replay
- **Progress** tab: your playstyle metrics and weak spots per half-year, to see what changed
- `B` — build playstyle and pattern data (Patterns / Playstyle / Progress tab)
- `Esc` — back to the replay you came from

---

## Skin

The `skin/` folder holds the note, roll and judgement images. These are standard osu! taiko skin files, so you can replace them with your own skin's. Missing images fall back to plain shapes.

---

## Command line

Everything is in the app. These options are for scripts, when running from source: `python3 main.py <options>` (Windows: `run.bat <options>`).

| Command | What it does |
|---|---|
| *(nothing)* | Open the app, at the profile you used last |
| `replay.osr` | Open the app with this replay |
| `--songs <path>` | Use this beatmap folder (stable `Songs` or lazer `files`) for this run |
| `--portable` | Open replays without their beatmaps: playstyle from key presses only |
| `--profile ["Name"]` | Open the app at this profile |
| `--mass-add` | Open the app at *Add a folder of replays* |
| `--create-profile "Name" [--aliases "A,B"]` | Create a profile; aliases are other usernames of the same player |
| `--delete-profile "Name"` | Delete a profile |
| `--save-baseline <folder> [<folder> ...]` | Build stored playstyle and pattern data. Each folder is one player's replays |
| `--classify <files or folders>` | Print the playstyle of replays (no window) |
| `--problems replay.osr` | Print alternation breaks and other problems of a replay (no window) |
