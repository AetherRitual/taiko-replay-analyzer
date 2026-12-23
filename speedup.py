"""A song and its chart at a higher speed (docs/nightmare-maps.md §14)."""
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

import ffmpeg
from osu_parser import BeatmapInfo

_TIMES = {"General": ("PreviewTime",), "Editor": ("Bookmarks",)}


def _at(time: float, rate: float) -> int:
    """Where a time ends up. Whole ms for everything, so that a scroll speed change stays on its note."""
    return round(time / rate)


def song_file(name: str, rate: float) -> str:
    return f"{Path(name).stem} {rate:.2f}x.mp3"


def sped_beatmap(bm: BeatmapInfo, rate: float) -> BeatmapInfo:
    return replace(
        bm, audio_file=song_file(bm.audio_file, rate),
        timing_points=[replace(tp, time=float(_at(tp.time, rate)), beat_len=tp.beat_len / rate if tp.uninherited else tp.beat_len)
                       for tp in bm.timing_points],
        hit_objects=[replace(o, time=_at(o.time, rate), end_time=_at(o.end_time, rate)) for o in bm.hit_objects])


def sped_text(raw: str, rate: float) -> str:
    """The .osu's text at that speed, on the song sped_song makes. Videos and storyboards go: they'd be out of time."""
    out, section = [], ""
    for line in raw.splitlines(keepends=True):
        s = line.strip()
        end = line[len(line.rstrip("\r\n")):]
        parts = s.split(",")
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
        elif not s or s.startswith("//"):
            pass
        elif section in _TIMES and ":" in s:
            key, value = (x.strip() for x in s.split(":", 1))
            if key == "AudioFilename":
                line = f"AudioFilename: {song_file(value, rate)}{end}"
            elif key in _TIMES[section]:
                line = f"{key}: {','.join(str(_at(float(t), rate)) if float(t) > 0 else t for t in value.split(',') if t.strip())}{end}"
        elif section == "Events":
            if parts[0] in ("2", "Break") and len(parts) > 2:
                line = ",".join([parts[0], *(str(_at(float(t), rate)) for t in parts[1:3])]) + end
            elif parts[0] != "0" or line[0] in " _":
                continue
        elif section == "TimingPoints" and len(parts) > 1:
            own = len(parts) < 7 or parts[6].strip() != "0"
            line = ",".join([str(_at(float(parts[0]), rate)), repr(float(parts[1]) / rate) if own else parts[1], *parts[2:]]) + end
        elif section == "HitObjects" and len(parts) > 4:
            parts[2] = str(_at(int(parts[2]), rate))
            if int(parts[3]) & 8 and len(parts) > 5:                # a spinner's end
                parts[5] = str(_at(float(parts[5]), rate))
            line = ",".join(parts) + end
        out.append(line)
    return "".join(out)


def sped_song(path: Path, rate: float) -> bytes:
    """The song file at that speed with its pitch kept, as an mp3. Needs ffmpeg."""
    program = ffmpeg.find()
    if program is None:
        raise OSError("speeding a song up needs ffmpeg, which isn't installed")
    if not path.is_file():
        raise OSError(f"the song file {path.name} isn't there")
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "song.mp3"
        try:
            subprocess.run([program, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-map_metadata", "-1",
                            "-af", f"rubberband=tempo={rate}:window=short",      # atempo puts the song up to 14 ms late, this 2–4
                            "-c:a", "libmp3lame", "-b:a", "192k", str(out)], check=True, capture_output=True, creationflags=ffmpeg.NO_WINDOW)
        except subprocess.CalledProcessError as e:
            raise OSError(f"ffmpeg couldn't speed the song up: {e.stderr.decode(errors='replace').strip()[-200:]}") from None
        return out.read_bytes()
