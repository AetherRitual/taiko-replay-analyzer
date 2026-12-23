# The app for everyone — Specification

> **Status:** v1 (2026-12-23). Someone who has never seen Python installs the app, starts it, says
> which player they are, and sees their own profile.

## §1 Purpose

The author wants the app to be easier for normal people to run and use (2026-12-23). Everything made for their own practice stays in it: practice diffs, the Deep tab, nightmare maps. It just has to work on any computer.

- **Windows:** an installer. No Python, no console window, no zip to extract.
- **Linux:** from source, as before.
- **KDDK only**, as before. The first launch says so, since hands are read wrong for anyone else.

## §2 The first launch

| Before | Now |
|---|---|
| install Python, extract a zip, run a `.bat` | run the installer |
| osu! found only in its default folder | found wherever it's installed (§3) |
| save replays with F2 or export them, then add the folder | the app takes the ones osu! already keeps (§4) |
| build the playstyle data by hand | built at the end of the same step |
| wait minutes for the example players | they're ready (§5) |

With no profile yet, the app opens with **Welcome**. It says where osu! was found and offers **Get my replays**. If osu! wasn't found it offers **Find osu!…** instead. **Later** leaves the start page, whose first button does the same.

**Get my replays** (also in the Tools menu, any time):
1. Looks through the replays osu! keeps.
2. **Which player are you?** Every name in them, with its number of taiko replays, the most first. More than one can be ticked, for people who changed their name; the others become usernames of the same profile. It is named after the one osu! is signed in with, or the one with the most replays. If one of the names has a profile already, that one is used. Ticked from the start: the usernames of the open profile, or the name osu! is signed in with.
3. Copies their replays (§4), adds them to the profile, and builds its playstyle data.
4. Opens the profile.

**The window** opens at 1920×1080, or 90% of the screen where that doesn't fit. On Windows it is drawn at the screen's real resolution (no blurry scaling).

**Small windows:** text in message boxes wraps (it used to be cut off), and the profile's rows and columns keep room for their text, which stops shrinking at a readable size. Checked at 1229×691, what a 1366×768 laptop gets.

## §3 Finding osu!

Code: `osu_install.py`. The folders in the settings come first, then:

**osu!stable**
1. The usual places (`osu_parser.detect_songs_folder`).
2. Windows: the registry. osu! registers itself for its files and links, so the command of `osustable.File.osr`, `osustable.File.osz`, `osustable.Uri.osu`, `osu!` or `osu` has the path of `osu!.exe`. lazer's program has the same name, so the folder must also have an `osu!.db`, a `Songs` folder or an `osu!.*.cfg`.
3. The Songs folder is the `BeatmapDirectory` of `osu!.<windows user>.cfg` (it can be on another drive), or `Songs`.

**osu!lazer:** the usual place, or the folder its `storage.ini` names (`FullPath`) when the player has moved it.

**By hand:** any folder that says which osu! it is: the osu! folder, its `Songs`, lazer's data folder, or its `files`.

**Whose it is:** `Username` in stable's `osu!.*.cfg` and in lazer's `game.ini`.

## §4 The replays osu! keeps

Code: `osu_replays.py`. osu! keeps a replay of every local score, not just the saved ones:

| Where | What | The author's, 2026-12-23 |
|---|---|---|
| stable, `Data/r/<map MD5>-<time>.osr` | every local score | 892 taiko replays, 864 of them in no profile |
| stable, `Replays/` | saved with F2 | 72 |
| lazer, `files/x/xy/<SHA-256>` | every local score, and replays watched | 10,359 taiko replays, 543 of them in no profile |
| lazer, `exports/` | exported ones | 40 |

- **lazer's** have no file type in their name. One is known by how it starts: a game mode (0–3), a version date (2007–2099) and a string. The folder has the beatmaps too, so the index that finds those (`mass_add.BeatmapIndex`) notes the replays in the same walk. The first walk reads the start of every file; later ones only new files.
- **A copy is kept** in the app's own `replays/<player>/` folder, named after the map and the date. osu! deletes its copy with the score, and stable's names say nothing. They are small (11–15 KB each). Replays from `Replays`, `exports` and any other folder are the player's own files and stay where they are.
- **Read only.** Nothing in osu!'s folders is changed.
- **Only taiko**, and only with the map in the beatmap folders. The result says how many had no map.
- **Not online:** only what's on this computer.
- **Speed:** replays are read on several processor cores at once.

**New plays (author: offer them).** The app already looks for new replays every 30 s and offers them with the button at the top right. It now looks in `Data/r` and lazer's `files` too, so F2 isn't needed. Those two hold other people's replays as well, so from them only plays of a username that has a profile are offered. A replay found in two places is offered once. Lazer's folders are only looked into when they changed.

## §5 The players to compare with

Code: `examples.py`. The app compares a player with 11 others (playstyle spec §5.8, §8.1). Their replays used to be in the download and every user's app worked them out again. That took minutes, needed the same maps, and put 11 strangers in the profile list.

Now the finished numbers are in the app (`examples.json.gz`): each player's playstyle, pattern, hand and mistake counts. No replays, and no lists of what they played. They aren't profiles; they're only compared with. A profile of the same player is used instead of the shipped numbers.

- **Making it:** `python examples.py` from `player profile replays/` (stays in the repo, isn't in the installer). Needed after any change to the analysis: numbers made by other code don't compare. `pytest -m corpus` checks that they're current.
- **Example players set up by older versions** stay as they are: they're profiles in the user's own data.

## §6 Where things are

| | Windows | Linux |
|---|---|---|
| the app | where it was installed | the repo |
| profiles, playstyle data, caches, replays (§4), ffmpeg (§7), settings, `crash.log` | `%APPDATA%\taiko-replay-analyzer` | `~/.local/share/taiko-replay-analyzer` |

Settings (`config.txt`) and `crash.log` used to be next to the app. The installed app's folder is replaced by updates, so they're with the rest now. An old `config.txt` is still read until a setting is changed; from then on the new one counts.

## §7 ffmpeg (author: fetch when needed)

Code: `ffmpeg.py`. Sped-up songs (docs/nightmare-maps.md §14) need it, and Windows doesn't have it. The first time one is made, the app asks, then downloads a fixed version (GyanD's essentials build, about 120 MB), checks its SHA-256, and keeps only `ffmpeg.exe`. An installed ffmpeg is used first. On Linux the app says to install it.

## §8 The installer

Files: `windows/`. PyInstaller makes a folder with the app and its own Python; Inno Setup makes one `TaikoReplayAnalyzer-Setup.exe` of it.

- For the current user only, so it needs no administrator rights.
- Start menu entry, optional desktop icon, uninstaller. Uninstalling leaves the profiles.
- `.osr` files get **Open in Taiko Replay Analyzer** in the right-click menu. Double-clicking them still opens osu!.
- An update is the new installer, run over the old one.
- **Not signed** (certificates cost money), so Windows may warn at the first start. The README says what to click.
- **Errors:** without a console, a crash shows a message box that says where `crash.log` is.
- The command-line tools are for running from source.

**Releases:** `.github/workflows/release.yml` builds the installer on GitHub's Windows when a tag `v1.2.3` is pushed, runs the unit tests there first, and puts it on a *draft* release. The author publishes it. The tag must match `version.py`.

## §9 What it doesn't do

- No Mac version, and no automatic updates.
- No replays from osu!'s servers.
- Other layouts than KDDK.
