"""Pygame-based real-time osu!Taiko replay viewer — skin-aware, resizable."""
import math
import datetime
import statistics
from collections import Counter
from bisect import bisect_left, bisect_right
import pygame
import pygame.gfxdraw

import config as cfg
from ui_common import (sysfont as _sysfont, FONT_PREF as _FONT_PREF,
                       FONT_MONO_PREF as _FONT_MONO_PREF, draw_colour_pattern)

from osr_parser import OsrReplay, KEY_M1, KEY_M2, KEY_K1, KEY_K2
from osu_parser import BeatmapInfo, NOTE_DON, NOTE_KAT, NOTE_ROLL, NOTE_SPIN, rate_adjusted_od
from analyzer import AnalysisResult, HIT_300, HIT_100, HIT_MISS, ProblemSection
from skin import SkinLoader, DEFAULT_SKIN
from audio import HitScheduler, HitSounds, SilentSong, SongPlayer
from profile import MAX_CHART_BPM, MIN_CHART_BPM
from classifier import (label as playstyle_label, main_style,
                        ROLL_RATE, FULL_ALT_GAP_ALT, SINGLETAP_BAND_ALT, MAIN_HAND_BIAS)
from problems import ReplayPlaystyle, BREAK_SEVERITY_COSTLY
from pattern_reader import Hand
from pattern_stats import (Breakdown, ReplayPatterns, describe, hand_breakdown,
                           poisson_sf, START)

# ---------------------------------------------------------------------------
# Base (virtual) resolution — 1920×1080 target
# All layout constants in these virtual units; vx/vy/vs scale to actual pixels.
# ---------------------------------------------------------------------------
BASE_W = 1920
BASE_H = 1080

# ---------------------------------------------------------------------------
# Two-column layout
# ---------------------------------------------------------------------------
COL_SPLIT   = 1200   # x: left gameplay/data column ends here
ROW_SPLIT   = 327    # y: gameplay area ends / data area begins (left col only)

# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------
BG          = (18,  20,  28)
PANEL_BG    = (22,  24,  36)
LANE_BG_COL = (24,  26,  36)
HIT_ZONE_BG = (30,  33,  48)
ZONE_RING   = (110, 120, 165)
LINE_COL    = (55,  60,  88)
SEP_COL     = (40,  44,  65)
TEXT_COL    = (220, 225, 240)
DIM_TEXT    = (120, 128, 160)
DON_COL     = (255,  75,  75)
KAT_COL     = ( 90, 160, 255)
DON_BIG_COL = (255,  90,  90)   # same red family as DON_COL, not orange
KAT_BIG_COL = ( 50, 200, 255)
H300_COL    = ( 80, 230, 100)
H100_COL    = (240, 220,  50)
MISS_COL    = (210,  55,  55)
ROLL_COL    = (230, 200,  50)
SPIN_COL    = (160, 100, 255)
TIMELINE_BG = ( 30,  33,  50)
GOLD        = (230, 185,  50)
ACCENT      = (100, 190, 255)
BREAK_COL   = (225, 110, 225)   # alternation break with an accuracy cost
BREAK_DIM   = (130,  95, 140)   # alternation break without one
ROLL_COL_HL = (255, 140,  60)   # rolled note: same hand on a colour change
EARLY_COL   = (200, 180, 255)   # 300 hit early
LATE_COL    = (255, 200, 130)   # 300 hit late
OFFSET_BG   = ( 14,  16,  24)
HAND_COLS   = {Hand.L: (235, 235, 245), Hand.R: (150, 160, 205), Hand.LR: GOLD}

# ---------------------------------------------------------------------------
# Gameplay area layout (left column, top section — 0..COL_SPLIT × 0..ROW_SPLIT)
# ROW_SPLIT is kept tight: just header + lane + key indicators + a little padding.
# ---------------------------------------------------------------------------
HEADER_H    = 50     # song-info bar height
LANE_CY     = 160    # lane centre Y  (HEADER_H + 25 + LANE_HALF)
LANE_HALF   = 85     # lane half-height → lane from Y=75 to Y=245
HIT_X       = 160    # judgment zone X
NOTE_R      = 44     # small note radius  (38 × 1.15)
NOTE_R_BIG  = 60     # big note radius    (52 × 1.15)
APPROACH_MS = 2000   # ms of notes visible ahead
OFFSET_ROWS = 3      # rows of hit-offset labels above the notes, so close notes don't collide
RIGHT_EDGE  = 1185   # rightmost X where notes are rendered

# ---------------------------------------------------------------------------
# Data area layout (left column, bottom section — 0..COL_SPLIT × ROW_SPLIT..BASE_H)
# ---------------------------------------------------------------------------
TAB_H       = 34               # tab bar height
TAB_CONTENT = ROW_SPLIT + TAB_H + 8  # first usable y inside tab content

HIT_ERR_Y   = TAB_CONTENT + 10
HIT_ERR_H   = 88    # base heights: the graphs share the tab's height in these proportions
LOCAL_UR_H  = 75
COMBO_G_H   = 65
GRAPH_GAP   = 18
TIMELINE_Y  = TAB_CONTENT + 296
TIMELINE_H  = 44
TIMELINE_X  = 55
TIMELINE_W  = COL_SPLIT - 55   # 1145

# ---------------------------------------------------------------------------
# Right stats panel (right column — COL_SPLIT..BASE_W × 0..BASE_H)
# ---------------------------------------------------------------------------
PANEL_X     = COL_SPLIT + 24   # 1224
PANEL_Y     = 20
PANEL_W     = BASE_W - PANEL_X - 20   # 676
PANEL_H     = BASE_H - 40             # 1040

SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0]

FPS_CAP = 500   # frames per second; drawing usually limits it well before this
HIT_TICK_FADE_S = 3.0   # hit error ticks fade out over this many real seconds
ISSUES_TAB = 3          # index of the Issues tab

# Key Overlay tab: modelled on the keyoverlay project (key box, live bar while held,
# released bars scrolling up). Distances are virtual px; speeds per ms of song time.
KO_KEYS        = ((KEY_M2, "K"), (KEY_M1, "D"), (KEY_K1, "D"), (KEY_K2, "K"))   # KDDK, left to right
KO_KEY_W       = 78
KO_KEY_H       = 70
KO_SPACING     = 8
KO_RADIUS      = 13
KO_SCROLL      = 0.45    # px per ms a released bar moves up   (keyoverlay: 450 px/s)
# px of bar per ms held. The keyoverlay uses 420 px/s; equal to the scroll speed, a bar
# spans exactly from press to release, so it lines up with the beat grid
KO_DUR_SCALE   = KO_SCROLL
# Beat grid alpha at the key boxes, by 1/4 position in the beat: the beat line, then
# each following 1/4 line fainter. Everything fades upward, to KO_GRID_FLOOR at the top.
KO_GRID_ALPHA  = (230, 150, 110, 80)
KO_GRID_FLOOR  = 0.35
KO_LANE_ALPHA  = 90      # vertical separators between the key lanes, at the bottom
KO_MIN_BEAT_MS = 10      # no grid in sections faster than this per beat (6000+ BPM gimmicks)
KO_MIN_BAR_H   = 6
KO_FADE_ZONE   = 30      # bars fade out over the top this many px
KO_DECAY       = 0.009   # key box glow fades at this rate per ms after release
OPAQUE_MASKS = (0xFF0000, 0x00FF00, 0x0000FF, 0)   # 32-bit RGB, no alpha channel

WHEEL_STEP_FRAC = 1 / 6   # one wheel notch moves this share of the visible note window
WHEEL_EASE      = 18.0    # per second; how quickly a wheel scroll glides to its target

PATTERN_ROWS = 6   # rows per list in the Pattern Analysis tab

VOLUME_SLIDERS = (("music", "Music"), ("hits", "Hits"))
KNOWN_HERE_ALPHA = 0.05   # a known weak spot is marked bad in this replay below this


def beat_ticks(timing_points, t0: float, t1: float) -> list[tuple[float, int]]:
    """
    Beat grid between t0 and t1: (time, position) for every 1/4 tick of each
    uninherited timing point's section, counted from that point. Position 0 is on
    the beat; 1–3 are the following 1/4 ticks.
    """
    # Gimmick sections (a beat shorter than KO_MIN_BEAT_MS) have no musical grid,
    # and stepping through them would take practically forever
    reds = [tp for tp in timing_points if tp.uninherited and tp.beat_len > 0]
    sections = [(tp, nxt) for tp, nxt in zip(reds, reds[1:] + [None]) if tp.beat_len >= KO_MIN_BEAT_MS]
    ticks = []
    for tp, nxt in sections:
        end = min(t1, nxt.time if nxt else math.inf)
        step = tp.beat_len / 4
        k = max(0, math.ceil((t0 - tp.time) / step))
        while (t := tp.time + k * step) < end:
            ticks.append((t, k % 4))
            k += 1
    return ticks


def client_windows(beatmap, replay) -> tuple[float, float]:
    """
    The 300 and 100 windows as the osu! client shows them: the truncated window
    − 0.5 ms (errors are rounded before comparing), or with DT/HT the truncated
    window ÷ rate in real ms (the osu! Difficulty Value Tables for osu!taiko).
    """
    great, good, _ = beatmap.hit_windows(replay.mods)
    rate = replay.mod_rate
    if rate == 1.0:
        return great - 0.5, good - 0.5
    return round(great / rate, 2), round(good / rate, 2)


