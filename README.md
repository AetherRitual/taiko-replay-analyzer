# Taiko Replay Analyzer

See how you really play osu!taiko: which hand hits what, where your timing drifts, which patterns cost you accuracy, and why you miss.

![A profile: accuracy, comfort by BPM, trends and recent replays](docs/pictures/profile.png)

## Install (Windows)

1. Download **TaikoReplayAnalyzer-Setup.exe** from the [latest release](https://github.com/AetherRitual/taiko-replay-analyzer/releases/latest) and run it.
2. If Windows says it **protected your PC**, click **More info** → **Run anyway**. It says that because the app isn't signed, which costs money.
3. Start the app, click **Get my replays**, and tick your name.

That's all. osu! keeps a replay of every score you set, so your profile starts with everything you've played on this computer. It works with osu!stable and osu!lazer. Nothing in osu!'s folders is changed, and nothing is uploaded.

**To update**, run the new installer. Your profile stays.

**KDDK only.** The app reads your hands from the keys, which is only right on a KDDK layout.

## What it shows

**Every replay, note by note:** the hand that hit each note, its timing, and everything worth a look (miss clusters, broken alternation, timing drift).

![A replay in the viewer](docs/pictures/viewer.png)

**Your weak spots:** the patterns that cost you more 300s than their speed explains, compared with other players.

![The Patterns tab](docs/pictures/patterns.png)

**Why you miss:** misreading, stamina, a slow finger or hands out of order, what to do about it, and whether one hand is weaker.

![The Deep tab](docs/pictures/deep.png)

**And maps to practise with:** turn a part you keep missing into its own difficulty, or have a new difficulty of any song written from your weak spots (**+ Nightmare map**).

The [manual](docs/manual.md) has all the controls.

## If something goes wrong

- **osu! isn't found:** pick its folder when the app asks. In osu!stable: **Options** → **Open osu! folder**. In lazer: **Settings** → **Open osu! folder**.
- **Replays are left out:** their maps aren't in your osu! any more. Download the maps, then get your replays again.
- **It crashes:** open an [issue](https://github.com/AetherRitual/taiko-replay-analyzer/issues) with the file `%APPDATA%\taiko-replay-analyzer\crash.log`.

## Linux, or from source

You need Python 3.11 or newer.

```bash
git clone https://github.com/AetherRitual/taiko-replay-analyzer
cd taiko-replay-analyzer
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

Your distro's pygame works too (`python-pygame` on Arch, `python3-pygame` on Debian and Ubuntu). **Browse…** buttons need Tk (`tk` or `python3-tk`), and sped-up songs need `ffmpeg`. On Windows, `run.bat` does the same setup.
