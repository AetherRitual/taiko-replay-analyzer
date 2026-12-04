# osu!Taiko Replay Analyzer

## Updating from an older version

Your profiles are stored outside the app folder (in `%APPDATA%\taiko-replay-analyzer`), so updating never touches them.

1. Right-click the new zip → **Extract All…**
2. Choose the folder that **contains** your current `taiko-replay-analyzer` folder. For example, if `run.bat` is in `Downloads\taiko-replay-analyzer\`, choose `Downloads`. Click **Extract**.
3. When Windows asks, click **Replace the files in the destination**.

Your beatmap folder settings and the one-time setup (the `.venv` folder) are kept, so `run.bat` starts straight away. After an update that changes the analysis, set up the example players again (**Tools → Set up the example players again**) and rebuild your own data (**Profiles → Rebuild playstyle and pattern data**). The old `profiles.bat`, `mass-add.bat` and `build-peers.bat` aren't needed any more: everything is in the app's menus. You can delete them.

**Linux:** extract over the old folder the same way, e.g. `unzip -o taiko-replay-analyzer.zip -d <folder containing taiko-replay-analyzer>`. Profiles are in `~/.local/share/taiko-replay-analyzer/`.

---

Watch and analyze osu!Taiko replays. For each replay it shows the notes with which hand hit them, timing and accuracy graphs, your playstyle (full-alt, semi-alt, singletap or roll), alternation breaks, and the note patterns you hit worse than your speed explains. Profiles collect your replays over time, so patterns and playstyle are judged across many plays and compared with other players.

**KDDK only.** Hands are read from the keys, which only matches the real hands on a KDDK layout.

---

## Windows

### 1. Install Python (once)

1. Go to **https://www.python.org/downloads/** and click the big yellow **Download Python** button.
2. Run the downloaded file.
   - If the first screen has a box **"Add python.exe to PATH"**, **tick it**, then click **Install Now**.
   - If it is the newer **Python install manager** instead, accept the defaults, and answer **Yes** if it offers to install Python.
3. When it says it's done, close it.

### 2. Unzip the analyzer

1. Right-click the zip → **Extract All…** → **Extract**.
2. Open the extracted folder until you see **`run.bat`**.

Don't run it from inside the zip without extracting: it won't work there.

### 3. First start (once, needs internet)

Double-click **`run.bat`**. A black window opens and sets things up. This takes about a minute, and it only happens the first time.

- If Windows shows **"Windows protected your PC"**, click **More info** → **Run anyway**.
- If it says **"Python 3.11 or newer was not found"**, redo step 1, make sure **Add python.exe to PATH** is ticked, then double-click `run.bat` again.

### 4. Use the app

Double-click **`run.bat`** whenever you want to use the analyzer. The app opens in one window; the black window behind it only shows messages and can be ignored.

- **Open a replay:** drag a `.osr` file onto the app window (or onto `run.bat`), or use **Replay → Open replay…**.
- **Switch player:** the **Profile** button at the top right, or **Profiles → Switch profile…**.
- **Add many replays at once:** drag a folder onto the window, or **Tools → Add a folder of replays…**.
- **New replays:** the app watches your osu! `Replays` folder (and lazer's `exports`). When you save a new taiko replay (F2), the **↓ Check for new replays** button at the top right turns into **↓ new replays**: add them all, open the newest, or ignore them. Click the button (or `Ctrl+N`) to look right away. The first time, this finds every replay in those folders that isn't in a profile yet.

**Where to get replays:**
- **osu! (stable):** watch the replay and press **F2**. It's saved to the `Replays` folder in your osu! folder. To open that folder, go to osu! **Options** → **Open osu! folder**.
- **osu!lazer:** right-click your score on the map's leaderboard → **Export**.

**Beatmaps:** replays are shown with their maps, from osu!stable's **Songs** folder, osu!lazer's **files** folder, or both. Both are found automatically in their usual places; if they aren't, the app asks (**Tools → Beatmap folders…** changes them later):
1. **osu!stable:** go to **Options** → **Open osu! folder** and open the **Songs** folder. **osu!lazer:** **Settings** → **Open osu! folder**, then the **files** folder inside it.
2. Click the address bar at the top of that window and copy the path.
3. In the app, click the path box and press **Ctrl+V**, or click **Browse…**, or drag the folder onto the app window. Click **Save**.

They're remembered in `config.txt`. Typical paths: `C:\Users\YourName\AppData\Local\osu!\Songs` (stable), `C:\Users\YourName\AppData\Roaming\osu\files` (lazer).
- The first time, the app indexes your beatmaps once: about 15 seconds for stable, about a minute for a big lazer folder. After that only new maps are read.
- **lazer only:** notes, hitsounds and all the analysis work, but the **music doesn't play**. lazer stores song files under names only lazer itself can match to a map. A map that's in both folders plays its music from the stable copy.

**Profiles:** a replay you open is saved to its player's profile. For a player without one, the app asks: create a profile, add the replay to an existing profile (e.g. your old username), or just view it.

### 5. The menus

| Menu | What's in it |
|---|---|
| **Replay** | Open a replay (`Ctrl+O`), find a replay of this profile (`Ctrl+F`), check for new replays (`Ctrl+N`), back to the replay or the profile, compare with another play of this map, remove this replay from the profile, quit (`Ctrl+Q`) |
| **Profiles** | Switch profile (`Ctrl+P`), new profile, add another username to this profile, rebuild playstyle and pattern data, delete this profile |
| **Tools** | Add a folder of replays (`Ctrl+I`), set up the example players again, beatmap folders (osu!stable / lazer) |
| **Help** | Keyboard shortcuts (`F1`) |

Long jobs (adding many replays, rebuilding) show their progress; **Hide** keeps them running in the background (shown at the top right) while you keep using the app.

### If something goes wrong

- **The window closes immediately:** read the last lines in the black window. It stays open after an error. The details are also saved in `crash.log` next to `run.bat`: send that file along when you report a bug.
- **Setup broke halfway** (e.g. no internet): delete the `.venv` folder next to `run.bat` and double-click `run.bat` again.
- **"Path too long" while extracting, or strange file errors:** extract the zip to a short folder like `C:\taiko` and run from there.

---

## Linux

You need **Python 3.11+** and **pygame** (2.x) or **pygame-ce**.

Using your distro's pygame:

```bash
sudo pacman -S python-pygame        # Arch
sudo apt install python3-pygame     # Debian / Ubuntu (needs pygame 2.x)
python3 main.py
```

Or in a private environment with pygame-ce:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

Works on X11 and Wayland, and the window can be resized freely. **Browse…** buttons need Tk (`python-tk` / `tk` package); without it, paste paths or drag files onto the window.

Beatmaps are found at `~/.local/share/osu-wine/osu!/Songs` (osu-wine) and `~/.local/share/osu/files` (lazer). Otherwise the app asks once, or you can pass `--songs <path>` (either kind of folder).

---

## Usage

Everything is in the app. These command-line options are for scripts. Windows: `run.bat <options>` from a command prompt in the folder; Linux: `python3 main.py <options>`.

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

---

## Profiles

Profiles store each saved replay's stats. They start empty: nothing from anyone else is included.

- **Windows:** `%APPDATA%\taiko-replay-analyzer\`
- **Linux:** `~/.local/share/taiko-replay-analyzer/`

They're kept in `profiles/profiles.db`. Profiles from older versions (one `.json` file each) are moved in automatically the first time; the old files are kept in `profiles/json-backup/`.

**Playstyle and pattern data** is built from a player's replays. Build it once with **Profiles → Rebuild playstyle and pattern data** (or **B** on the Patterns, Playstyle or Progress tab):
- It asks from which date on to use your replays (e.g. `2022`), and remembers it for the profile. Leave it empty to use all of them.
- The first build reads every replay once, a few minutes for thousands. After that only new replays are read: adding a replay keeps the data current by itself in a few seconds.
- The tabs say when the data is missing new replays, with a button to rebuild.
- The more replays the better. Some checks in the replay viewer, such as alternation breaks and off-style plays, need at least 20 replays.

### Comparing with other players

Pattern weak spots and the playstyle tab compare you with other players. Those players come from the `player profile replays` folder: one folder per player, about 90 replays each.
The app sets them up by itself the first time it knows where your beatmaps are (in the background, a few minutes); each becomes a profile you can open. **Tools → Set up the example players again** redoes it, e.g. after you've added maps.

Only replays whose maps are in your beatmap folders can be used, and it takes a few minutes. Without comparison players everything still works, but weak spots are judged only against your own speed.

---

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
- `Tab` or click — switch tabs (Overview / Patterns / Playstyle / Progress / Search)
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
- **Progress** tab: your playstyle metrics and weak spots per half-year, to see what changed
- `B` — build playstyle and pattern data (Patterns / Playstyle / Progress tab)
- `Esc` — back to the replay you came from

---

## Skin

The `skin/` folder holds the note, roll and judgement images. These are standard osu! taiko skin files, so you can replace them with your own skin's. Missing images fall back to plain shapes.