def _lerp(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def key_presses(frames) -> dict[int, list[tuple[int, int]]]:
    """
    Each key's presses as (down, up) times in ms, read from the replay's held-key
    frames. Release times are only as precise as the frames (~16ms apart). A key
    still held at the last frame is released there.
    """
    presses: dict[int, list[tuple[int, int]]] = {bit: [] for bit, _ in KO_KEYS}
    down: dict[int, int] = {}
    for f in frames:
        for bit in presses:
            if f.keys & bit and bit not in down:
                down[bit] = f.t
            elif not f.keys & bit and bit in down:
                presses[bit].append((down.pop(bit), f.t))
    end = frames[-1].t if frames else 0
    for bit, t in down.items():
        presses[bit].append((t, end))
    return presses


def press_judgements(note_results) -> dict[tuple[int, int], str]:
    """(key bit, press time) → the judgement of the note that press hit. Presses that hit no note aren't in it."""
    out = {}
    for r in note_results:
        if r.hit_time >= 0:
            for bit, _ in KO_KEYS:
                if r.key_used & bit:
                    out[(bit, r.hit_time)] = r.result
    return out


class JudgeTimeline:
    """Running 300/100/miss counts and combo, for any moment of the replay."""

    def __init__(self, note_results):
        # a hit is judged when it's hit, a miss at its note's time
        self.results = sorted(note_results, key=lambda r: r.hit_time if r.hit_time >= 0 else r.note.time)
        self.times = [r.hit_time if r.hit_time >= 0 else r.note.time for r in self.results]
        self._counts = [(0, 0, 0, 0)]
        self._sums = [(0, 0.0, 0.0)]   # 300s' offsets so far: (count, sum, sum of squares), as the analyzer's UR
        n300 = n100 = nmiss = combo = 0
        for r in self.results:
            n, sm, sq = self._sums[-1]
            if r.result == HIT_300 and not math.isnan(r.offset):
                n, sm, sq = n + 1, sm + r.offset, sq + r.offset ** 2
            self._sums.append((n, sm, sq))
            if r.result == HIT_300:
                n300, combo = n300 + 1, combo + 1
            elif r.result == HIT_100:
                n100, combo = n100 + 1, combo + 1
            else:
                nmiss, combo = nmiss + 1, 0
            self._counts.append((n300, n100, nmiss, combo))

    def at(self, t: float) -> tuple[int, int, int, int]:
        """(300s, 100s, misses, combo) of everything judged up to and including t."""
        return self._counts[bisect_right(self.times, t)]

    def timing(self, t: float) -> tuple[float, float] | None:
        """(UR, mean offset) of the 300s judged up to t, like the analyzer's; None below 2 hits."""
        n, sm, sq = self._sums[bisect_right(self.times, t)]
        if n < 2:
            return None
        mean = sm / n
        return math.sqrt(max(0.0, sq / n - mean ** 2)) * 10.0, mean

    def last(self, t: float, n: int) -> list:
        """The last n results judged up to t, oldest first."""
        i = bisect_right(self.times, t)
        return self.results[max(0, i - n):i]


def issue_notes(note_results, start_ms: float, end_ms: float, context: int = 3):
    """(context notes before, notes from start_ms to end_ms, context notes after), by note time."""
    times = [r.note.time for r in note_results]
    i, j = bisect_left(times, start_ms), bisect_right(times, end_ms)
    return note_results[max(0, i - context):i], note_results[i:j], note_results[j:j + context]


_CLUSTER_WHAT = {"miss_cluster": ("miss", "misses", "is_miss"),
                 "hundred_cluster": ("100", "100s", "is_good")}


def merge_clusters(problems, note_results) -> list:
    """
    Miss and 100 clusters that overlap merged into one, and every cluster recounted
    over its span (the analyzer reports one cluster per starting note, so they pile up).
    """
    out, last = [], {}
    for p in sorted(problems, key=lambda p: p.start_ms):
        prev = last.get(p.kind)
        if p.kind in _CLUSTER_WHAT and prev is not None and p.start_ms <= prev.end_ms:
            out[out.index(prev)] = last[p.kind] = ProblemSection(
                prev.start_ms, max(prev.end_ms, p.end_ms), p.kind, "", max(prev.severity, p.severity))
        else:
            out.append(p)
            last[p.kind] = p
    for i, p in enumerate(out):
        if p.kind in _CLUSTER_WHAT:
            one, many, attr = _CLUSTER_WHAT[p.kind]
            n = sum(getattr(r, attr) for r in note_results if p.start_ms <= r.note.time <= p.end_ms)
            out[i] = ProblemSection(p.start_ms, p.end_ms, p.kind,
                                    f"{n} {one if n == 1 else many} in {(p.end_ms - p.start_ms) / 1000:.1f}s",
                                    p.severity)
    return out


WHOLE_REPLAY_KINDS = ("off_style", "timing_drift")   # issues about the whole replay, not a part


def replay_issues(analysis, playstyle) -> tuple[list, list]:
    """
    Issues list: accuracy problems from the analyzer (spec §5.3) plus the
    playstyle problems (§5.4/§5.5). Alternation breaks without an accuracy
    cost are kept apart so they don't flood the list — they stay on the timeline.
    Returns (issues, minor breaks), each sorted by time.
    """
    issues = merge_clusters(list(analysis.problems), analysis.note_results)
    minor = []
    if playstyle:
        for p in playstyle.problems:
            if p.kind == "alt_break" and p.severity < BREAK_SEVERITY_COSTLY:
                minor.append(p)
            else:
                issues.append(p)
    return sorted(issues, key=lambda p: p.start_ms), minor


def span_stats(results, rate: float) -> dict | None:
    """Judgement counts, accuracy, and timing in real ms (mean and UR of the 300s, early/late of every hit)."""
    if not results:
        return None
    n300 = sum(r.is_great for r in results)
    n100 = sum(r.is_good for r in results)
    nmiss = sum(r.is_miss for r in results)
    greats = [r.offset / rate for r in results if r.is_great and not math.isnan(r.offset)]
    hits = [r.offset for r in results if not r.is_miss and not math.isnan(r.offset)]
    mean = sum(greats) / len(greats) if greats else 0.0
    ur = (math.sqrt(sum((o - mean) ** 2 for o in greats) / len(greats)) * 10.0
          if len(greats) >= 2 else None)
    return {"n300": n300, "n100": n100, "nmiss": nmiss,
            "acc": (n300 + 0.5 * n100) / len(results) * 100, "mean": mean, "ur": ur,
            "early": sum(o < 0 for o in hits), "late": sum(o > 0 for o in hits)}


# ---------------------------------------------------------------------------
# Hit flash
# ---------------------------------------------------------------------------

class HitFlash:
    LIFE = 420  # ms

    def __init__(self, t: int, result: str, offset: float):
        self.t = t
        self.result = result
        self.offset = offset

    def alive(self, now: int) -> bool:
        return now - self.t < self.LIFE

    def alpha(self, now: int) -> float:
        return max(0.0, 1.0 - (now - self.t) / self.LIFE)


# ---------------------------------------------------------------------------
# Viewer
# ---------------------------------------------------------------------------

class Viewer:
    # Slider levels (0–1) for this session: kept when the next replay is opened

    def __init__(self, replay: OsrReplay, beatmap: BeatmapInfo,
                 analysis: AnalysisResult, existing_screen=None,
                 skin_path=DEFAULT_SKIN, profile=None,
                 playstyle: ReplayPlaystyle | None = None,
                 patterns: ReplayPatterns | None = None,
                 esc_to_profile: bool = False, embedded: bool = False):
        # embedded: drawn into existing_screen (a part of an app's window) as is;
        # the app runs the loop and sets self.origin to where that part sits
        self.origin = (0, 0)
        self.embedded = embedded
        if embedded:
            self.screen = existing_screen
        elif existing_screen is None:
            pygame.init()
            pygame.mixer.pre_init(44100, -16, 2, 512)
            pygame.mixer.init()
            self.screen = pygame.display.set_mode(
                (BASE_W, BASE_H), pygame.RESIZABLE | pygame.DOUBLEBUF)
        else:
            self.screen = pygame.display.set_mode(
                existing_screen.get_size(),
                pygame.RESIZABLE | pygame.DOUBLEBUF)

        self.W, self.H = self.screen.get_size()
        pygame.display.set_caption(
            f"Taiko Replay — {beatmap.artist} - {beatmap.title} "
            f"[{beatmap.version}]  |  {replay.player_name}")

        self.replay   = replay
        self.beatmap  = beatmap
        self.analysis = analysis
        self.skin     = SkinLoader(skin_path)
        self.profile  = profile   # may be None
        # Opened from the profile view: Esc goes back there instead of quitting
        self.esc_to_profile = esc_to_profile and profile is not None
        self.playstyle = playstyle  # may be None (portable mode)
        self.patterns  = patterns   # §8.1; None in portable mode
        # Portable mode: beatmap has no notes/audio (NullBeatmap)
        self.portable = not bool(beatmap.hit_objects)

        self._build_fonts()

        # Game state
        self.game_time    = -2000.0
        self.playing      = False
        self.speed_idx    = 3          # index into SPEEDS → 1.0×
        self.dragging     = False

        # Audio
        self.audio_loaded    = False
        self._song: SongPlayer | SilentSong | None = None
        self.music_missing   = False   # the map has no song file: notes and hitsounds only
        self._hitsounds = HitSounds()
        self._scheduler: HitScheduler | None = None   # hitsounds on the song clock
        self.audio_start_gt  = float(-beatmap.audio_lead_in)

        # Replay frame cursor
        self.current_keys  = 0
        self._frame_cursor = 0

        # Hit flashes
        self.flashes: list[HitFlash] = []
        self._flash_idx = 0

        # Seeking: frame times, and per note result the latest judgement time so far
        # (non-drum objects never count), so a seek is a binary search
        self._frame_times = [f.t for f in replay.frames]
        self._judged_by: list[float] = []
        latest = -math.inf
        for r in analysis.note_results:
            if r.note.kind in (NOTE_DON, NOTE_KAT):
                latest = max(latest, r.note.time if r.is_miss else r.hit_time)
            self._judged_by.append(latest)
        self._wheel_target: float | None = None   # game time a wheel scroll is gliding to
        # Hit error ticks: (judgement time, offset ms or NaN, result), by judgement time
        marks = sorted((r.note.time if r.is_miss else r.hit_time, r.offset, r.result)
                       for r in analysis.note_results if r.note.kind in (NOTE_DON, NOTE_KAT))
        self._mark_times = [m[0] for m in marks]
        self._marks      = [(m[1], m[2]) for m in marks]
        # Key Overlay: each key's presses, and their down times for searching
        self._presses      = key_presses(replay.frames)
        self._press_starts = {bit: [d for d, _ in p] for bit, p in self._presses.items()}
        self._longest_hold = {bit: max((u - d for d, u in p), default=0)
                              for bit, p in self._presses.items()}
        self._press_result = press_judgements(analysis.note_results)
        self._judges       = JudgeTimeline(analysis.note_results)
        self._miss_times   = [r.note.time for r in self._judges.results if r.is_miss]
        self._miss_notes   = [r.note for r in self._judges.results if r.is_miss]
        self._all_downs    = sorted(d for p in self._presses.values() for d, _ in p)
        self._hold_median  = {bit: statistics.median(u - d for d, u in p) / replay.mod_rate if p else None
                              for bit, p in self._presses.items()}
        self._graphs_cache = None   # ((W, H), (position, image)) of the static Data tab graphs

        # UI
        self.problem_scroll = 0
        self._issues, self._minor_breaks = self._build_issues()
        self._issue_rects: list = []   # side panel summary rows: (rect, issue kind), rebuilt each draw
        self._issue_filter = None       # Issues tab: kind shown, None = all
        self._issue_sel = 0             # Issues tab: selected row
        self._issue_rows = 1            # Issues tab: rows that fit, set when drawn
        self._issue_chip_rects: list = []
        self._issue_list_rects: list = []
        self._issue_btns: dict = {}
        self.on_practice_diff = None    # set by the app: (ProblemSection) → makes a practice diff
        self._rec_by_time = {r.time_ms: r for r in playstyle.records} if playstyle is not None else {}
        self._section_rects: list = []  # (rect, section start ms), rebuilt each draw
        urs = [u for r in (profile or {}).get("replays", [])
               if isinstance(u := r.get("ur"), (int, float)) and u > 0]
        self._usual_ur = statistics.median(urs) if len(urs) >= 5 else None
        self._open_profile  = False

        # Volume sliders, keyed by VOLUME_SLIDERS
        self._volumes      = {"music": cfg.get_float("music_volume"), "hits": cfg.get_float("hit_volume")}
        self._vol_dragging: str | None = None
        self._vol_rects: dict[str, pygame.Rect] = {}

        # Scroll speed (how fast notes appear to approach, independent of audio)
        self._scroll_speed = cfg.get_float("scroll_speed")   # higher = notes arrive sooner = busier visual
        self._loop: tuple[float, float] | None = None   # A-B loop (song ms) while playing
        self._loop_mark: float | None = None            # its start, while the end isn't set yet

        # Interactive button rects (populated each draw call)
        self._btn_play    = None
        self._btn_spd_dn  = None
        self._btn_spd_up  = None
        self._btn_scr_dn  = None
        self._btn_scr_up  = None
        self._btn_profile = None

        # Pre-compute note-result lookup by note time
        self.results_by_time: dict = {}
        for r in analysis.note_results:
            self.results_by_time[r.note.time] = r

        # Hand overlay: which hand hit each note, and which notes form alt breaks
        self._hand_by_time = ({r.time_ms: r.hand for r in playstyle.records}
                              if playstyle else {})
        self._break_notes  = playstyle.break_notes if playstyle else frozenset()
        self._roll_pairs   = playstyle.roll_pairs if playstyle else frozenset()
        self._roll_notes   = frozenset(t for pair in self._roll_pairs for t in pair)

        # Pre-computed summary data
        self._key_counts     = self._compute_key_counts()
        self._combo_data     = self._compute_combo_data()
        self._bpm_acc_data   = self._build_bpm_acc_data()   # profile-aware

        # Tab state (0 = Data, 1 = Pattern Analysis)
        self._active_tab  = 0
        self._tab_rects   = []

        self.song_end_ms = self._calc_song_end()
        self._load_audio()

    # ------------------------------------------------------------------
    # Coordinate helpers (virtual → screen pixels)
    # ------------------------------------------------------------------

    def vx(self, x: float) -> int:
        return int(x * self.W / BASE_W)

    def vy(self, y: float) -> int:
        return int(y * self.H / BASE_H)

    def vs(self, s: float) -> int:
        return max(1, int(s * min(self.W / BASE_W, self.H / BASE_H)))

    def _note_x(self, note_time: int) -> int:
        dt             = note_time - self.game_time
        effective_ms   = APPROACH_MS / max(0.1, self._scroll_speed)
        frac           = dt / effective_ms
        return self.vx(HIT_X + frac * (RIGHT_EDGE - HIT_X))

    def _timeline_x(self, t_ms: float) -> int:
        frac = max(0.0, min(1.0, t_ms / max(1, self.song_end_ms)))
        return self.vx(TIMELINE_X) + int(frac * self.vx(TIMELINE_W))

    def _timeline_to_ms(self, px: int) -> float:
        frac = (px - self.vx(TIMELINE_X)) / max(1, self.vx(TIMELINE_W))
        return max(0.0, min(self.song_end_ms, frac * self.song_end_ms))

    def _build_issues(self) -> tuple[list, list]:
        return replay_issues(self.analysis, self.playstyle)

    # ------------------------------------------------------------------
    # Fonts
    # ------------------------------------------------------------------

    def _build_fonts(self):
        s = min(self.W / BASE_W, self.H / BASE_H)
        self.f_xs   = _sysfont(_FONT_PREF, max(11, int(13 * s)))
        self.f_sm   = _sysfont(_FONT_PREF, max(14, int(16 * s)))
        self.f_md   = _sysfont(_FONT_PREF, max(16, int(20 * s)))
        self.f_lg   = _sysfont(_FONT_PREF, max(18, int(26 * s)), bold=True)
        self.f_xl   = _sysfont(_FONT_PREF, max(22, int(36 * s)), bold=True)
        self.f_mono = _sysfont(_FONT_MONO_PREF, max(14, int(16 * s)))
        self.f_off  = _sysfont(_FONT_PREF, max(11, int(13 * s)), bold=True)
        self.f_ko     = _sysfont(_FONT_PREF, max(18, int(30 * s)), bold=True)   # key overlay labels
        self.f_ko_dur = _sysfont(_FONT_PREF, max(9, int(11 * s)))               # hold times in bars

    # ------------------------------------------------------------------
    # Setup helpers
    # ------------------------------------------------------------------

    def _compute_key_counts(self) -> dict:
        counts = {KEY_M1: 0, KEY_K1: 0, KEY_M2: 0, KEY_K2: 0}
        for ev in self.replay.hit_events:
            for k in (KEY_M1, KEY_K1, KEY_M2, KEY_K2):
                if ev.new_keys & k:
                    counts[k] += 1
        return counts

    def _compute_combo_data(self) -> list:
        """Returns list of (note_time_ms, combo) for all scored notes."""
        data = []
        combo = 0
        for r in self.analysis.note_results:
            if r.is_miss:
                combo = 0
            else:
                combo += 1
            data.append((r.note.time, combo))
        return data

    def _build_bpm_acc_data(self) -> tuple[list, int]:
        """
        Return (bpm_acc_list, replay_count).
        Uses aggregated profile data when available (≥2 replays), else single-replay data.
        """
        if self.profile:
            from profile import ProfileManager
            pm   = ProfileManager()
            data = pm.aggregated_bpm_acc(self.profile, min_total=10)
            n    = len(self.profile.get("replays", []))
            if len(data) >= 2:
                return data, n

        # Fall back to this replay only — use effective BPM (raw × mod_rate)
        from osu_parser import NOTE_DON, NOTE_KAT
        rate  = self.replay.mod_rate
        notes = [r for r in self.analysis.note_results
                 if r.note.kind in (NOTE_DON, NOTE_KAT)]
        buckets: dict = {}
        for r in notes:
            raw_bpm = self.beatmap.bpm_at(r.note.time)
            if not math.isfinite(raw_bpm):
                continue   # gimmick timing (beat length ~0): no meaningful BPM
            eff_bpm = round(raw_bpm * rate / 10) * 10
            if not MIN_CHART_BPM <= eff_bpm <= MAX_CHART_BPM:
                continue
            if eff_bpm not in buckets:
                buckets[eff_bpm] = {"n300": 0, "n100": 0, "nmiss": 0}
            b = buckets[eff_bpm]
            if r.is_great:   b["n300"] += 1
            elif r.is_good:  b["n100"] += 1
            else:            b["nmiss"] += 1
        result = []
        for bpm, d in sorted(buckets.items()):
            total = d["n300"] + d["n100"] + d["nmiss"]
            if total >= 3:
                acc = (d["n300"] + 0.5 * d["n100"]) / total * 100
                result.append({"bpm": bpm, "acc": acc, "total": total, **d})
        return result, 1

    def _replay_date(self) -> str:
        try:
            unix_ts = (self.replay.timestamp - 621_355_968_000_000_000) / 10_000_000
            return datetime.datetime.fromtimestamp(unix_ts, datetime.UTC).strftime("%Y-%m-%d")
        except Exception:
            return "—"

    def _grade(self) -> tuple:
        acc  = self.replay.accuracy
        miss = self.replay.nmiss
        if acc >= 100.0:                          return "SS", (255, 215,  50)
        if acc >= 95.0 and miss == 0:             return "S",  (230, 185,  50)
        if acc >= 90.0 or (acc >= 80.0 and miss == 0): return "A", ( 80, 220, 100)
        if acc >= 80.0:                           return "B",  (100, 160, 255)
        if acc >= 70.0:                           return "C",  (200, 130, 255)
        return "D", (210, 60, 60)

    def _calc_song_end(self) -> int:
        if self.beatmap.hit_objects:
            return max(o.end_time for o in self.beatmap.hit_objects) + 3000
        return 120000

    def _load_audio(self):
        p = self.beatmap.audio_path
        if p.exists():
            try:
                self._song = SongPlayer(p)
                self.audio_loaded = True
            except Exception as e:
                print(f"[audio] {e}")
        if not self.audio_loaded and self.beatmap.hit_objects:
            # No song file (lazer keeps songs under names only lazer knows): play
            # silently on the same clock, so the hitsounds still come in time
            self._song = SilentSong(self.song_end_ms - self.audio_start_gt)
            self.audio_loaded = True
            self.music_missing = True
        if self.audio_loaded:
            hits = sorted((r.hit_time - self.audio_start_gt, r.note.kind)
                          for r in self.analysis.note_results
                          if r.note.kind in (NOTE_DON, NOTE_KAT) and not r.is_miss)
            self._scheduler = HitScheduler(self._song, self._hitsounds, hits)
        self._apply_volume()

    def _apply_volume(self):
        if self._song is not None:
            self._song.set_volume(self._volumes["music"])
        self._hitsounds.set_volume(self._volumes["hits"])

    # ------------------------------------------------------------------
    # Audio control
    # ------------------------------------------------------------------

    def _audio_ms(self) -> int:
        return int(self.game_time - self.audio_start_gt)

    def _start_audio(self):
        """(Re)start the song at the current position; speed and pitch follow the playback speed."""
        if not self.audio_loaded:
            return
        self._stop_audio()
        pos = self._audio_ms()
        if pos < 0:
            return   # before the song starts; _advance starts it on time
        try:
            self._song.play(pos, self._speed())
            self._scheduler.start(pos)
        except Exception as e:
            print(f"[audio] {e}")

    def _stop_audio(self):
        if self._scheduler is not None:
            self._scheduler.stop()
        if self._song is not None:
            self._song.stop()

    def _speed(self) -> float:
        return SPEEDS[self.speed_idx]

    def _change_speed(self, step: int):
        self.speed_idx = max(0, min(len(SPEEDS) - 1, self.speed_idx + step))
        if self.playing:
            self._start_audio()

    # ------------------------------------------------------------------
    # Seek
    # ------------------------------------------------------------------

    def _seek(self, new_time: float):
        self._wheel_target = None
        self._stop_audio()
        self._jump_to(new_time)
        if self.playing:
            self._start_audio()

    def _jump_to(self, new_time: float):
        """Put the clock, key state and hit flashes at new_time (audio untouched)."""
        self.game_time = new_time
        self.flashes   = []
        self._frame_cursor = bisect_right(self._frame_times, new_time)
        self.current_keys  = self.replay.frames[self._frame_cursor - 1].keys if self._frame_cursor else 0
        self._flash_idx    = bisect_right(self._judged_by, new_time)

    def _wheel(self, notches: float):
        """Glide the timeline: scrolling down moves forward in the song."""
        step = APPROACH_MS / max(0.1, self._scroll_speed) * WHEEL_STEP_FRAC
        if self._wheel_target is None:
            self._stop_audio()   # resumes when the glide settles
            self._wheel_target = self.game_time
        self._wheel_target = max(0.0, min(float(self.song_end_ms),
                                          self._wheel_target - notches * step))

    def _glide(self, dt_real: float):
        """One frame of a wheel scroll; restarts audio once it has settled."""
        target = self._wheel_target
        t = self.game_time + (target - self.game_time) * min(1.0, dt_real * WHEEL_EASE)
        if abs(target - t) < 0.5:
            t, self._wheel_target = target, None
        self._jump_to(t)
        if self._wheel_target is None and self.playing:
            self._start_audio()

    # ------------------------------------------------------------------
    # Frame advance
    # ------------------------------------------------------------------

    def _advance(self, dt_real: float):
        if self._wheel_target is not None:
            self._glide(dt_real)   # the wheel drives the clock until it settles
            return
        if not self.playing:
            return

        # While the song plays, its clock is the game clock: notes, flashes and the
        # hitsound thread all run on the same time
        song_pos = self._song.position_ms() if self.audio_loaded else None
        if song_pos is not None:
            self.game_time = song_pos + self.audio_start_gt
        else:
            self.game_time += dt_real * self._speed() * 1000.0
        if self._loop is not None and self.game_time >= self._loop[1]:
            self._seek(self._loop[0])
            return

        # Auto-start audio when we cross the audio start
        if (self.audio_loaded and not self._song.busy()
                and 0 <= self._audio_ms() < self._song.length_ms):
            self._start_audio()

        # Advance frame cursor
        while self._frame_cursor < len(self.replay.frames):
            f = self.replay.frames[self._frame_cursor]
            if f.t <= self.game_time:
                self.current_keys  = f.keys
                self._frame_cursor += 1
            else:
                break

        # Spawn hit flashes
        while self._flash_idx < len(self.analysis.note_results):
            r = self.analysis.note_results[self._flash_idx]
            if r.note.kind not in (NOTE_DON, NOTE_KAT):
                self._flash_idx += 1
                continue
            check_t = r.hit_time if not r.is_miss else r.note.time
            if check_t <= self.game_time:
                self.flashes.append(HitFlash(int(self.game_time), r.result, r.offset))
                self._flash_idx += 1
            else:
                break

        self.flashes = [f for f in self.flashes if f.alive(int(self.game_time))]

    # ------------------------------------------------------------------
    # Drawing helpers
    # ------------------------------------------------------------------

    def _txt(self, surf, text, x, y, font=None, color=TEXT_COL, anchor="topleft"):
        font = font or self.f_md
        img  = font.render(str(text), True, color)
        rect = img.get_rect(**{anchor: (x, y)})
        surf.blit(img, rect)
        return rect

    def _aa_circle(self, surf, cx, cy, r, color):
        if r < 1:
            return
        pygame.gfxdraw.aacircle(surf, cx, cy, r, color)
        pygame.gfxdraw.filled_circle(surf, cx, cy, r, color)

    def _note_colors(self, kind: str, is_big: bool):
        if kind == NOTE_DON:
            return (DON_BIG_COL if is_big else DON_COL), (255, 230, 190)
        return (KAT_BIG_COL if is_big else KAT_COL), (200, 230, 255)

    # ------------------------------------------------------------------
    # Left column top: gameplay area
    # ------------------------------------------------------------------

    def _draw_gameplay(self, surf):
        """Draw the top-left gameplay section: header bar + lane."""
        col_w = self.vx(COL_SPLIT)
        row_h = self.vy(ROW_SPLIT)

        # -- Song/player header bar (top of gameplay area) --
        hh = self.vy(HEADER_H)
        pygame.draw.rect(surf, PANEL_BG, (0, 0, col_w, hh))
        pygame.draw.line(surf, LINE_COL, (0, hh), (col_w, hh), 1)

        bm, rep = self.beatmap, self.replay
        rate     = rep.mod_rate
        rate_str = f"  {rate:.2f}×" if rate != 1.0 else ""
        title    = f"{bm.artist} - {bm.title}  [{bm.version}]"
        right    = f"{rep.player_name}  {rep.mod_string}{rate_str}"
        title_y = self.vy(8)
        right_x = col_w - self.vs(14)
        self._btn_profile = None
        if self.profile and not self.embedded:   # in the app, the top bar and P do this
            lbl = self.f_sm.render("← Profile  [P]", True, TEXT_COL)
            bh  = min(hh - self.vs(8), lbl.get_height() + self.vs(10))
            btn = pygame.Rect(0, (hh - bh) // 2, lbl.get_width() + self.vs(20), bh)
            btn.right = right_x
            pygame.draw.rect(surf, (50, 50, 75), btn, border_radius=self.vs(4))
            pygame.draw.rect(surf, LINE_COL, btn, 1, border_radius=self.vs(4))
            surf.blit(lbl, lbl.get_rect(center=btn.center))
            self._btn_profile = btn
            right_x = btn.left - self.vs(14)
        right_rect = self._txt(surf, right, right_x, title_y,
                               self.f_md, DIM_TEXT, anchor="topright")
        # Long titles are cut to end before the player name
        max_w = right_rect.left - self.vs(28)
        while self.f_lg.size(title)[0] > max_w and len(title) > 8:
            title = title[:-2].rstrip() + "…"
        self._txt(surf, title, self.vs(14), title_y, self.f_lg)
        notes = []
        if rate != 1.0:
            notes.append(f"Map is {rate:.2f}×: set Speed to {rate:.2f}× to watch it in real time")
        if self.music_missing:
            notes.append("No music: the song file isn't next to the map (lazer keeps songs where only it can find them)")
        if notes:
            self._txt(surf, "   ·   ".join(notes), self.vs(14), self.vy(36), self.f_sm, (255, 180, 50))

        # -- Lane background (only within the gameplay column) --
        cy  = self.vy(LANE_CY)
        lh  = self.vs(LANE_HALF)
        hx  = self.vx(HIT_X)
        lane_rect = pygame.Rect(0, cy - lh - self.vs(12),
                                col_w, lh * 2 + self.vs(24))

        # Drawn in the app palette: the skin's bar images are opaque near-black
        # and hid the hit zone and lane edges.
        pygame.draw.rect(surf, LANE_BG_COL, lane_rect)
        zone_w = int(hx * 1.35)
        pygame.draw.rect(surf, HIT_ZONE_BG, (0, lane_rect.y, zone_w, lane_rect.height))
        pygame.draw.line(surf, LINE_COL, (zone_w, lane_rect.y),
                         (zone_w, lane_rect.bottom - 1), 1)

        pygame.draw.line(surf, LINE_COL, (0, cy - lh), (col_w, cy - lh), 1)
        pygame.draw.line(surf, LINE_COL, (0, cy + lh), (col_w, cy + lh), 1)

        # Clip rolls and notes to the play area (prevent rendering beyond RIGHT_EDGE)
        old_clip = surf.get_clip()
        surf.set_clip(pygame.Rect(0, 0, self.vx(RIGHT_EDGE), self.vy(ROW_SPLIT)))

        if self.portable:
            self._txt(surf, "Portable mode — no beatmap loaded",
                      col_w // 2, cy, self.f_md, DIM_TEXT, anchor="center")
            self._txt(surf, "Playstyle analysis available in the data panel  [D]",
                      col_w // 2, cy + self.vs(28), self.f_sm, (100, 110, 140), anchor="center")
        else:
            self._draw_rolls(surf, cy, lh)
            self._draw_notes(surf, cy, lh)

        surf.set_clip(old_clip)

        # Drum hit zone indicator (drawn on top, not clipped)
        self._draw_drum(surf, hx, cy, lh)

        # Key press indicators — below the lane's dark border
        self._draw_keys(surf, hx, cy + lh + self.vs(48))

        # BPM / time label
        if not self.portable:
            bpm     = self.beatmap.bpm_at(self.game_time)
            bpm_eff = bpm * rate
            bpm_str = (f"{bpm_eff:.0f} BPM" if rate == 1.0
                       else f"{bpm:.0f}×{rate}={bpm_eff:.0f} BPM")
            self._txt(surf, bpm_str, hx, cy + lh + self.vs(8),
                      self.f_sm, DIM_TEXT, anchor="center")

        gt_s  = self.game_time / 1000.0
        tot_s = self.song_end_ms / 1000.0
        self._txt(surf, f"{gt_s:.1f}s / {tot_s:.0f}s",
                  col_w // 2, cy + lh + self.vs(8), self.f_sm, DIM_TEXT, anchor="center")

        # Legend for the note rings (right-aligned under the lane)
        if self.playstyle is not None:
            lx = col_w - self.vs(14)
            ly = cy + lh + self.vs(8) + self.f_xs.get_height() // 2
            for text, col, ring in (("alternation break", BREAK_COL, True),
                                    ("rolled: same hand on a colour change", ROLL_COL_HL, False)):
                img = self.f_xs.render(text, True, DIM_TEXT)
                lx -= img.get_width()
                surf.blit(img, img.get_rect(midleft=(lx, ly)))
                lx -= self.vs(16)
                if ring:
                    pygame.draw.circle(surf, col, (lx, ly), self.vs(6), self.vs(2))
                else:   # a small bracket
                    w, half = self.vs(2), self.vs(8)
                    pygame.draw.line(surf, col, (lx - half, ly + 3), (lx + half, ly + 3), w)
                    pygame.draw.line(surf, col, (lx - half, ly + 3), (lx - half, ly - 3), w)
                    pygame.draw.line(surf, col, (lx + half, ly + 3), (lx + half, ly - 3), w)
                lx -= self.vs(26)

        spd = self._speed()
        if spd != 1.0:
            self._txt(surf, f"{spd:.2f}×",
                      col_w // 2 + self.vx(160), cy + lh + self.vs(8),
                      self.f_sm, GOLD, anchor="center")

    # ------------------------------------------------------------------
    # Rolls / spins
    # ------------------------------------------------------------------

    def _draw_rolls(self, surf, cy, lh):
        for obj in self.beatmap.hit_objects:
            if obj.kind not in (NOTE_ROLL, NOTE_SPIN):
                continue
            x1 = self._note_x(obj.time)
            x2 = self._note_x(obj.end_time)
            if x2 < 0 or x1 > self.vx(RIGHT_EDGE):
                continue
            x_start = max(x1, self.vx(HIT_X))
            w = max(0, x2 - x_start)
            if w == 0:
                continue
            h  = self.vs(34) if obj.kind == NOTE_ROLL else self.vs(44)
            ry = cy - h // 2

            if obj.kind == NOTE_ROLL:
                rs = self.skin.roll_surface(w, h)
                if rs:
                    surf.blit(rs, (x_start, ry))
                else:
                    pygame.draw.rect(surf, (100, 80, 20),
                                     (x_start, ry, w, h), border_radius=self.vs(6))
                    pygame.draw.rect(surf, ROLL_COL,
                                     (x_start, ry, w, h), 2, border_radius=self.vs(6))
            else:
                pygame.draw.rect(surf, (60, 40, 100),
                                 (x_start, ry, w, h), border_radius=self.vs(8))
                pygame.draw.rect(surf, SPIN_COL,
                                 (x_start, ry, w, h), 2, border_radius=self.vs(8))
                self._txt(surf, "DENDEN", x_start + w // 2, cy,
                          self.f_sm, SPIN_COL, anchor="center")

    # ------------------------------------------------------------------
    # Notes
    # ------------------------------------------------------------------

    def _draw_notes(self, surf, cy, lh):
        r_small = self.vs(NOTE_R)
        r_big   = self.vs(NOTE_R_BIG)
        col_px  = self.vx(COL_SPLIT)
        visible = [
            obj for obj in self.beatmap.hit_objects
            if obj.kind in (NOTE_DON, NOTE_KAT)
            and -r_big <= self._note_x(obj.time) <= col_px + r_big
        ]

        labels = []   # (x, text, colour) of every visible note's hit offset
        rings  = []   # (x, radius, colour, width), drawn over all notes so none is hidden
        drawn  = {}   # note time → (x, radius) of visible unhit notes, for the roll brackets
        for obj in reversed(visible):
            x   = self._note_x(obj.time)
            r   = r_big if obj.is_big else r_small
            col, border_col = self._note_colors(obj.kind, obj.is_big)

            res         = self.results_by_time.get(obj.time)
            already_hit = res and not res.is_miss and res.hit_time <= self.game_time

            if already_hit:
                continue   # note is gone after being hit

            sk = self.skin.note_surface(obj.kind, obj.is_big, r * 2)
            if sk:
                surf.blit(sk, (x - r, cy - r))
            else:
                if obj.is_big:
                    self._aa_circle(surf, x, cy, r + self.vs(5), border_col)
                self._aa_circle(surf, x, cy, r, col)
                hi_r = max(1, r - self.vs(10))
                hi_c = tuple(min(255, c + 60) for c in col)
                self._aa_circle(surf, x, cy - r // 5, hi_r, hi_c)

            # Hand overlay: the hand that will hit this note. Alternation breaks (the
            # exceptions) are ringed; every rolled pair gets a bracket under its notes.
            drawn[obj.time] = (x, r)
            hand = self._hand_by_time.get(obj.time)
            if hand is not None:
                in_break = obj.time in self._break_notes
                in_roll  = obj.time in self._roll_notes
                if in_break:
                    rings.append((x, r + self.vs(7), BREAK_COL, self.vs(3)))
                hand_col = BREAK_COL if in_break else ROLL_COL_HL if in_roll else HAND_COLS[hand]
                self._txt(surf, hand.value, x, cy + r + self.vs(14), self.f_md, hand_col,
                          anchor="center")

            if res is not None:
                if res.is_miss:
                    labels.append((x, "miss", MISS_COL))
                elif not math.isnan(res.offset):
                    labels.append((x, f"{res.offset:+.0f}",
                                   H100_COL if res.is_good
                                   else EARLY_COL if res.offset < 0 else LATE_COL))

        for x, radius, col, width in rings:
            pygame.draw.circle(surf, col, (x, cy), radius, width)
        self._draw_roll_brackets(surf, drawn, cy)
        self._draw_offset_labels(surf, sorted(labels), cy)
        self._draw_flashes(surf, cy)

    def _draw_roll_brackets(self, surf, drawn, cy):
        """
        A bracket under the hand letters of each rolled pair (same hand on a colour
        change). Pairs whose first note was already hit are gone with it.
        """
        w, tick = self.vs(2), self.vs(6)
        for a, b in self._roll_pairs:
            if a not in drawn or b not in drawn:
                continue
            (xa, ra), (xb, rb) = drawn[a], drawn[b]
            y = cy + max(ra, rb) + self.vs(30)
            pygame.draw.line(surf, ROLL_COL_HL, (xa, y), (xb, y), w)
            pygame.draw.line(surf, ROLL_COL_HL, (xa, y), (xa, y - tick), w)
            pygame.draw.line(surf, ROLL_COL_HL, (xb, y), (xb, y - tick), w)

    def _draw_offset_labels(self, surf, labels, cy):
        """
        Hit offset (ms) above every note, on a dark pill. Labels that would overlap
        the previous one in a row move up a row, so dense streams stay readable.
        """
        gap    = self.vs(2)
        h      = self.f_off.get_height() + self.vs(2)
        bottom = cy - self.vs(NOTE_R_BIG) - self.vs(6)   # lowest row ends here
        row_right = [-math.inf] * OFFSET_ROWS
        for x, text, col in labels:
            img  = self.f_off.render(text, True, col)
            w    = img.get_width() + self.vs(6)
            left = x - w // 2
            row  = next((i for i, rr in enumerate(row_right) if left >= rr + gap),
                        min(range(OFFSET_ROWS), key=row_right.__getitem__))
            row_right[row] = left + w
            rect = pygame.Rect(left, bottom - (row + 1) * h - row * gap, w, h)
            pygame.draw.rect(surf, OFFSET_BG, rect, border_radius=self.vs(3))
            pygame.draw.rect(surf, col, rect, 1, border_radius=self.vs(3))
            surf.blit(img, img.get_rect(center=rect.center))

    # ------------------------------------------------------------------
    # Hit flashes
    # ------------------------------------------------------------------

    def _draw_flashes(self, surf, cy):
        if not self.flashes:
            return
        flash   = self.flashes[-1]
        gt      = int(self.game_time)
        alpha   = flash.alpha(gt)
        # Left of the hit ring, so it doesn't cover the offset labels above the notes
        right_x = self.vx(HIT_X) - int(self.vs(NOTE_R_BIG) * 0.75) - self.vs(12)

        if flash.result == HIT_300:
            text, col = "300", H300_COL
        elif flash.result == HIT_100:
            text, col = "100", H100_COL
        else:  # HIT_MISS
            text, col = "MISS", MISS_COL

        img = self.f_xl.render(text, True, col)
        img.set_alpha(int(255 * alpha))
        surf.blit(img, img.get_rect(midright=(right_x, cy)))

    # ------------------------------------------------------------------
    # Drum (left edge, half-circle images, large)
    # ------------------------------------------------------------------

    def _draw_drum(self, surf, cx, cy, lh):
        """Draw the hit zone indicator and key-press flashes."""
        nr = int(self.vs(NOTE_R_BIG) * 0.75)

        # Judgment zone ring — sized to match big note radius
        pygame.gfxdraw.aacircle(surf, cx, cy, nr + self.vs(6), ZONE_RING)
        pygame.gfxdraw.aacircle(surf, cx, cy, nr + self.vs(3), (*ZONE_RING, 120))

        # Active key-press flash
        r_flash = max(6, nr // 2)
        any_don = self.current_keys & (KEY_M1 | KEY_K1)
        any_kat = self.current_keys & (KEY_M2 | KEY_K2)

        if any_don:
            # filled inner don flash
            don_col = (*DON_BIG_COL, 200) if (self.current_keys & KEY_M1 and
                                              self.current_keys & KEY_K1) else (*DON_COL, 180)
            pygame.gfxdraw.aacircle(surf, cx, cy, r_flash, don_col)
            pygame.gfxdraw.filled_circle(surf, cx, cy, r_flash, don_col)
        if any_kat:
            # outer kat ring flash
            kat_col = (*KAT_BIG_COL, 200) if (self.current_keys & KEY_M2 and
                                              self.current_keys & KEY_K2) else (*KAT_COL, 170)
            pygame.gfxdraw.aacircle(surf, cx, cy, nr + self.vs(4), kat_col)

    # ------------------------------------------------------------------
    # Key indicators (below lane)
    # ------------------------------------------------------------------

    def _draw_keys(self, surf, cx, ky):
        labels = [
            (KEY_M2, "K", KAT_COL,  cx - self.vs(66)),
            (KEY_M1, "D", DON_COL,  cx - self.vs(22)),
            (KEY_K1, "D", DON_COL,  cx + self.vs(22)),
            (KEY_K2, "K", KAT_COL,  cx + self.vs(66)),
        ]
        kr = self.vs(16)
        for mask, label, color, kx in labels:
            pressed = bool(self.current_keys & mask)
            bg = color if pressed else (50, 55, 75)
            self._aa_circle(surf, kx, ky, kr, bg)
            self._txt(surf, label, kx, ky, self.f_sm,
                      TEXT_COL if pressed else DIM_TEXT, anchor="center")

    # ------------------------------------------------------------------
    # Left column bottom: data area (offset graph + section bars + timeline + controls)
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Tab bar
    # ------------------------------------------------------------------

    _TAB_LABELS = ["Data", "Pattern Analysis", "Key Overlay", "Issues"]

    def _draw_tabs(self, surf):
        col_w = self.vx(COL_SPLIT)
        ty    = self.vy(ROW_SPLIT)
        th    = self.vs(TAB_H)

        # Slight background strip for the tab bar
        pygame.draw.rect(surf, (20, 22, 33), (0, ty, col_w, th))
        pygame.draw.line(surf, LINE_COL, (0, ty), (col_w, ty), 1)

        self._tab_rects = []
        tx = self.vs(TIMELINE_X)
        for i, label in enumerate(self._TAB_LABELS):
            ls  = self.f_md.render(label, True, TEXT_COL)
            tw  = ls.get_width() + self.vs(24)
            rect = pygame.Rect(tx, ty + self.vs(5), tw, th - self.vs(10))

            active = (i == self._active_tab)
            bg_col  = (38, 42, 62) if active else (24, 26, 38)
            bdr_col = ACCENT if active else LINE_COL
            txt_col = TEXT_COL if active else DIM_TEXT

            pygame.draw.rect(surf, bg_col,  rect, border_radius=self.vs(5))
            pygame.draw.rect(surf, bdr_col, rect, 1, border_radius=self.vs(5))

            limg = self.f_md.render(label, True, txt_col)
            surf.blit(limg, limg.get_rect(center=rect.center))

            self._tab_rects.append(rect)
            tx += tw + self.vs(6)

        # Bottom border of tab bar = top of content
        pygame.draw.line(surf, LINE_COL,
                         (0, ty + th), (col_w, ty + th), 1)

    # ------------------------------------------------------------------
    # Data area router
    # ------------------------------------------------------------------

    def _draw_data(self, surf):
        self._draw_tabs(surf)
        if self._active_tab == 0:
            self._draw_data_tab(surf)
        elif self._active_tab == 1:
            self._draw_pattern_tab(surf)
        elif self._active_tab == 2:
            self._draw_key_overlay_tab(surf)
        else:
            self._draw_issues_tab(surf)
        # Every tab: the timeline and controls along the bottom
        _, (tpos, timeline) = self._static_parts()
        surf.blit(timeline, tpos)
        self._draw_timeline_cursor(surf)
        self._draw_controls(surf)

    def _static_parts(self):
        """
        ((pos, image) of the graphs, (pos, image) of the timeline). They don't change
        while playing, so they're drawn once per window size and pasted each frame.
        """
        key = (self.W, self.H)
        if self._graphs_cache is None or self._graphs_cache[0] != key:
            self._graphs_cache = (key, self._render_graphs())
        return self._graphs_cache[1]

    def _draw_data_tab(self, surf):
        (gpos, graphs), _ = self._static_parts()
        surf.blit(graphs, gpos)
        self._draw_hit_ticks(surf)

    def _draw_key_overlay_tab(self, surf):
        """Key presses as in the keyoverlay project."""
        self._draw_key_overlay(surf, self.vy(TAB_CONTENT) + self.vs(10),
                               self._timeline_top() - self.vs(8))

    def _draw_key_overlay(self, surf, top: int, bottom: int):
        """
        One column per key (KDDK): a key box with its press count that lights up while
        held, a bar growing from it while the key is down, and released bars scrolling
        up with their hold time (real ms) inside, fading out at the top.
        """
        kw, kh, sp, cr = (self.vs(v) for v in (KO_KEY_W, KO_KEY_H, KO_SPACING, KO_RADIUS))
        n = len(KO_KEYS)
        width = n * kw + (n - 1) * sp
        x0 = (self.vx(COL_SPLIT) - width) // 2
        key_y = bottom - kh
        hist_top, hist_h = top, key_y - top
        scale = min(self.W / BASE_W, self.H / BASE_H)
        scroll, dur_scale = KO_SCROLL * scale, KO_DUR_SCALE * scale
        fade, min_h = self.vs(KO_FADE_ZONE), self.vs(KO_MIN_BAR_H)
        reach = (hist_h + fade) / scroll            # ms a released bar stays visible
        now, rate = self.game_time, self.replay.mod_rate

        # Bars go on a see-through layer so they can fade; it's blitted on once
        layer = pygame.Surface((width + 2 * self.vs(8), hist_h), pygame.SRCALPHA)
        ox = x0 - self.vs(8)

        def faded(alpha, y):   # full at the key boxes, KO_GRID_FLOOR at the top
            return int(alpha * (KO_GRID_FLOOR + (1 - KO_GRID_FLOOR) * max(0, y) / hist_h))

        # Beat grid under the bars: a fat line on each beat, the following 1/4 lines
        # fainter one by one; all of it fading going up (further back in time)
        for t, pos in beat_ticks(self.beatmap.timing_points, now - hist_h / scroll, now):
            y = int(hist_h - (now - t) * scroll)
            pygame.draw.line(layer, (*TEXT_COL, faded(KO_GRID_ALPHA[pos], y)),
                             (0, y), (layer.get_width(), y), self.vs(2) if pos == 0 else 1)
        # Lane separators in the gaps between columns, fading upward the same way
        seg = max(2, self.vs(6))
        for i in range(1, len(KO_KEYS)):
            sx = x0 + i * (kw + sp) - sp // 2 - ox
            for y in range(0, hist_h, seg):
                pygame.draw.line(layer, (*TEXT_COL, faded(KO_LANE_ALPHA, y + seg)),
                                 (sx, y), (sx, min(hist_h, y + seg) - 1), 1)
        for i, (bit, label) in enumerate(KO_KEYS):
            col = DON_COL if label == "D" else KAT_COL
            cx  = x0 + i * (kw + sp) - ox
            presses, starts = self._presses[bit], self._press_starts[bit]
            first = bisect_right(starts, now - reach - self._longest_hold[bit])
            count = bisect_right(starts, now)
            held_since, fill = None, 0.0
            for down, up in presses[first:count]:
                if up > now:                                    # held right now
                    held_since, fill = down, 1.0
                    continue
                fill = max(fill, 1.0 - (now - up) * KO_DECAY)
                y_bottom = hist_h - (now - up) * scroll         # from the layer's top
                height = max(min_h, min((up - down) * dur_scale, hist_h - 2))
                if y_bottom <= 0:
                    continue
                y_top = y_bottom - height
                alpha = 255
                if y_top < fade:
                    alpha = int(min(255, 255 * y_bottom / max(height + fade * 0.5, 1)))
                draw_top = max(0, y_top)
                dh = int(y_bottom - draw_top)
                if dh < 1 or alpha <= 0:
                    continue
                rect = pygame.Rect(cx, int(draw_top), kw, dh)
                self._ko_bar(layer, rect, col, alpha, self._press_result.get((bit, down)), cr)
                self._ko_duration(layer, rect, (up - down) / rate, alpha)
            if held_since is not None:                          # the live bar, with glow
                lh = int(min((now - held_since) * dur_scale, hist_h - 2))
                if lh >= 1:
                    rect = pygame.Rect(cx, hist_h - lh, kw, lh)
                    for g, ga in ((2, 20), (1, 40)):
                        ex = self.vs(4) * g
                        pygame.draw.rect(layer, (*col, ga), rect.inflate(2 * ex, 2 * ex),
                                         border_radius=min(cr + ex, (lh + 2 * ex) // 2))
                    self._ko_bar(layer, rect, col, 220, self._press_result.get((bit, held_since)), cr)
                    self._ko_duration(layer, rect, (now - held_since) / rate, 255)

            # Key box: tinted while pressed, fading back after release
            box = pygame.Rect(x0 + i * (kw + sp), key_y, kw, kh)
            base = (32, 32, 46)
            pygame.draw.rect(surf, _lerp(base, col, fill * 0.20), box, border_radius=cr)
            pygame.draw.rect(surf, _lerp(tuple(c + 22 for c in base), col, fill * 0.55), box, 1,
                             border_radius=cr)
            self._txt(surf, label, box.centerx, box.centery - self.vs(9), self.f_ko,
                      _lerp((210, 200, 230), (255, 255, 255), fill * 0.22), anchor="center")
            self._txt(surf, str(count), box.centerx, box.bottom - self.vs(7), self.f_xs,
                      (110, 105, 130), anchor="midbottom")
        # Missed notes: a red × in the lanes of their colour, scrolling up with the bars
        lo = bisect_right(self._miss_times, now - hist_h / scroll)
        hi = bisect_right(self._miss_times, now)
        arm = self.vs(9)
        for note in self._miss_notes[lo:hi]:
            y = int(hist_h - (now - note.time) * scroll)
            a = faded(255, y)
            for lane in ((1, 2) if note.kind == NOTE_DON else (0, 3)):
                mx = x0 + lane * (kw + sp) + kw // 2 - ox
                pygame.draw.line(layer, (*MISS_COL, a // 3), (mx - kw // 2 + 2, y), (mx + kw // 2 - 2, y), 1)
                for dx in (-arm, arm):
                    pygame.draw.line(layer, (*MISS_COL, a), (mx - dx, y - arm), (mx + dx, y + arm), self.vs(3))
        surf.blit(layer, (ox, hist_top))

        gap = self.vs(36)
        left = pygame.Rect(self.vx(TIMELINE_X), top, max(0, x0 - gap - self.vx(TIMELINE_X)), bottom - top)
        right_x = x0 + width + gap
        right = pygame.Rect(right_x, top, max(0, self.vx(COL_SPLIT) - self.vs(20) - right_x), bottom - top)
        if left.w >= self.vs(200):
            self._draw_ko_now(surf, left)
        if right.w >= self.vs(200):
            self._draw_ko_log(surf, right)

    def _ko_bar(self, layer, rect, col, alpha, result, cr):
        """A hold bar: the key's colour if the press hit a note, greyed if it hit nothing, outlined for a 100."""
        radius = min(cr, rect.h // 2)
        bar = col if result is not None else _lerp(col, (70, 74, 96), 0.65)
        pygame.draw.rect(layer, (*bar, alpha), rect, border_radius=radius)
        if result == HIT_100:
            pygame.draw.rect(layer, (*H100_COL, alpha), rect, max(2, self.vs(3)), border_radius=radius)

    def _ko_panel(self, surf, rect, title) -> int:
        pygame.draw.rect(surf, PANEL_BG, rect, border_radius=self.vs(8))
        pygame.draw.rect(surf, SEP_COL, rect, 1, border_radius=self.vs(8))
        self._txt(surf, title.upper(), rect.x + self.vs(14), rect.y + self.vs(10), self.f_xs, (90, 100, 145))
        return rect.y + self.vs(32)

    def _draw_ko_now(self, surf, rect):
        """Left of the key overlay: the play so far, at the current time."""
        y = self._ko_panel(surf, rect, "So far")
        x0, right = rect.x + self.vs(14), rect.right - self.vs(14)
        now, rate = self.game_time, self.replay.mod_rate
        n300, n100, nmiss, combo = self._judges.at(now)
        total = n300 + n100 + nmiss
        self._txt(surf, f"{combo}×", x0, y, self.f_xl, TEXT_COL)
        self._txt(surf, "combo", right, y + self.vs(14), self.f_sm, DIM_TEXT, anchor="topright")
        y += self.vs(46)
        acc = (n300 + 0.5 * n100) / total * 100 if total else 100.0
        self._txt(surf, f"{acc:.2f}%", x0, y, self.f_lg, GOLD if acc >= 99.5 else TEXT_COL)
        self._txt(surf, "accuracy", right, y + self.vs(8), self.f_sm, DIM_TEXT, anchor="topright")
        y += self.vs(38)
        cx = x0
        for n, col in ((n300, H300_COL), (n100, H100_COL), (nmiss, MISS_COL if nmiss else DIM_TEXT)):
            img = self.f_md.render(str(n), True, col)
            chip = pygame.Rect(cx, y, img.get_width() + self.vs(16), img.get_height() + self.vs(6))
            pygame.draw.rect(surf, (28, 30, 46), chip, border_radius=self.vs(4))
            pygame.draw.rect(surf, col, chip, 1, border_radius=self.vs(4))
            surf.blit(img, (cx + self.vs(8), y + self.vs(3)))
            cx = chip.right + self.vs(8)
        y += self.vs(44)

        def row(label, value, col=TEXT_COL):
            nonlocal y
            self._txt(surf, label, x0, y, self.f_sm, DIM_TEXT)
            self._txt(surf, value, right, y, self.f_sm, col, anchor="topright")
            y += self.vs(24)

        presses = bisect_right(self._all_downs, now) - bisect_right(self._all_downs, now - 1000 * rate)
        row("Keys per second", f"{presses:.0f}")
        if not self.portable:
            row("BPM", f"{self.beatmap.bpm_at(now) * rate:.0f}")
        timing = self._judges.timing(now)
        if timing is not None:
            ur, mean = timing
            row("UR", f"{ur:.1f}")
            row("Average offset", f"{mean / rate:+.1f} ms  ({'late' if mean > 0 else 'early'})")
        row("Notes left", f"{len(self._judges.results) - total}")

        # The last notes: colour, and the hand that hit each (× = missed)
        recs = self.playstyle.records if self.playstyle is not None else []
        if recs and y + self.vs(60) < rect.bottom:
            y += self.vs(8)
            self._txt(surf, "Last notes", x0, y, self.f_sm, DIM_TEXT)
            y += self.vs(26)
            i = bisect_right([r.time_ms for r in recs], now)
            r_note = self.vs(11)
            n = max(1, (right - x0) // (2 * r_note + self.vs(6)))
            for k, rec in enumerate(recs[max(0, i - n):i]):
                cx = x0 + r_note + k * (2 * r_note + self.vs(6))
                self._aa_circle(surf, cx, y + r_note, r_note, DON_COL if rec.color == "don" else KAT_COL)
                hand = "×" if rec.hand is None else rec.hand.value
                self._txt(surf, hand, cx, y + 2 * r_note + self.vs(4), self.f_xs,
                          MISS_COL if rec.hand is None else HAND_COLS.get(rec.hand, TEXT_COL), anchor="midtop")

    _KEY_NAMES = {KEY_M2: "K left", KEY_M1: "D left", KEY_K1: "D right", KEY_K2: "K right"}

    def _draw_ko_log(self, surf, rect):
        """Right of the key overlay: the latest judgements, and median hold time per key."""
        y = self._ko_panel(surf, rect, "Latest judgements")
        x0, right = rect.x + self.vs(14), rect.right - self.vs(14)
        hold_h = self.vs(26) + 4 * self.vs(22)
        line_h = self.vs(24)
        rows = max(0, (rect.bottom - y - hold_h - self.vs(20)) // line_h)
        for r in reversed(self._judges.last(self.game_time, rows)):
            t = r.hit_time if r.hit_time >= 0 else r.note.time
            secs = t / 1000
            self._txt(surf, f"{int(secs // 60)}:{secs % 60:05.2f}", x0, y, self.f_sm, DIM_TEXT)
            dot = DON_COL if r.note.kind == NOTE_DON else KAT_COL
            self._aa_circle(surf, x0 + self.vs(84), y + self.f_sm.get_height() // 2, self.vs(6), dot)
            keys = " + ".join(name for bit, name in self._KEY_NAMES.items() if r.key_used & bit)
            self._txt(surf, keys or "–", x0 + self.vs(100), y, self.f_sm, TEXT_COL if keys else DIM_TEXT)
            if r.is_miss:
                label, col = "miss", MISS_COL
            else:
                off = r.offset / self.replay.mod_rate
                label = f"{off:+.0f}ms  {'300' if r.is_great else '100'}"
                col = H100_COL if r.is_good else (EARLY_COL if off < 0 else LATE_COL)
            self._txt(surf, label, right, y, self.f_sm, col, anchor="topright")
            y += line_h
        y = rect.bottom - hold_h - self.vs(10)
        pygame.draw.line(surf, SEP_COL, (x0, y - self.vs(8)), (right, y - self.vs(8)), 1)
        self._txt(surf, "Median hold time", x0, y, self.f_sm, DIM_TEXT)
        y += self.vs(26)
        for bit, name in self._KEY_NAMES.items():
            ms = self._hold_median.get(bit)
            self._txt(surf, name, x0, y, self.f_sm, DON_COL if name[0] == "D" else KAT_COL)
            self._txt(surf, "–" if ms is None else f"{ms:.0f}ms", right, y, self.f_sm, TEXT_COL, anchor="topright")
            y += self.vs(22)

    def _ko_duration(self, layer, rect, ms: float, alpha: int):
        if rect.h >= self.vs(14):
            img = self.f_ko_dur.render(f"{ms:.0f}ms" if ms < 1000 else f"{ms / 1000:.2f}s",
                                       True, (255, 255, 255))
            img.set_alpha(alpha)
            layer.blit(img, img.get_rect(center=rect.center))

    def _controls_top(self) -> int:
        return self.vy(TIMELINE_Y + TIMELINE_H) + self.vs(18)

    def _timeline_shift(self) -> int:
        """
        How far the timeline and controls move down from their base position: to the
        bottom of the window, leaving each tab all the room above.
        """
        controls_bottom = self._controls_top() + self.vs(32) + self.vs(24)   # two rows
        return max(0, self.H - self.vs(16) - controls_bottom)

    def _graph_rects(self) -> list[tuple[int, int, int, int]]:
        """
        (x, y, w, h) of the hit error bar, rolling UR and combo graphs: their base
        heights, stretched to fill the Data tab down to the timeline.
        """
        gx, gw = self.vx(TIMELINE_X), self.vx(TIMELINE_W)
        top = self.vy(HIT_ERR_Y)
        gap = self.vs(GRAPH_GAP)
        room = self._timeline_top() - self.vs(10) - top - 2 * gap
        base = (HIT_ERR_H, LOCAL_UR_H, COMBO_G_H)
        rects, y = [], top
        for b in base:
            h = int(room * b / sum(base))
            rects.append((gx, y, gw, h))
            y += h + gap
        return rects

    def _timeline_y(self) -> int:
        """Top of the timeline bar, moved to the bottom of the window."""
        return self.vy(TIMELINE_Y) + self._timeline_shift()

    def _timeline_top(self) -> int:
        """Where the tab content ends and the timeline (with its playhead marker) begins."""
        return self._timeline_y() - self.vs(16)

    def _render_graphs(self):
        """The static Data tab parts, cut from a full-size scratch surface (see _static_parts)."""
        # Explicitly opaque: a plain Surface copies the display's format, which has an
        # alpha channel on Wayland; text drawn into it would punch see-through holes
        scratch = pygame.Surface((self.W, self.H), 0, 32, OPAQUE_MASKS)
        scratch.fill(BG)
        self._draw_hit_error_bar(scratch)
        self._draw_local_ur_graph(scratch)
        self._draw_combo_graph(scratch)
        self._draw_timeline(scratch)
        top = self.vy(TAB_CONTENT)
        bottom = (self._timeline_y() + self.vs(TIMELINE_H) + self.vs(5)
                  + self.f_sm.get_height())   # below the time labels
        split = self._timeline_top()
        parts = []
        for y0, y1 in ((top, split), (split, bottom)):
            # Up to the stats panel: the last time label sticks out past the column
            area = pygame.Rect(0, y0, self.vx(PANEL_X), y1 - y0).clip(scratch.get_rect())
            parts.append((area.topleft, scratch.subsurface(area).copy()))
        return tuple(parts)

    # ------------------------------------------------------------------
    # Hit error bar — horizontal timing distribution (inspired by danser)
    # ------------------------------------------------------------------

    def _hit_error_geometry(self):
        """
        (x, y, w, h of the bar, song offset ms → x). The bar is in real ms with the
        play's own windows (client_windows: with DT/HT, song offsets ÷ rate), and
        spans ±1.3 × the 100 window.
        """
        gx, gy, gw, gh = self._graph_rects()[0]
        _, good_ms = client_windows(self.beatmap, self.replay)
        display_range = max(1.0, good_ms * 1.3)
        rate = self.replay.mod_rate

        def off_to_x(song_offset_ms):
            return gx + int((song_offset_ms / rate / display_range + 1.0) * 0.5 * gw)
        return gx, gy, gw, gh, off_to_x

    def _draw_hit_error_bar(self, surf):
        """The bar's static parts; the hits themselves are _draw_hit_ticks, per frame."""
        gx, gy, gw, gh, off_to_x = self._hit_error_geometry()
        great_ms, good_ms = client_windows(self.beatmap, self.replay)   # real ms
        rate = self.replay.mod_rate

        # Background
        pygame.draw.rect(surf, (18, 20, 32), (gx, gy, gw, gh), border_radius=self.vs(4))

        # Window zones (filled rectangles); off_to_x takes song ms, the windows are real
        good_x0 = off_to_x(-good_ms * rate);  good_x1 = off_to_x(good_ms * rate)
        grt_x0  = off_to_x(-great_ms * rate); grt_x1  = off_to_x(great_ms * rate)
        bar_y   = gy + gh // 4;        bar_h   = gh // 2

        pygame.draw.rect(surf, (40, 65, 40),
                         (good_x0, bar_y, good_x1 - good_x0, bar_h))
        pygame.draw.rect(surf, (20, 55, 20),
                         (grt_x0,  bar_y, grt_x1 - grt_x0,  bar_h))

        # Center line
        cx = off_to_x(0)
        pygame.draw.line(surf, (120, 130, 170), (cx, gy + 4), (cx, gy + gh - 4), 1)

        # Window boundary markers
        for bx, col in [(good_x0, (100, 140, 80)), (good_x1, (100, 140, 80)),
                        (grt_x0,  ( 80, 190, 90)), (grt_x1,  ( 80, 190, 90))]:
            pygame.draw.line(surf, col, (bx, bar_y), (bx, bar_y + bar_h), 1)

        # Average offset marker
        if not math.isnan(self.analysis.mean_offset):
            ax = off_to_x(self.analysis.mean_offset)
            if gx <= ax <= gx + gw:
                pygame.draw.line(surf, GOLD, (ax, gy + 2), (ax, gy + gh - 2), 2)

        # Border
        pygame.draw.rect(surf, LINE_COL, (gx, gy, gw, gh), 1, border_radius=self.vs(4))

        # Labels
        self._txt(surf, "hit error", gx + self.vs(6), gy + self.vs(4), self.f_sm, DIM_TEXT)
        self._txt(surf, f"±{great_ms:g}ms", grt_x0 - self.vs(2),
                  gy + self.vs(4), self.f_sm, (80, 190, 90), anchor="topright")
        self._txt(surf, f"−{good_ms:g}ms", good_x0 + self.vs(2),
                  gy + gh - self.vs(18), self.f_sm, DIM_TEXT)
        self._txt(surf, f"+{good_ms:g}ms", good_x1 - self.vs(2),
                  gy + gh - self.vs(18), self.f_sm, DIM_TEXT, anchor="topright")
        self._txt(surf, f"avg {self.analysis.mean_offset / rate:+.1f}ms",
                  gx + gw - self.vs(6), gy + self.vs(4),
                  self.f_sm, GOLD, anchor="topright")

    def _draw_hit_ticks(self, surf):
        """
        A tick per hit as its note is judged, fading out over HIT_TICK_FADE_S of real
        time (song time ÷ playback speed). Paused, the recent ticks stay; seeking shows
        the hits just before the playhead.
        """
        gx, gy, gw, gh, off_to_x = self._hit_error_geometry()
        mid  = gy + gh // 2
        life = HIT_TICK_FADE_S * 1000.0 * self._speed()   # in song ms
        now  = self.game_time
        lo   = bisect_right(self._mark_times, now - life)
        hi   = bisect_right(self._mark_times, now)
        for t, (offset, result) in zip(self._mark_times[lo:hi], self._marks[lo:hi]):
            alpha = 1.0 - (now - t) / life
            if result == HIT_MISS:
                pygame.gfxdraw.filled_circle(surf, off_to_x(0), gy + self.vs(8), self.vs(3),
                                             (*MISS_COL, int(230 * alpha)))
            elif not math.isnan(offset):
                tx = off_to_x(offset)
                if gx <= tx <= gx + gw:
                    great  = result == HIT_300
                    tick_h = self.vs(14) if great else self.vs(20)
                    col    = (*(H300_COL if great else H100_COL), int(255 * alpha))
                    pygame.gfxdraw.box(surf, pygame.Rect(tx, mid - tick_h // 2,
                                                         max(1, self.vs(2)), tick_h), col)

    # ------------------------------------------------------------------
    # Rolling UR graph — timing consistency over the map
    # ------------------------------------------------------------------

    def _draw_local_ur_graph(self, surf):
        gx, gy, gw, gh = self._graph_rects()[1]

        pygame.draw.rect(surf, (18, 20, 32), (gx, gy, gw, gh), border_radius=self.vs(4))
        pygame.draw.rect(surf, LINE_COL, (gx, gy, gw, gh), 1, border_radius=self.vs(4))

        local_ur = self.analysis.local_ur
        if len(local_ur) < 2:
            self._txt(surf, "rolling UR  (not enough data)", gx + self.vs(6), gy + self.vs(4),
                      self.f_sm, DIM_TEXT)
            return

        global_ur = self.analysis.ur
        max_ur    = max(u for _, u in local_ur) * 1.1 or 1.0
        n_notes   = len(self.analysis.note_results)

        # Overall UR reference line
        ref_y = gy + gh - int(global_ur / max_ur * (gh - self.vs(10))) - self.vs(5)
        ref_y = max(gy + 2, min(gy + gh - 2, ref_y))
        pygame.draw.line(surf, (160, 130, 40),
                         (gx + self.vs(1), ref_y), (gx + gw - self.vs(1), ref_y), 1)

        # UR line
        pts = []
        for ni, ur_val in local_ur:
            px = gx + int(ni / max(1, n_notes - 1) * (gw - 2)) + 1
            py = gy + gh - int(ur_val / max_ur * (gh - self.vs(10))) - self.vs(5)
            py = max(gy + 2, min(gy + gh - 2, py))
            pts.append((px, py))

        if len(pts) >= 2:
            # Color segments green→red based on UR
            for i in range(len(pts) - 1):
                _, ur_val = local_ur[i]
                ratio = min(1.0, ur_val / max(1.0, global_ur * 2))
                r_c = int(80  + 175 * ratio)
                g_c = int(200 - 140 * ratio)
                pygame.draw.line(surf, (r_c, g_c, 60), pts[i], pts[i + 1], max(1, self.vs(1)))

        self._txt(surf, "rolling UR", gx + self.vs(6), gy + self.vs(4), self.f_sm, DIM_TEXT)
        self._txt(surf, f"overall: {global_ur:.1f}",
                  gx + gw - self.vs(6), gy + self.vs(4), self.f_sm, GOLD, anchor="topright")

    # ------------------------------------------------------------------
    # Combo graph — combo progression over time
    # ------------------------------------------------------------------

    def _draw_combo_graph(self, surf):
        gx, gy, gw, gh = self._graph_rects()[2]

        pygame.draw.rect(surf, (18, 20, 32), (gx, gy, gw, gh), border_radius=self.vs(4))
        pygame.draw.rect(surf, LINE_COL, (gx, gy, gw, gh), 1, border_radius=self.vs(4))

        data = self._combo_data
        if not data:
            return

        max_combo = max(c for _, c in data) or 1
        t_min, t_max = data[0][0], data[-1][0]
        t_span = max(1, t_max - t_min)

        # Max combo reference line (dim gold)
        ref_y = gy + self.vs(4)
        pygame.draw.line(surf, (80, 65, 20),
                         (gx + 1, ref_y), (gx + gw - 1, ref_y), 1)

        # Filled area under combo curve
        pts = [(gx, gy + gh)]
        for t, c in data:
            px = gx + int((t - t_min) / t_span * (gw - 2)) + 1
            py = gy + gh - int(c / max_combo * (gh - self.vs(8))) - self.vs(4)
            py = max(gy + 2, min(gy + gh - 2, py))
            pts.append((px, py))
        pts.append((gx + gw, gy + gh))

        if len(pts) >= 3:
            fill = pygame.Surface((gw, gh), pygame.SRCALPHA)
            adj = [(x - gx, y - gy) for x, y in pts]
            pygame.draw.polygon(fill, (80, 160, 255, 35), adj)
            surf.blit(fill, (gx, gy))
            line_pts = pts[1:-1]
            if len(line_pts) >= 2:
                pygame.draw.lines(surf, (80, 160, 255), False, line_pts,
                                  max(1, self.vs(1)))

        # Miss markers (combo resets)
        for r in self.analysis.note_results:
            if r.is_miss and t_span > 0:
                mx = gx + int((r.note.time - t_min) / t_span * (gw - 2)) + 1
                pygame.draw.line(surf, MISS_COL,
                                 (mx, gy + self.vs(4)), (mx, gy + gh - self.vs(4)), 1)

        self._txt(surf, "combo", gx + self.vs(6), gy + self.vs(4), self.f_sm, DIM_TEXT)
        self._txt(surf, f"max {self.replay.max_combo}×",
                  gx + gw - self.vs(6), gy + self.vs(4), self.f_sm, GOLD, anchor="topright")

    # ------------------------------------------------------------------
    # Pattern Analysis tab
    # ------------------------------------------------------------------

    def _draw_pattern_tab(self, surf):
        """Pattern weakness (spec §8.1): this replay, then the player's known weak spots."""
        gx    = self.vx(TIMELINE_X)
        right = gx + self.vx(TIMELINE_W)
        y     = self.vy(TAB_CONTENT) + self.vs(12)
        pt    = self.patterns
        if pt is None:
            self._txt(surf, "No pattern data in portable mode.", gx, y, self.f_md, DIM_TEXT)
            return

        self._txt(surf, "Weak spots in this replay", gx, y, self.f_md, TEXT_COL)
        self._txt(surf, "stream notes · non-300s compared with what your speed predicts",
                  right, y + self.vs(4), self.f_xs, DIM_TEXT, anchor="topright")
        y += self.vs(32)
        if pt.findings:
            for f in pt.findings[:PATTERN_ROWS]:
                y = self._draw_pattern_finding(surf, f, pt, gx, y, right)
        else:
            pos = [c for (b, _), c in pt.stats.cells.items() if b == Breakdown.POSITION]
            self._txt(surf, f"Nothing stands out: {sum(c.observed for c in pos)} non-300s in "
                            f"{sum(c.n for c in pos)} stream notes, spread the way your speed predicts.",
                      gx, y, self.f_sm, H300_COL)
            y += self.vs(26)
        y += self.vs(20)

        self._txt(surf, "Your known weak spots", gx, y, self.f_md, TEXT_COL)
        if pt.baseline_replays is not None:
            self._txt(surf, f"from your {pt.baseline_replays} stored replays · with this replay's numbers",
                      right, y + self.vs(4), self.f_xs, DIM_TEXT, anchor="topright")
        y += self.vs(32)
        if pt.baseline_replays is None:
            self._txt(surf, "No stored pattern data for this player. Build it with [B] in the "
                            "profile view, or python main.py --save-baseline <folder>.",
                      gx, y, self.f_sm, DIM_TEXT)
        elif not pt.known:
            self._txt(surf, "None: no pattern stands out across your stored replays.",
                      gx, y, self.f_sm, H300_COL)
        else:
            for f, cell in pt.known[:PATTERN_ROWS]:
                col_x = self._draw_pattern_key(surf, f.breakdown, f.key, gx, y)
                self._txt(surf, f"usually {f.cell.ratio:.1f}×", col_x, y, self.f_sm,
                          self._ratio_col(f.cell.ratio))
                if cell is None or cell.n == 0:
                    here, here_col = "not in this replay", DIM_TEXT
                else:
                    here = f"this replay: {cell.observed} non-300 vs {cell.expected:.1f} expected in {cell.n} notes"
                    # Coloured by this replay's own evidence: one bad note in ten isn't a pattern
                    here_col = (MISS_COL if poisson_sf(cell.observed, cell.expected) < KNOWN_HERE_ALPHA
                                else H300_COL if cell.observed <= cell.expected else TEXT_COL)
                self._txt(surf, here, col_x + self.vs(130), y, self.f_sm, here_col)
                y += self.vs(28)

    def _ratio_col(self, ratio):
        return MISS_COL if ratio >= 2 else H100_COL

    def _draw_pattern_key(self, surf, breakdown, key, x, y) -> int:
        """A breakdown key in a fixed-width column at text row y; returns the column's right edge."""
        if breakdown == Breakdown.COLOUR:
            r = self.vs(9)
            draw_colour_pattern(surf, key, x + self.vs(2), y + self.f_sm.get_height() // 2, r,
                                DON_COL, KAT_COL, TEXT_COL, DIM_TEXT)
        else:
            self._txt(surf, describe(breakdown, key), x, y, self.f_sm, TEXT_COL)
        return x + self.vs(220)

    def _draw_pattern_finding(self, surf, f, pt, x, y, right) -> int:
        """One flagged key: ratio, counts, peers, and for colour patterns the lead-in hands."""
        col_x = self._draw_pattern_key(surf, f.breakdown, f.key, x, y)
        self._txt(surf, f"{f.cell.ratio:.1f}×", col_x, y, self.f_md, self._ratio_col(f.cell.ratio))
        detail = f"{f.cell.observed} non-300 vs {f.cell.expected:.1f} expected  ·  {f.cell.n} notes"
        detail += ("  ·  not compared: too few other players have data" if f.peer_ratio is None
                   else f"  ·  other players {f.peer_ratio:.1f}×")
        self._txt(surf, detail, col_x + self.vs(70), y + self.vs(2), self.f_sm, DIM_TEXT)
        y += self.vs(26)
        if f.breakdown == Breakdown.COLOUR and not f.key.startswith(START):
            rows = hand_breakdown(pt.stats, f.key)
            if rows:
                text = "lead-in hands:  " + "   ".join(
                    f"{h} {share:.0%}" + (f" {c.ratio:.1f}×" if c.ratio is not None else "")
                    for h, share, c in rows)
                self._txt(surf, text, col_x, y - self.vs(4), self.f_xs, DIM_TEXT)
                y += self.vs(20)
        return y

    # ------------------------------------------------------------------
    # BPM & Stamina tab
    # ------------------------------------------------------------------

    def _draw_bpm_stamina_tab(self, surf):
        gx   = self.vx(TIMELINE_X)
        avail = self.vx(TIMELINE_W)
        y    = self.vy(TAB_CONTENT) + self.vs(10)

        bpm_data, n_reps = self._bpm_acc_data
        # ── BPM Comfortability chart ────────────────────────────────
        # Header row — BPM in data is already effective (DT applied per-replay)
        src_label = (f"aggregated · {n_reps} replays"
                     if n_reps >= 2 else "this replay only")
        self._txt(surf, "BPM Comfortability", gx, y, self.f_md, (200, 205, 230))
        self._txt(surf, src_label,
                  gx + avail, y + self.vs(3),
                  self.f_sm, DIM_TEXT, anchor="topright")
        y += self.vs(22)

        chart_h = self.vs(130)
        chart_w = avail

        if not bpm_data:
            self._txt(surf, "Not enough data", gx + avail // 2, y + chart_h // 2,
                      self.f_md, DIM_TEXT, anchor="center")
        else:
            # Axes background
            pygame.draw.rect(surf, (14, 16, 26),
                             (gx, y, chart_w, chart_h), border_radius=self.vs(4))
            pygame.draw.rect(surf, LINE_COL,
                             (gx, y, chart_w, chart_h), 1, border_radius=self.vs(4))

            # Horizontal guide lines at 90 / 95 / 100%
            for pct in (90, 95, 100):
                gy_line = y + chart_h - int(chart_h * pct / 100)
                pygame.draw.line(surf, (35, 40, 60),
                                 (gx, gy_line), (gx + chart_w, gy_line), 1)
                self._txt(surf, f"{pct}%", gx - self.vs(4), gy_line,
                          self.f_sm, (80, 85, 110), anchor="topright")

            # BPM bars
            bpms     = [d["bpm"] for d in bpm_data]
            accs     = [d["acc"] for d in bpm_data]
            totals   = [d["total"] for d in bpm_data]
            min_bpm  = min(bpms)
            max_bpm  = max(bpms)
            bpm_span = max(max_bpm - min_bpm, 1)

            # bar width: distribute evenly, capped
            n_bars   = len(bpm_data)
            bar_w    = max(4, min(self.vs(18), chart_w // max(1, n_bars) - 2))

            for i, (bpm_eff, acc, total) in enumerate(zip(bpms, accs, totals)):
                bx = gx + int((bpm_eff - min_bpm) / bpm_span * (chart_w - bar_w))
                bh = max(2, int(chart_h * acc / 100))
                bcol = (H300_COL if acc >= 95 else H100_COL if acc >= 85 else MISS_COL)
                # bar
                pygame.draw.rect(surf, tuple(max(0, c - 50) for c in bcol),
                                 (bx, y + chart_h - bh, bar_w, bh),
                                 border_radius=self.vs(2))
                # dot at top
                self._aa_circle(surf, bx + bar_w // 2, y + chart_h - bh,
                                 self.vs(3), bcol)
                # BPM label below chart
                lbl = f"{int(bpm_eff)}"
                self._txt(surf, lbl,
                          bx + bar_w // 2, y + chart_h + self.vs(3),
                          self.f_sm, DIM_TEXT, anchor="center")

        y += chart_h + self.vs(28)

        # ── Stamina: accuracy + UR over song sections ───────────────
        self._txt(surf, "Stamina (accuracy & UR across map)",
                  gx, y, self.f_md, (200, 205, 230))
        y += self.vs(22)

        stats = self.analysis.section_stats
        stam_h = self.vs(100)

        if not stats or len(stats) < 2:
            self._txt(surf, "Not enough sections to display stamina.",
                      gx, y, self.f_sm, DIM_TEXT)
            return

        pygame.draw.rect(surf, (14, 16, 26),
                         (gx, y, avail, stam_h), border_radius=self.vs(4))
        pygame.draw.rect(surf, LINE_COL,
                         (gx, y, avail, stam_h), 1, border_radius=self.vs(4))

        # Guide lines at 90 / 95 / 100% accuracy
        for pct in (90, 95, 100):
            gy_line = y + stam_h - int(stam_h * pct / 100)
            pygame.draw.line(surf, (35, 40, 60),
                             (gx, gy_line), (gx + avail, gy_line), 1)
            self._txt(surf, f"{pct}%", gx - self.vs(4), gy_line,
                      self.f_sm, (80, 85, 110), anchor="topright")

        n      = len(stats)
        seg_w  = avail / n
        max_ur = max((s["ur"] for s in stats), default=1) or 1

        # Accuracy filled polygon
        acc_pts = []
        for i, s in enumerate(stats):
            px = int(gx + (i + 0.5) * seg_w)
            py_pt = y + stam_h - int(stam_h * s["acc"] / 100)
            acc_pts.append((px, py_pt))

        if len(acc_pts) >= 2:
            # filled area under curve
            poly = [(gx, y + stam_h)] + acc_pts + [(gx + avail, y + stam_h)]
            fill_surf = pygame.Surface((avail, stam_h), pygame.SRCALPHA)
            adj_poly  = [(px - gx, py_pt - y) for px, py_pt in poly]
            pygame.draw.polygon(fill_surf, (80, 200, 100, 40), adj_poly)
            surf.blit(fill_surf, (gx, y))
            pygame.draw.lines(surf, (80, 200, 100), False, acc_pts, 2)

        # UR dots
        for i, s in enumerate(stats):
            px = int(gx + (i + 0.5) * seg_w)
            ur_frac = min(1.0, s["ur"] / (max_ur * 1.1))
            py_pt  = y + int(stam_h * ur_frac)
            self._aa_circle(surf, px, py_pt, self.vs(3), GOLD)

        # Legend
        leg_y = y + stam_h + self.vs(4)
        self._txt(surf, "acc ▬", gx, leg_y, self.f_sm, (80, 200, 100))
        self._txt(surf, "UR ●",  gx + self.vs(50), leg_y, self.f_sm, GOLD)

        # Section count label (time extent)
        total_ms  = self.beatmap.total_length_ms if hasattr(self.beatmap, "total_length_ms") \
                    else (stats[-1]["end"] if stats else 0)
        self._txt(surf, f"{n} sections · {total_ms/1000:.0f}s",
                  gx + avail, leg_y, self.f_sm, DIM_TEXT, anchor="topright")

    # ------------------------------------------------------------------
    # Timeline
    # ------------------------------------------------------------------

    def _draw_timeline(self, surf):
        tx = self.vx(TIMELINE_X)
        ty = self._timeline_y()
        tw = self.vx(TIMELINE_W)
        th = self.vs(TIMELINE_H)

        pygame.draw.rect(surf, TIMELINE_BG,
                         (tx - self.vs(4), ty - self.vs(5),
                          tw + self.vs(8), th + self.vs(10)))
        pygame.draw.rect(surf, LINE_COL, (tx, ty, tw, th), 1,
                         border_radius=self.vs(4))

        # Hit result dots
        for r in self.analysis.note_results:
            if r.note.kind not in (NOTE_DON, NOTE_KAT):
                continue
            rx = self._timeline_x(r.note.time)
            if r.is_miss:
                col, h = (*MISS_COL, 255), th
            elif r.is_good:
                col, h = (*H100_COL, 200), th // 2
            else:
                col, h = (*H300_COL, 120), th // 4
            s = pygame.Surface((max(1, self.vs(2)), h), pygame.SRCALPHA)
            s.fill(col)
            surf.blit(s, (rx, ty + (th - h) // 2))

        # Problem markers
        for p in self.analysis.problems:
            px  = self._timeline_x(p.start_ms)
            col = {"miss_cluster": MISS_COL, "high_ur": H100_COL,
                   "timing_drift": (180, 160, 255)}.get(p.kind, GOLD)
            pygame.draw.line(surf, col,
                             (px, ty - self.vs(6)), (px, ty + th + self.vs(6)), 2)

        # Alternation breaks: tall + bright when they cost accuracy, short + dim otherwise
        if self.playstyle:
            for p in self.playstyle.problems:
                if p.kind != "alt_break":
                    continue
                px = self._timeline_x(p.start_ms)
                if p.severity >= BREAK_SEVERITY_COSTLY:
                    pygame.draw.line(surf, BREAK_COL,
                                     (px, ty - self.vs(6)), (px, ty + th + self.vs(6)), 2)
                else:
                    pygame.draw.line(surf, BREAK_DIM,
                                     (px, ty + th - self.vs(10)), (px, ty + th + self.vs(4)), 1)

        # Time labels
        for frac in [0, 0.25, 0.5, 0.75, 1.0]:
            t  = frac * self.song_end_ms
            lx = tx + int(frac * tw)
            self._txt(surf, f"{t/1000:.0f}s", lx, ty + th + self.vs(5),
                      self.f_sm, DIM_TEXT, anchor="center")

    def _loop_key(self):
        """L: mark the loop's start, then its end (the loop starts), then clear it."""
        if self._loop is not None:
            self._loop = None
        elif self._loop_mark is None:
            self._loop_mark = self.game_time
        elif self.game_time > self._loop_mark + 200:
            self._loop, self._loop_mark = (self._loop_mark, self.game_time), None
        else:   # the end before the start: start again from here
            self._loop_mark = self.game_time

    def _draw_timeline_cursor(self, surf):
        """The playhead and the A-B loop: the parts of the timeline that change."""
        tx, ty = self.vx(TIMELINE_X), self._timeline_y()
        tw, th = self.vx(TIMELINE_W), self.vs(TIMELINE_H)
        if self._loop is not None or self._loop_mark is not None:
            a = self._loop[0] if self._loop else self._loop_mark
            b = self._loop[1] if self._loop else self.game_time
            ax, bx = self._timeline_x(a), max(self._timeline_x(a) + 2, self._timeline_x(b))
            band = pygame.Surface((bx - ax, th + self.vs(16)), pygame.SRCALPHA)
            band.fill((*ACCENT, 60 if self._loop else 30))
            surf.blit(band, (ax, ty - self.vs(8)))
            for x in (ax, bx) if self._loop else (ax,):
                pygame.draw.line(surf, ACCENT, (x, ty - self.vs(8)), (x, ty + th + self.vs(8)), 2)
            secs = lambda ms: f"{int(ms // 60000)}:{ms / 1000 % 60:04.1f}"
            text = (f"↔ loop {secs(a)}–{secs(b)}   [L] stop" if self._loop
                    else f"loop from {secs(a)}: press [L] at the end")
            self._txt(surf, text, ax, ty - self.vs(26), self.f_xs, ACCENT)
        cx = max(tx, min(tx + tw, self._timeline_x(self.game_time)))
        pygame.draw.line(surf, TEXT_COL, (cx, ty - self.vs(8)), (cx, ty + th + self.vs(8)), 2)
        pygame.draw.polygon(surf, TEXT_COL, [
            (cx - self.vs(6), ty - self.vs(14)),
            (cx + self.vs(6), ty - self.vs(14)),
            (cx, ty - self.vs(6))])

    # ------------------------------------------------------------------
    # Controls (below timeline in data area)
    # ------------------------------------------------------------------

    def _draw_controls(self, surf):
        y0   = self._controls_top() + self._timeline_shift()
        row1 = y0
        row2 = row1 + self.vs(32)
        btn_h = self.vs(24)
        pad   = self.vs(8)

        # --- Play / Pause button ---
        lbl_pp  = "► Play" if not self.playing else "|| Pause"
        pp_s    = self.f_md.render(lbl_pp, True, TEXT_COL)
        pp_w    = pp_s.get_width() + pad * 2
        pp_rect = pygame.Rect(self.vx(TIMELINE_X), row1, pp_w, btn_h)
        pygame.draw.rect(surf, (50, 110, 70) if self.playing else (55, 55, 80),
                         pp_rect, border_radius=self.vs(5))
        pygame.draw.rect(surf, LINE_COL, pp_rect, 1, border_radius=self.vs(5))
        surf.blit(pp_s, (pp_rect.x + pad, pp_rect.y + (btn_h - pp_s.get_height()) // 2))
        self._btn_play = pp_rect

        def _spd_group(x, label, value, fmt, color, dn_key, up_key):
            """Draw a labeled − value + button group; returns (dn_rect, up_rect, right_x)."""
            lbl_s = self.f_sm.render(label, True, DIM_TEXT)
            surf.blit(lbl_s, (x, row1 + (btn_h - lbl_s.get_height()) // 2))
            x += lbl_s.get_width() + self.vs(6)

            dn_s    = self.f_md.render("−", True, TEXT_COL)
            dn_rect = pygame.Rect(x, row1, self.vs(26), btn_h)
            pygame.draw.rect(surf, (50, 50, 75), dn_rect, border_radius=self.vs(4))
            pygame.draw.rect(surf, LINE_COL, dn_rect, 1, border_radius=self.vs(4))
            surf.blit(dn_s, (dn_rect.x + (dn_rect.w - dn_s.get_width()) // 2,
                             dn_rect.y + (btn_h - dn_s.get_height()) // 2))

            val_s = self.f_md.render(fmt.format(value), True, color)
            vx    = dn_rect.right + self.vs(6)
            surf.blit(val_s, (vx, row1 + (btn_h - val_s.get_height()) // 2))

            up_s    = self.f_md.render("+", True, TEXT_COL)
            up_rect = pygame.Rect(vx + val_s.get_width() + self.vs(6), row1,
                                  self.vs(26), btn_h)
            pygame.draw.rect(surf, (50, 50, 75), up_rect, border_radius=self.vs(4))
            pygame.draw.rect(surf, LINE_COL, up_rect, 1, border_radius=self.vs(4))
            surf.blit(up_s, (up_rect.x + (up_rect.w - up_s.get_width()) // 2,
                             up_rect.y + (btn_h - up_s.get_height()) // 2))
            return dn_rect, up_rect, up_rect.right

        # Playback speed
        spd = self._speed()
        spd_col = GOLD if spd != 1.0 else TEXT_COL
        sx = pp_rect.right + self.vs(18)
        self._btn_spd_dn, self._btn_spd_up, sx = _spd_group(
            sx, "Speed", spd, "{:.2f}×", spd_col, None, None)

        sx += self.vs(22)

        # Scroll speed
        scr = self._scroll_speed
        scr_col = ACCENT if scr != 1.5 else DIM_TEXT
        self._btn_scr_dn, self._btn_scr_up, sx = _spd_group(
            sx, "Scroll", scr, "{:.1f}×", scr_col, None, None)

        # Keyboard hint (right-aligned within the left column): the essentials; F1 lists them all
        p_hint = "   [P] profile" if self.profile else ""
        hints = f"[Space] play   [←/→] seek   [L] loop   [I] issues{p_hint}   [F1] all keys"
        self._txt(surf, hints,
                  self.vx(COL_SPLIT) - self.vs(14), row1,
                  self.f_sm, DIM_TEXT, anchor="topright")

        # --- Volume sliders (row 2): music and hitsounds ---
        x = self.vx(TIMELINE_X)
        sl_w, sl_h = self.vx(200), self.vs(10)
        sl_y = row2 + self.vs(4)
        for key, name in VOLUME_SLIDERS:
            lbl = self.f_sm.render(name, True, DIM_TEXT)
            surf.blit(lbl, (x, row2 + (sl_h - lbl.get_height()) // 2))
            sl_x = x + lbl.get_width() + self.vs(10)
            level = self._volumes[key]
            pygame.draw.rect(surf, (50, 55, 80),
                             pygame.Rect(sl_x, sl_y, sl_w, sl_h), border_radius=self.vs(5))
            fw = int(sl_w * level)
            if fw > 0:
                pygame.draw.rect(surf, ACCENT,
                                 pygame.Rect(sl_x, sl_y, fw, sl_h), border_radius=self.vs(5))
            self._aa_circle(surf, sl_x + fw, sl_y + sl_h // 2, self.vs(9), TEXT_COL)
            pct = self.f_sm.render(f"{round(level * 100)}%", True, DIM_TEXT)
            surf.blit(pct, (sl_x + sl_w + self.vs(8), row2 + (sl_h - pct.get_height()) // 2))
            self._vol_rects[key] = pygame.Rect(sl_x - self.vs(9), sl_y - self.vs(7),
                                               sl_w + self.vs(18), sl_h + self.vs(14))
            x = sl_x + sl_w + self.vs(8) + self.f_sm.size("100%")[0] + self.vs(28)

    def _save_settings(self):
        """Volumes and scroll speed are kept for next time (config.txt)."""
        cfg.update({"music_volume": f"{self._volumes['music']:.2f}", "hit_volume": f"{self._volumes['hits']:.2f}",
                    "scroll_speed": f"{self._scroll_speed:g}"})

    def _set_volume_from_x(self, key: str, mx: int):
        rect = self._vol_rects[key]
        sl_x, sl_w = rect.x + self.vs(9), rect.w - self.vs(18)
        self._volumes[key] = max(0.0, min(1.0, (mx - sl_x) / max(1, sl_w)))
        self._apply_volume()

    # ------------------------------------------------------------------
    # Right column: statistics panel
    # ------------------------------------------------------------------

    def _draw_stats_panel(self, surf):
        px = self.vx(PANEL_X)
        py = self.vy(PANEL_Y)
        pw = self.vx(PANEL_W)
        ph = self.vy(PANEL_H)

        # Vertical divider
        pygame.draw.line(surf, LINE_COL, (self.vx(COL_SPLIT), 0),
                         (self.vx(COL_SPLIT), self.H), 1)

        # Panel background
        r = pygame.Rect(px, py, pw, ph)
        pygame.draw.rect(surf, PANEL_BG, r, border_radius=self.vs(6))
        pygame.draw.rect(surf, LINE_COL, r, 1, border_radius=self.vs(6))

        an, rep, bm = self.analysis, self.replay, self.beatmap
        x0    = px + self.vs(18)
        right = px + pw - self.vs(18)
        y     = py + self.vs(16)
        row_h = self.vs(22)

        def row(label, val, vc=TEXT_COL):
            nonlocal y
            self._txt(surf, label, x0, y, self.f_sm, DIM_TEXT)
            self._txt(surf, val, right, y, self.f_sm, vc, anchor="topright")
            y += row_h

        def sep():
            nonlocal y
            y += self.vs(5)
            pygame.draw.line(surf, SEP_COL, (x0, y), (right, y), 1)
            y += self.vs(8)

        def section(title):
            nonlocal y
            self._txt(surf, title.upper(), x0, y, self.f_sm, (90, 100, 145))
            y += self.vs(20)

        # ── Hero: score + grade ──────────────────────────────────────
        grade, g_col = self._grade()
        score_str = f"{rep.score:,}"
        self._txt(surf, score_str, x0, y, self.f_xl, TEXT_COL)
        self._txt(surf, grade, right, y, self.f_xl, g_col, anchor="topright")
        y += self.vs(38)

        # Acc / combo on one line
        acc_col = GOLD if rep.accuracy >= 99.5 else TEXT_COL
        self._txt(surf, f"{rep.accuracy:.2f}%", x0, y, self.f_lg, acc_col)
        self._txt(surf, f"{rep.max_combo}×", right, y, self.f_lg, DIM_TEXT, anchor="topright")
        y += self.vs(30)

        # 300 / 100 / miss chips
        chip_labels = [
            (str(rep.n300), H300_COL),
            (str(rep.n100), H100_COL),
            (str(rep.nmiss), MISS_COL if rep.nmiss else DIM_TEXT),
        ]
        cx = x0
        for chip_txt, chip_col in chip_labels:
            cs = self.f_md.render(chip_txt, True, chip_col)
            cw = cs.get_width() + self.vs(16)
            ch = cs.get_height() + self.vs(6)
            pygame.draw.rect(surf, (28, 30, 46),
                             pygame.Rect(cx, y, cw, ch), border_radius=self.vs(4))
            pygame.draw.rect(surf, chip_col,
                             pygame.Rect(cx, y, cw, ch), 1, border_radius=self.vs(4))
            surf.blit(cs, (cx + self.vs(8), y + self.vs(3)))
            cx += cw + self.vs(8)
        y += self.vs(28) + self.vs(6)

        # Player / date / profile badge
        self._txt(surf, rep.player_name, x0, y, self.f_md, TEXT_COL)
        self._txt(surf, self._replay_date(), right, y, self.f_sm, DIM_TEXT, anchor="topright")
        y += self.vs(22)

        if self.profile:
            n_reps = len(self.profile.get("replays", []))
            aliases = self.profile.get("aliases", [])
            badge_txt  = f"Profile  ·  {n_reps} replay{'s' if n_reps != 1 else ''}"
            badge_surf = self.f_sm.render(badge_txt, True, ACCENT)
            bw = badge_surf.get_width() + self.vs(14)
            bh = badge_surf.get_height() + self.vs(6)
            pygame.draw.rect(surf, (24, 36, 56),
                             pygame.Rect(x0, y, bw, bh), border_radius=self.vs(4))
            pygame.draw.rect(surf, ACCENT,
                             pygame.Rect(x0, y, bw, bh), 1, border_radius=self.vs(4))
            surf.blit(badge_surf, (x0 + self.vs(7), y + self.vs(3)))
            if len(aliases) > 1:
                alias_str = "aka " + ", ".join(a for a in aliases if a != self.profile["display_name"])
                self._txt(surf, alias_str, x0 + bw + self.vs(10), y + self.vs(3),
                          self.f_sm, DIM_TEXT)
            y += bh + self.vs(6)

        self._txt(surf, f"{bm.artist} – {bm.title}", x0, y, self.f_sm, DIM_TEXT)
        y += self.vs(18)
        self._txt(surf, f"[{bm.version}]  mapped by {bm.creator}", x0, y, self.f_sm, DIM_TEXT)
        y += self.vs(20)

        sep()

        # ── Timing ───────────────────────────────────────────────────
        if not self.portable:
          section("Timing")
          # Coloured against the player's own usual UR: better, about usual, or worse
          usual = self._usual_ur
          ur_col = (TEXT_COL if usual is None else H300_COL if an.ur <= usual
                    else H100_COL if an.ur > usual * 1.15 else TEXT_COL)
          row("UR", f"{an.ur:.1f}" + (f"    usual {usual:.1f}" if usual is not None else ""), ur_col)
          row("Avg offset",     f"{an.mean_offset:+.1f} ms",
              H100_COL if abs(an.mean_offset) > 12 else TEXT_COL)
          row("Early rate",     f"{an.early_rate*100:.0f}%")
          row("Hit windows",    "  /  ".join(f"±{w:g} ms" for w in client_windows(bm, rep)))
          od = bm.adjusted_od(rep.mods)   # with HR/EZ
          od_txt = f"{od:.2f}".rstrip("0").rstrip(".") if od != int(od) else f"{od:.1f}"   # 8.0, 7.2, 7.42
          if rep.mod_rate != 1.0:
              rate_mod = "NC" if "NC" in rep.mod_string else "DT" if rep.mod_rate > 1 else "HT"
              od_txt += f"  ({rate_mod} ≈ {rate_adjusted_od(od, rep.mod_rate):.2f})"
          row("OD", od_txt)

        sep()

        # ── Key Usage ────────────────────────────────────────────────
        section("Key Usage")
        kc = self._key_counts
        # Order: M2 (left kat), M1 (left don), K1 (right don), K2 (right kat)
        keys_order = [
            (KEY_M2, "K", KAT_COL),
            (KEY_M1, "D", DON_COL),
            (KEY_K1, "D", DON_COL),
            (KEY_K2, "K", KAT_COL),
        ]
        total_k = sum(kc.get(k, 0) for k, _, _ in keys_order) or 1
        max_k   = max(kc.values()) or 1
        gap     = self.vs(6)
        bar_w   = (right - x0 - gap * 3) // 4
        bar_max_h = self.vs(40)
        kx = x0
        for key_mask, key_label, key_col in keys_order:
            cnt  = kc.get(key_mask, 0)
            bh   = max(2, int(cnt / max_k * bar_max_h))
            slot = pygame.Rect(kx, y, bar_w, bar_max_h)
            pygame.draw.rect(surf, (28, 30, 46), slot, border_radius=self.vs(4))
            pygame.draw.rect(surf, tuple(int(c * 0.75) for c in key_col),
                             (kx, y + bar_max_h - bh, bar_w, bh), border_radius=self.vs(4))
            self._txt(surf, f"{cnt / total_k:.0%}", slot.centerx, slot.bottom - self.vs(4),
                      self.f_sm, (255, 255, 255), anchor="midbottom")
            self._txt(surf, f"{key_label}  {cnt}", slot.centerx, slot.bottom + self.vs(3),
                      self.f_xs, key_col, anchor="midtop")
            kx += bar_w + gap
        y += bar_max_h + self.vs(3) + self.f_xs.get_linesize()
        left = kc.get(KEY_M2, 0) + kc.get(KEY_M1, 0)
        self._txt(surf, f"left hand {left / total_k:.0%}  ·  right hand {1 - left / total_k:.0%}",
                  x0, y + self.vs(2), self.f_xs, DIM_TEXT)
        y += self.f_xs.get_linesize() + self.vs(6)
        sep()

        # ── Playstyle (spec §4/§5) ───────────────────────────────────
        section("Playstyle")
        ps = self.playstyle
        if ps is None:
            row("No playstyle data", "")
        else:
            mine, base = ps.profile, ps.baseline
            off = base is not None and main_style(mine) != main_style(base)
            self._txt(surf, playstyle_label(mine), x0, y, self.f_md, GOLD if off else ACCENT)
            y += self.vs(26)
            usual = (f"usually  {playstyle_label(base)}" if base
                     else "no stored profile  (python main.py --save-baseline …)")
            self._txt(surf, usual, x0, y, self.f_sm, DIM_TEXT)
            y += self.vs(24)

            def pct(v, digits=0):
                return "n/a" if v is None else f"{v:.{digits}%}"

            # (label, attr, digits, rule) — a metric turns red when it lands on the
            # other side of its §4.3 rule than the player's usual value does
            metrics = [
                ("Colour-change rolls",   "colour_change_roll_rate",  1, lambda v: v >= ROLL_RATE),
                ("Alternation over 110ms", "gap_alt_rate",            0, lambda v: v >= FULL_ALT_GAP_ALT),
                ("Alternation 75–110ms",  "transition_band_alt_rate", 0, lambda v: v < SINGLETAP_BAND_ALT),
                ("Slow notes on R hand",  "slow_right_hand_share",    0, None),
            ]
            for name, attr, digits, rule in metrics:
                mv = getattr(mine, attr)
                bv = getattr(base, attr) if base else None
                val = pct(mv, digits) + (f"    usual {pct(bv, digits)}" if base else "")
                flipped = (rule is not None and mv is not None and bv is not None
                           and rule(mv) != rule(bv))
                row(name, val, MISS_COL if flipped else TEXT_COL)

            def start(p):
                return "n/a" if p.start_hand is None else f"{p.start_hand.value} {p.start_hand_bias:.0%}"
            flipped = (base is not None and mine.start_hand and base.start_hand
                       and mine.start_hand != base.start_hand
                       and min(mine.start_hand_bias, base.start_hand_bias) >= MAIN_HAND_BIAS)
            row("Stream start hand", start(mine) + (f"    usual {start(base)}" if base else ""),
                MISS_COL if flipped else TEXT_COL)

            breaks = [p for p in ps.problems if p.kind == "alt_break"]
            if base is not None:
                costly = sum(p.severity >= BREAK_SEVERITY_COSTLY for p in breaks)
                row("Alternation breaks", f"{len(breaks)}    ({costly} costly)",
                    BREAK_COL if costly else TEXT_COL)
        sep()

        # ── Section Breakdown ────────────────────────────────────────
        if not self.portable:
            section("Accuracy by section")
            graph_h = self.vs(64)
            self._draw_section_graph(surf, x0, y, pw - self.vs(36), graph_h)
            y += graph_h + self.vs(20)
            sep()

        # ── Issues: a summary; the Issues tab has the details ────────
        section("Issues")
        self._draw_issue_summary(surf, x0, y, right, py + ph - self.vs(12))

    def _draw_gauge(self, surf, x, y, w, h, value, lo=0.0, hi=1.0,
                    left_label="", right_label="", marker_col=None):
        """Horizontal filled gauge with a marker dot and optional end labels."""
        if marker_col is None:
            marker_col = (220, 180, 60)
        pygame.draw.rect(surf, (22, 24, 38), (x, y, w, h), border_radius=self.vs(3))
        pygame.draw.rect(surf, LINE_COL,     (x, y, w, h), 1, border_radius=self.vs(3))
        frac = max(0.0, min(1.0, (value - lo) / max(hi - lo, 1e-9)))
        fill_w = max(self.vs(2), int(w * frac))
        t   = frac
        col = (int(220 * (1 - t) + 80 * t), int(80 * (1 - t) + 220 * t), 60)
        pygame.draw.rect(surf, col, (x, y, fill_w, h), border_radius=self.vs(3))
        mx = x + int(w * frac)
        self._aa_circle(surf, mx, y + h // 2, self.vs(3), marker_col)
        if left_label:
            self._txt(surf, left_label,  x + self.vs(4), y + h // 2,
                      self.f_xs, (0, 0, 0), anchor="midleft")
        if right_label:
            self._txt(surf, right_label, x + w - self.vs(4), y + h // 2,
                      self.f_xs, (0, 0, 0), anchor="midright")

    def _draw_section_graph(self, surf, x, y, w, h):
        """
        Accuracy per eighth of the map: bar height and colour on a scale from just
        below the worst section to 100%, the section being played outlined. Click a
        bar to jump there.
        """
        self._section_rects = []
        stats = self.analysis.section_stats
        if not stats:
            return
        lo = max(0.0, min(99.0, math.floor(min(st["acc"] for st in stats)) - 1.0))
        gap = self.vs(4)
        bw = (w - gap * (len(stats) - 1)) // len(stats)
        label_h = self.f_xs.get_height()
        bar_h = h - label_h - self.vs(4)
        for i, st in enumerate(stats):
            bx = x + i * (bw + gap)
            frac = (st["acc"] - lo) / (100.0 - lo)
            t = max(0.0, min(1.0, frac))
            col = (int(230 * (1 - t) + 80 * t), int(80 * (1 - t) + 220 * t), int(70 * (1 - t) + 110 * t))
            bh = max(self.vs(3), int(bar_h * frac))
            slot = pygame.Rect(bx, y + label_h + self.vs(4), bw, bar_h)
            pygame.draw.rect(surf, (28, 30, 46), slot, border_radius=self.vs(3))
            pygame.draw.rect(surf, col, (bx, slot.bottom - bh, bw, bh), border_radius=self.vs(3))
            if st["start"] <= self.game_time < st["end"]:
                pygame.draw.rect(surf, TEXT_COL, slot.inflate(self.vs(4), self.vs(4)), 1,
                                 border_radius=self.vs(4))
            self._txt(surf, f"{st['acc']:.1f}", slot.centerx, y, self.f_xs,
                      MISS_COL if st["nmiss"] else DIM_TEXT, anchor="midtop")
            self._section_rects.append((slot, st["start"]))
        self._txt(surf, f"accuracy per eighth of the map, {lo:g}–100%  ·  click to jump  ·  red = has a miss",
                  x, y + h + self.vs(4), self.f_xs, DIM_TEXT)

    # Issue kinds: (name, icon, colour)
    ISSUE_KINDS = {
        "miss_cluster":    ("Misses",       "●", MISS_COL),
        "hundred_cluster": ("100 clusters", "○", H100_COL),
        "high_ur":         ("UR spikes",    "≈", (255, 160, 90)),
        "alt_break":       ("Alt breaks",   "×", BREAK_COL),
        "off_style":       ("Off-style",    "≠", GOLD),
        "timing_drift":    ("Timing",       "→", (180, 160, 255)),
    }
    _WHOLE_REPLAY = WHOLE_REPLAY_KINDS

    def _issue_list(self) -> list:
        """The Issues tab's list under the current filter. Minor alternation breaks only under Alt breaks."""
        if self._issue_filter is None:
            return self._issues
        out = [p for p in self._issues if p.kind == self._issue_filter]
        if self._issue_filter == "alt_break":
            out = sorted(out + self._minor_breaks, key=lambda p: p.start_ms)
        return out

    def _open_issues(self, kind=None, index=0):
        self._active_tab = ISSUES_TAB
        self._issue_filter = kind
        self._issue_sel = index
        self.problem_scroll = 0

    def open_issue_at(self, start_ms: float):
        """The Issues tab at the issue starting at start_ms (as the desk lists it), else just seek there."""
        i = next((i for i, p in enumerate(self._issues) if p.start_ms == start_ms), None)
        if i is None:
            self._seek(max(0.0, start_ms - 1500.0))
            return
        self._open_issues(None, i)
        self._select_issue(i)

    def _select_issue(self, index: int, seek: bool = True):
        issues = self._issue_list()
        if not issues:
            return
        self._issue_sel = max(0, min(len(issues) - 1, index))
        if self._issue_sel < self.problem_scroll:
            self.problem_scroll = self._issue_sel
        elif self._issue_sel >= self.problem_scroll + self._issue_rows:
            self.problem_scroll = self._issue_sel - self._issue_rows + 1
        p = issues[self._issue_sel]
        if seek and p.kind not in self._WHOLE_REPLAY:
            self._seek(max(0.0, p.start_ms - 1500.0))

    @staticmethod
    def _clock(ms: float, decimals: int = 0) -> str:
        secs = max(0.0, ms) / 1000
        return f"{int(secs // 60)}:{secs % 60:0{3 + decimals if decimals else 2}.{decimals}f}"

    def _draw_issue_summary(self, surf, x, y, right, bottom):
        """Side panel: issue counts per kind; click one to open it in the Issues tab."""
        self._issue_rects = []
        counts = Counter(p.kind for p in self._issues)
        if not counts and not self._minor_breaks:
            self._txt(surf, "No significant issues.", x, y, self.f_sm, H300_COL)
            return
        row_h = self.vs(26)
        for kind, (name, icon, col) in self.ISSUE_KINDS.items():
            n = counts.get(kind, 0) + (len(self._minor_breaks) if kind == "alt_break" else 0)
            if not n or y + row_h > bottom - self.vs(20):
                continue
            rect = pygame.Rect(x - self.vs(6), y - self.vs(2), right - x + self.vs(12), row_h - self.vs(2))
            if rect.collidepoint(self._mouse_pos()):
                pygame.draw.rect(surf, (32, 36, 54), rect, border_radius=self.vs(4))
            self._txt(surf, icon, x, y, self.f_sm, col)
            self._txt(surf, name, x + self.vs(24), y, self.f_sm, TEXT_COL)
            first = next((p for p in self._issues if p.kind == kind), None)
            detail = f"{counts.get(kind, 0)}" + (f"  +{len(self._minor_breaks)} minor" if kind == "alt_break"
                                                  and self._minor_breaks else "")
            if first is not None and kind not in self._WHOLE_REPLAY:
                detail += f"    first at {self._clock(first.start_ms)}"
            self._txt(surf, detail, right, y, self.f_sm, col, anchor="topright")
            self._issue_rects.append((rect, kind))
            y += row_h
        self._txt(surf, "click one, or press [I], for the Issues tab", x, y + self.vs(4), self.f_xs, DIM_TEXT)

    def _draw_issues_tab(self, surf):
        """Issues tab: filter chips, the list, and the selected issue's details."""
        self._issue_chip_rects, self._issue_list_rects, self._issue_btns = [], [], {}
        gx = self.vx(TIMELINE_X)
        right = gx + self.vx(TIMELINE_W)
        top = self.vy(TAB_CONTENT) + self.vs(10)
        bottom = self._timeline_top() - self.vs(10)
        if not self._issues and not self._minor_breaks:
            self._txt(surf, "No issues in this replay.", gx, top + self.vs(10), self.f_md, H300_COL)
            return

        # Filter chips with counts
        counts = Counter(p.kind for p in self._issues)
        chips = [(None, f"All  {len(self._issues)}", ACCENT)]
        for kind, (name, icon, col) in self.ISSUE_KINDS.items():
            n = counts.get(kind, 0) + (len(self._minor_breaks) if kind == "alt_break" else 0)
            if n:
                chips.append((kind, f"{icon} {name}  {n}", col))
        cx = gx
        for kind, label, col in chips:
            on = kind == self._issue_filter
            img = self.f_sm.render(label, True, (14, 16, 24) if on else col)
            r = pygame.Rect(cx, top, img.get_width() + self.vs(20), img.get_height() + self.vs(10))
            pygame.draw.rect(surf, col if on else PANEL_BG, r, border_radius=r.h // 2)
            pygame.draw.rect(surf, col, r, 1, border_radius=r.h // 2)
            surf.blit(img, img.get_rect(center=r.center))
            self._issue_chip_rects.append((r, kind))
            cx = r.right + self.vs(8)
        top += self.vs(44)

        # List (left)
        issues = self._issue_list()
        self._issue_sel = max(0, min(self._issue_sel, len(issues) - 1))
        list_w = int((right - gx) * 0.42)
        lst = pygame.Rect(gx, top, list_w, bottom - top)
        pygame.draw.rect(surf, PANEL_BG, lst, border_radius=self.vs(8))
        pygame.draw.rect(surf, SEP_COL, lst, 1, border_radius=self.vs(8))
        row_h = self.vs(46)
        self._issue_rows = max(1, (lst.h - self.vs(12)) // row_h)
        self.problem_scroll = max(0, min(self.problem_scroll, len(issues) - self._issue_rows))
        y = lst.y + self.vs(6)
        for i in range(self.problem_scroll, min(len(issues), self.problem_scroll + self._issue_rows)):
            p = issues[i]
            name, icon, col = self.ISSUE_KINDS.get(p.kind, (p.kind, "!", TEXT_COL))
            minor = p in self._minor_breaks
            if minor:
                col = BREAK_DIM
            row = pygame.Rect(lst.x + self.vs(6), y, lst.w - self.vs(12), row_h - self.vs(4))
            if i == self._issue_sel:
                pygame.draw.rect(surf, (34, 40, 64), row, border_radius=self.vs(6))
                pygame.draw.rect(surf, ACCENT, row, 1, border_radius=self.vs(6))
            elif row.collidepoint(self._mouse_pos()):
                pygame.draw.rect(surf, (28, 32, 48), row, border_radius=self.vs(6))
            self._txt(surf, icon, row.x + self.vs(10), row.y + self.vs(6), self.f_md, col)
            when = "whole replay" if p.kind in self._WHOLE_REPLAY else self._clock(p.start_ms)
            self._txt(surf, when, row.x + self.vs(36), row.y + self.vs(5), self.f_sm, TEXT_COL)
            self._txt(surf, "minor" if minor else name, row.x + self.vs(36),
                      row.bottom - self.vs(5), self.f_xs, DIM_TEXT, anchor="bottomleft")
            desc_x = row.x + self.vs(140)
            self._txt(surf, self._fit(p.description, row.right - self.vs(10) - desc_x, self.f_sm), desc_x,
                      row.y + self.vs(5), self.f_sm, col)
            sev_w = int((row.right - self.vs(10) - desc_x) * p.severity)
            pygame.draw.rect(surf, (40, 44, 64), (desc_x, row.bottom - self.vs(10), row.right - self.vs(10) - desc_x,
                                                  self.vs(4)), border_radius=self.vs(2))
            pygame.draw.rect(surf, col, (desc_x, row.bottom - self.vs(10), max(2, sev_w), self.vs(4)),
                             border_radius=self.vs(2))
            self._issue_list_rects.append((row, i))
            y += row_h
        if len(issues) > self._issue_rows:   # scrollbar
            sb_h = lst.h - self.vs(12)
            th = max(self.vs(20), sb_h * self._issue_rows // len(issues))
            ty = lst.y + self.vs(6) + (sb_h - th) * self.problem_scroll // max(1, len(issues) - self._issue_rows)
            pygame.draw.rect(surf, (80, 90, 130), (lst.right - self.vs(5), ty, self.vs(3), th),
                             border_radius=self.vs(2))

        # Details (right)
        det = pygame.Rect(lst.right + self.vs(14), top, right - lst.right - self.vs(14), bottom - top)
        pygame.draw.rect(surf, PANEL_BG, det, border_radius=self.vs(8))
        pygame.draw.rect(surf, SEP_COL, det, 1, border_radius=self.vs(8))
        if issues:
            self._draw_issue_detail(surf, issues[self._issue_sel], det)

    def _fit(self, text, width, font):
        if font.size(text)[0] <= width:
            return text
        while text and font.size(text + "…")[0] > width:
            text = text[:-1]
        return text + "…"

    def _draw_issue_detail(self, surf, p, rect):
        name, icon, col = self.ISSUE_KINDS.get(p.kind, (p.kind, "!", TEXT_COL))
        x0, right = rect.x + self.vs(16), rect.right - self.vs(16)
        y = rect.y + self.vs(12)
        rate = self.replay.mod_rate
        whole = p.kind in self._WHOLE_REPLAY
        r = self._txt(surf, icon, x0, y + self.vs(2), self.f_md, col)   # the bold font lacks some icons
        self._txt(surf, name, r.right + self.vs(10), y, self.f_lg, col)
        when = ("the whole replay" if whole else
                f"{self._clock(p.start_ms, 2)} – {self._clock(p.end_ms, 2)}" if p.end_ms > p.start_ms
                else self._clock(p.start_ms, 2))
        self._txt(surf, when, right, y + self.vs(6), self.f_sm, DIM_TEXT, anchor="topright")
        y += self.vs(36)
        self._txt(surf, self._fit(p.description, right - x0, self.f_sm), x0, y, self.f_sm, TEXT_COL)
        y += self.vs(30)

        # Buttons
        bx = x0
        for key, label in (("jump", "Jump there  [Enter]"), ("play", "► Play from there"),
                           ("loop", "↔ Loop this part"), ("practice", "+ Practice diff")):
            if whole:
                break
            if key == "practice" and self.on_practice_diff is None:
                continue
            img = self.f_sm.render(label, True, TEXT_COL)
            b = pygame.Rect(bx, y, img.get_width() + self.vs(20), img.get_height() + self.vs(10))
            pygame.draw.rect(surf, (36, 42, 66), b, border_radius=self.vs(5))
            pygame.draw.rect(surf, ACCENT, b, 1, border_radius=self.vs(5))
            surf.blit(img, img.get_rect(center=b.center))
            self._issue_btns[key] = b
            bx = b.right + self.vs(10)
        if not whole:
            y += self.vs(44)

        results = self.analysis.note_results
        if whole:
            inside, before, after = results, [], []
        else:
            before, inside, after = issue_notes(results, p.start_ms, p.end_ms)
        st = span_stats(inside, rate)

        def row(label, value, vcol=TEXT_COL):
            nonlocal y
            self._txt(surf, label, x0, y, self.f_sm, DIM_TEXT)
            self._txt(surf, value, x0 + self.vs(190), y, self.f_sm, vcol)
            y += self.vs(23)

        # Numbers for the notes inside
        if st is not None:
            self._txt(surf, "IN THIS PART" if not whole else "WHOLE REPLAY", x0, y, self.f_xs, (90, 100, 145))
            y += self.vs(20)
            row("Notes", f"{len(inside)}    ({st['n300']} × 300  ·  {st['n100']} × 100  ·  {st['nmiss']} × miss)",
                MISS_COL if st["nmiss"] else TEXT_COL)
            whole_acc = "" if whole else f"   (whole replay {self.replay.accuracy:.2f}%)"
            row("Accuracy", f"{st['acc']:.2f}%{whole_acc}")
            if st["ur"] is not None:
                whole_ur = "" if whole else f"   (whole replay {self.analysis.ur / rate:.1f})"
                row("UR", f"{st['ur']:.1f}{whole_ur}")
            hits = st["early"] + st["late"]
            if hits:
                row("Timing", f"average {st['mean']:+.1f} ms  ·  {st['early']} early, {st['late']} late")
            if len(inside) >= 2 and not whole:
                gaps = sorted((b.note.time - a.note.time) / rate for a, b in zip(inside, inside[1:]))
                gap = gaps[len(gaps) // 2]
                row("Speed", f"notes every {gap:.0f} ms  ·  {self.beatmap.bpm_at(p.start_ms) * rate:.0f} BPM")
            y += self.vs(6)

        # The notes, with their judgement and hand
        if not whole and (before or inside or after):
            y = self._draw_issue_strip(surf, p, before, inside, after, x0, y, right)

        # What it is, for each kind
        y += self.vs(4)
        self._txt(surf, "DETAILS", x0, y, self.f_xs, (90, 100, 145))
        y += self.vs(20)
        for text, tcol in self._issue_details(p, inside):
            if y + self.vs(22) > rect.bottom - self.vs(8):
                break
            self._txt(surf, self._fit(text, right - x0, self.f_sm), x0, y, self.f_sm, tcol)
            y += self.vs(22)

    def _draw_issue_strip(self, surf, p, before, inside, after, x, y, right) -> int:
        """The issue's notes and a few around them: colour, judgement above, hand below."""
        notes = before + inside + after
        r = self.vs(13)
        step = 2 * r + self.vs(14)
        n_fit = max(1, (right - x) // step)
        if len(notes) > n_fit:   # keep the start of the issue in view
            notes = (before + inside)[:n_fit] if len(inside) + len(before) >= n_fit else notes[:n_fit]
        inside_set = {id(n) for n in inside}
        breaks = self.playstyle.break_notes if self.playstyle is not None else frozenset()
        top = y + self.f_xs.get_height() + self.vs(6)
        cy = top + r
        # band behind the notes that belong to the issue
        idx = [i for i, n in enumerate(notes) if id(n) in inside_set]
        if idx:
            band = pygame.Rect(x + idx[0] * step - self.vs(4), y - self.vs(2),
                               (idx[-1] - idx[0]) * step + 2 * r + self.vs(8),
                               2 * r + self.f_xs.get_height() * 2 + self.vs(20))
            pygame.draw.rect(surf, (34, 38, 58), band, border_radius=self.vs(6))
        for i, res in enumerate(notes):
            nx = x + i * step + r
            dim = id(res) not in inside_set
            col = DON_COL if res.note.kind == NOTE_DON else KAT_COL
            if dim:
                col = _lerp(col, PANEL_BG, 0.55)
            self._aa_circle(surf, nx, cy, r if not res.note.is_big else r + self.vs(3), col)
            if res.note.time in breaks:
                pygame.draw.circle(surf, BREAK_COL, (nx, cy), r + self.vs(5), max(1, self.vs(2)))
            if res.is_miss:
                label, lcol = "miss", MISS_COL
            else:
                off = res.offset / self.replay.mod_rate
                label, lcol = f"{off:+.0f}", H100_COL if res.is_good else (EARLY_COL if off < 0 else LATE_COL)
            self._txt(surf, label, nx, y, self.f_xs, _lerp(lcol, PANEL_BG, 0.5) if dim else lcol, anchor="midtop")
            rec = self._rec_by_time.get(res.note.time)
            hand = "–" if rec is None or rec.hand is None else rec.hand.value
            self._txt(surf, hand, nx, cy + r + self.vs(4), self.f_xs,
                      DIM_TEXT if dim else HAND_COLS.get(rec.hand if rec else None, TEXT_COL), anchor="midtop")
        return cy + r + self.f_xs.get_height() + self.vs(16)

    def _issue_details(self, p, inside) -> list[tuple[str, tuple]]:
        """Lines explaining an issue, by kind."""
        rate = self.replay.mod_rate
        lines = []
        if p.kind == "miss_cluster":
            for res in [n for n in inside if n.is_miss]:
                colour = "don" if res.note.kind == NOTE_DON else "kat"
                lines.append((f"{self._clock(res.note.time, 2)}  {colour} missed  ·  {self._miss_cause(res)}", MISS_COL))
        elif p.kind == "hundred_cluster":
            offs = [n.offset / rate for n in inside if n.is_good]
            late = sum(o > 0 for o in offs)
            if offs:
                lines.append((f"{len(offs)} 100s: {late} late, {len(offs) - late} early  ·  average "
                              f"{sum(offs) / len(offs):+.1f} ms", H100_COL))
            for n in [n for n in inside if n.is_good][:6]:
                lines.append((f"{self._clock(n.note.time, 2)}  {n.offset / rate:+.0f} ms", DIM_TEXT))
        elif p.kind == "high_ur":
            lines.append(("Your hits spread out more than usual here. The rolling UR on the Data tab "
                          "shows the spike.", TEXT_COL))
        elif p.kind == "alt_break":
            base = self.playstyle.baseline if self.playstyle is not None else None
            for a, b in zip(inside, inside[1:]):
                ra, rb = self._rec_by_time.get(a.note.time), self._rec_by_time.get(b.note.time)
                if not (ra and rb and ra.hand == rb.hand and ra.hand in (Hand.L, Hand.R)):
                    continue
                gap = (b.note.time - a.note.time) / rate
                usual = ""
                if base is not None:
                    n, k = base.alt_curve.get(int(gap // 5 * 5), (0, 0))
                    if n:
                        usual = f"  ·  you alternate at this speed {k / n:.0%} of the time"
                cost = sum(not r.is_great for r in inside[inside.index(b):inside.index(b) + 4])
                lines.append((f"{self._clock(a.note.time, 2)}  {ra.hand.value}→{rb.hand.value} at {gap:.0f} ms{usual}",
                              BREAK_COL))
                if cost:
                    lines.append((f"      followed by {cost} non-300{'s' if cost != 1 else ''} within 3 notes", DIM_TEXT))
            lines.append(("A break is a same-hand pair at a speed where you normally alternate.", DIM_TEXT))
        elif p.kind == "off_style" and self.playstyle is not None and self.playstyle.baseline is not None:
            mine, base = self.playstyle.profile, self.playstyle.baseline
            lines.append((f"This replay: {playstyle_label(mine)}", GOLD))
            lines.append((f"Usually: {playstyle_label(base)}", DIM_TEXT))
            for label, attr in (("Colour-change rolls", "colour_change_roll_rate"),
                                ("Alternation over 110ms", "gap_alt_rate"),
                                ("Alternation 75–110ms", "transition_band_alt_rate")):
                mv, bv = getattr(mine, attr), getattr(base, attr)
                if mv is not None and bv is not None:
                    lines.append((f"{label}:  {mv:.1%} here, usually {bv:.1%}", TEXT_COL))
        elif p.kind == "timing_drift":
            an = self.analysis
            lines.append((f"Average offset {an.mean_offset / rate:+.1f} ms, {an.early_rate:.0%} of hits early.", TEXT_COL))
            lines.append(("A steady offset across the whole map is usually the audio offset, not your hands.",
                          DIM_TEXT))
        return lines

    def _miss_cause(self, res) -> str:
        """What the keys did around a missed note."""
        t = res.note.time
        window = 150 * self.replay.mod_rate
        want = (KEY_M1, KEY_K1) if res.note.kind == NOTE_DON else (KEY_M2, KEY_K2)
        near = [(abs(d - t), d - t, bit) for bit, starts in self._press_starts.items()
                for d in starts[bisect_left(starts, t - window):bisect_right(starts, t + window)]]
        if not near:
            return "no key pressed near it"
        _, off, bit = min(near)
        side = "wrong colour" if bit not in want else ("too early" if off < 0 else "too late")
        return f"nearest press {off / self.replay.mod_rate:+.0f} ms, {self._KEY_NAMES[bit]} ({side})"

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def handle_event(self, event) -> bool:
        """One input event; False when the viewer is done (quit, or back to the profile)."""
        if event.type == pygame.QUIT:
            return False
        if event.type == pygame.KEYDOWN:
            return self._key(event)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            return self._mouse_down(event.pos)
        if event.type == pygame.MOUSEWHEEL:
            notches = getattr(event, "precise_y", event.y)
            over_list = any(r.collidepoint(self._mouse_pos()) for r, _ in self._issue_list_rects)
            if self._active_tab == ISSUES_TAB and over_list:
                self.problem_scroll = max(0, self.problem_scroll - round(notches))
            else:
                self._wheel(notches)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            if self._vol_dragging:
                self._save_settings()
            self.dragging      = False
            self._vol_dragging = None
        elif event.type == pygame.MOUSEMOTION:
            if self.dragging:
                self._seek(self._timeline_to_ms(event.pos[0]))
            elif self._vol_dragging:
                self._set_volume_from_x(self._vol_dragging, event.pos[0])
        return True

    def frame(self, dt_real: float):
        """Advance the clock and draw one frame (no display flip)."""
        self._sync_size()
        self._advance(dt_real)
        self._draw_all()

    def close(self):
        """Stop the audio threads; call when leaving the viewer."""
        if self._scheduler is not None:
            self._scheduler.close()
        if self._song is not None:
            self._song.close()

    def _mouse_pos(self) -> tuple[int, int]:
        """The mouse in this viewer's coordinates (it may be drawn below an app's top bar)."""
        x, y = pygame.mouse.get_pos()
        return x - self.origin[0], y - self.origin[1]

    def _sync_size(self):
        """
        Follow the window size. Polled rather than event-driven: SDL's Wayland
        driver sends VIDEORESIZE but not WINDOWRESIZED, and the display surface
        is resized either way.
        """
        size = self.screen.get_size()
        if size != (self.W, self.H):
            self.W, self.H = size
            self._build_fonts()
            self.skin.invalidate_scaled()

    def _mouse_down(self, pos) -> bool:
        mx, my = pos

        if self._btn_profile and self._btn_profile.collidepoint(mx, my):
            self._open_profile = True
            return False

        # Tab clicks (always active)
        for i, rect in enumerate(self._tab_rects):
            if rect.collidepoint(mx, my):
                self._active_tab = i
                return True

        # Section bar click → jump to the start of that section
        for rect, start in self._section_rects:
            if rect.collidepoint(mx, my):
                self._seek(max(0.0, start - 500.0))
                return True

        # Side panel issue summary → that kind in the Issues tab
        for rect, kind in self._issue_rects:
            if rect.collidepoint(mx, my):
                self._open_issues(kind)
                return True

        if self._active_tab == ISSUES_TAB:
            for rect, kind in self._issue_chip_rects:
                if rect.collidepoint(mx, my):
                    self._open_issues(kind)
                    return True
            for rect, i in self._issue_list_rects:
                if rect.collidepoint(mx, my):
                    self._select_issue(i)
                    return True
            for key, rect in self._issue_btns.items():
                if rect.collidepoint(mx, my):
                    self._select_issue(self._issue_sel)
                    if key == "practice":
                        self.on_practice_diff(self._issue_list()[self._issue_sel])
                        return True
                    if key == "loop":
                        p = self._issue_list()[self._issue_sel]
                        self._loop, self._loop_mark = (max(0.0, p.start_ms - 1500.0), p.end_ms + 1000.0), None
                    if key in ("play", "loop") and not self.playing:
                        self.playing = True
                        self._start_audio()
                    return True

        tx = self.vx(TIMELINE_X)
        ty = self._timeline_y()
        tw = self.vx(TIMELINE_W)
        th = self.vs(TIMELINE_H)

        # Timeline scrub
        if (tx <= mx <= tx + tw and
                ty - self.vs(12) <= my <= ty + th + self.vs(18)):
            self._seek(self._timeline_to_ms(mx))
            self.dragging = True
        # Volume sliders
        elif (key := next((k for k, r in self._vol_rects.items() if r.collidepoint(mx, my)), None)):
            self._set_volume_from_x(key, mx)
            self._vol_dragging = key
        # Play/Pause button
        elif self._btn_play and self._btn_play.collidepoint(mx, my):
            self.playing = not self.playing
            if self.playing: self._start_audio()
            else:            self._stop_audio()
        # Speed down
        elif self._btn_spd_dn and self._btn_spd_dn.collidepoint(mx, my):
            self._change_speed(-1)
        # Speed up
        elif self._btn_spd_up and self._btn_spd_up.collidepoint(mx, my):
            self._change_speed(+1)
        # Scroll speed down
        elif self._btn_scr_dn and self._btn_scr_dn.collidepoint(mx, my):
            self._scroll_speed = max(0.25, round(self._scroll_speed - 0.25, 2))
            self._save_settings()
        # Scroll speed up
        elif self._btn_scr_up and self._btn_scr_up.collidepoint(mx, my):
            self._scroll_speed = min(8.0,  round(self._scroll_speed + 0.25, 2))
            self._save_settings()
        return True

    def _key(self, event) -> bool:
        shift = pygame.key.get_mods() & pygame.KMOD_SHIFT

        if event.key == pygame.K_ESCAPE and self.esc_to_profile:
            self._open_profile = True
            return False
        elif event.key in (pygame.K_q, pygame.K_ESCAPE):
            return False
        elif event.key == pygame.K_p and self.profile:
            self._open_profile = True
            return False
        elif event.key == pygame.K_SPACE:
            self.playing = not self.playing
            if self.playing: self._start_audio()
            else:            self._stop_audio()
        elif event.key == pygame.K_LEFT:
            self._seek(max(0.0, self.game_time - (30000 if shift else 5000)))
        elif event.key == pygame.K_RIGHT:
            self._seek(min(float(self.song_end_ms),
                           self.game_time + (30000 if shift else 5000)))
        elif event.key in (pygame.K_COMMA, pygame.K_LESS):
            self._change_speed(-1)
        elif event.key in (pygame.K_PERIOD, pygame.K_GREATER):
            self._change_speed(+1)
        elif event.key == pygame.K_LEFTBRACKET:
            self._scroll_speed = max(0.25, round(self._scroll_speed - 0.25, 2))
            self._save_settings()
        elif event.key == pygame.K_RIGHTBRACKET:
            self._scroll_speed = min(8.0,  round(self._scroll_speed + 0.25, 2))
            self._save_settings()
        elif event.key == pygame.K_l:
            self._loop_key()
        elif event.key == pygame.K_i:
            self._open_issues(self._issue_filter, self._issue_sel)
        elif event.key in (pygame.K_UP, pygame.K_DOWN) and self._active_tab == ISSUES_TAB:
            self._select_issue(self._issue_sel + (1 if event.key == pygame.K_DOWN else -1), seek=False)
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and self._active_tab == ISSUES_TAB:
            self._select_issue(self._issue_sel)
        elif event.key == pygame.K_HOME:
            self._seek(0.0)
        elif event.key == pygame.K_END:
            self._seek(float(self.song_end_ms))
        return True

    def _draw_all(self):
        surf = self.screen
        surf.fill(BG)
        self._draw_gameplay(surf)
        self._draw_data(surf)
        self._draw_stats_panel(surf)

    def _render(self):
        self._draw_all()
        pygame.display.flip()
