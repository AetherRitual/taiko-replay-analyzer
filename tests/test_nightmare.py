"""Nightmare maps — docs/nightmare-maps.md."""
import shutil
import wave
import zipfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

import nightmare
from mapping import Library, build_library, measures
from nightmare import KINDS, OFF, Mapper, Weakness, backbones, chart_notes, list_songs, main_bpm, osu_text, save_map, song_levels, speed_tests, star_levels, usual_stars
from osu_parser import NOTE_DON, NOTE_KAT, NOTE_ROLL, parse_osu
from pattern_reader import read_patterns
from pattern_stats import POSITION_CAP, Breakdown, Cell, PatternStats, note_keys
from practice import TOOL_TAG, is_made_here, is_rate_edit
from stars import star_rating

FIXTURES = Path(__file__).parent / "fixtures"
WRITTEN = [k for k in KINDS if k != "speed"]         # speed tests are the song's own difficulties, sped up

HEAD = ("osu file format v14\r\n\r\n[General]\r\nAudioFilename: a.mp3\r\nMode: {mode}\r\n\r\n"
        "[Metadata]\r\nTitle:Song\r\nArtist:Someone\r\nCreator:Mapper\r\nVersion:{version}\r\nTags:jazz\r\n"
        "BeatmapID:123\r\nBeatmapSetID:45\r\n\r\n"
        "[Difficulty]\r\nHPDrainRate:5\r\nCircleSize:4\r\nOverallDifficulty:5\r\nApproachRate:9\r\n"
        "SliderMultiplier:1.8\r\nSliderTickRate:1\r\n\r\n"
        "[TimingPoints]\r\n0,300,4,1,0,100,1,0\r\n9600,-50,4,1,0,100,0,0\r\n\r\n[HitObjects]\r\n")


def _chart(times, mode=1, version="Oni", extra=()):
    lines = [(t, f"256,192,{t},1,{8 if i % 3 == 2 else 0},0:0:0:0:") for i, t in enumerate(times)]
    return HEAD.format(mode=mode, version=version) + "".join(f"{s}\r\n" for _, s in sorted([*lines, *extra]))


def _weakness(worst="1/4 DDKKK", bad=3.0):
    """Someone who has played everything down to 40 ms, gets worse with speed, and has one worst pattern."""
    curve = {b: (20000, int(20000 * (0.30 if b < 45 else 0.15 if b < 60 else 0.06 if b < 90 else 0.02)))
             for b in range(0, 2000, 5)}
    speeds = {(Breakdown.POSITION, f"{p}" + "+" * (p == nightmare.POSITION_CAP)): {b: (5000, 500) for b in range(40, 110, 5)}
              for p in range(1, nightmare.POSITION_CAP + 1)}
    cells = {(Breakdown.SNAPPED, worst): Cell(5000, int(500 * bad), 500.0),
             (Breakdown.SNAP, "1/4"): Cell(50000, 5000, 5000.0, misses=1000)}
    return Weakness(SimpleNamespace(non300_curve=curve), PatternStats(cells, {}, speeds))


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    """The library of the fixture maps, each in two "songs" so their measures count."""
    songs = tmp_path_factory.mktemp("library")
    for copy in "ab":
        for name in ("map", "map2", "mapN"):
            (songs / f"{name}{copy}").mkdir()
            shutil.copy(FIXTURES / f"{name}.osu", songs / f"{name}{copy}")
    return build_library(songs)


@pytest.fixture
def song(tmp_path):
    """A 200 BPM song: 1/2 notes with a 1/4 triplet now and then, 32 measures, then a drum roll."""
    folder = tmp_path / "Songs" / "45 Someone - Song"
    folder.mkdir(parents=True)
    times = sorted({t for beat in range(128) for t in (beat * 300, beat * 300 + 150, *([beat * 300 + 75] * (beat % 4 == 0)))})
    roll = (38400, "256,192,38400,2,0,L|300:192,1,100")
    (folder / "Someone - Song (Mapper) [Oni].osu").write_bytes(_chart(times, extra=[roll]).encode())
    return folder


# ---------------------------------------------------------------------------
# The difficulty model (§3)
# ---------------------------------------------------------------------------

def test_chart_notes_give_the_same_keys_as_a_play(fixture_replay, fixture_beatmap):
    """The model reads charts and the stored data reads plays: a key must mean the same in both."""
    recs = read_patterns(fixture_replay, fixture_beatmap)
    chart = chart_notes(fixture_beatmap)
    assert [(r.time_ms, r.color) for r in recs] == [(c.time_ms, "don" if c.color == NOTE_DON else "kat") for c in chart]
    wanted = set(nightmare.EXPONENTS)
    keys = lambda notes: [[k for k in note_keys(notes, i, 1.0) if k[0] in wanted] for i in range(1, len(notes))]
    assert keys(recs) == keys(chart)


def test_rate_widens_until_there_is_enough_data():
    weak = Weakness(SimpleNamespace(non300_curve={50: (100, 100), 60: (5000, 500)}), PatternStats({}, {}))
    assert weak.rate(52) == pytest.approx(600 / 5100)


def test_ratio_is_pulled_to_one_when_rare():
    stats = PatternStats({(Breakdown.GAP, "K·K"): Cell(1000, 190, 90.0), (Breakdown.GAP, "D·D"): Cell(3, 2, 0.1)}, {})
    weak = Weakness(SimpleNamespace(non300_curve={}), stats)
    assert weak.ratio(Breakdown.GAP, "K·K") == 2.0
    assert weak.ratio(Breakdown.GAP, "D·D") < 1.2
    assert weak.ratio(Breakdown.GAP, "never played") == 1.0


def test_fastest_is_where_they_stop_playing_or_stop_hitting():
    speeds = {(Breakdown.POSITION, "2"): {b: (1000, 100) for b in range(50, 110, 5)} | {45: (1000, 500), 40: (1000, 10)}}
    weak = Weakness(SimpleNamespace(non300_curve={}), PatternStats({}, {}, speeds))
    assert weak.fastest(3) == 50                        # the third note is position 2; at 45 half weren't 300s
    assert weak.fastest(5) == nightmare.NEVER_STREAM_GAP_MS      # no data: nothing fast is asked
    assert not weak.plays_streams


def test_fastest_isnt_stopped_by_speeds_none_of_their_songs_has():
    long, short = (Breakdown.POSITION, f"{POSITION_CAP}+"), (Breakdown.POSITION, "2")
    weak = Weakness(SimpleNamespace(non300_curve={}), PatternStats({}, {}, {
        long: {85: (400, 10), 55: (20_000, 400), 50: (9000, 300), 45: (900, 80), 40: (150, 20), 25: (190, 10)},
        short: {100: (300, 5), 75: (500, 5), 60: (40, 1)}}))
    assert weak.fastest(20) == 45 and weak.plays_streams         # from what they play most; 80–60 were only never in a song
    assert weak.fastest(3) == 45                                 # a long stream has short runs in it


def test_a_few_bursts_arent_a_speed_they_play_long_streams_at():
    speeds = {(Breakdown.POSITION, f"{POSITION_CAP}+"): {50: (50_000, 900), 45: (4000, 200), 40: (390, 50)}}
    assert Weakness(SimpleNamespace(non300_curve={}), PatternStats({}, {}, speeds)).fastest(20) == 45


def test_a_beginners_levels_stay_above_zero():
    assert nightmare.song_levels([1.1, 1.3, 2.4], 130) == [0.9, 1.1, 2.2]
    assert nightmare.song_levels([6.7, 7.4, 8.1], 130) == [5.5, 6.5, 7.5]      # as it was


def test_the_slider_goes_to_their_limit():
    weak = _weakness()
    assert nightmare.top_rate(weak.limit * 2.13, weak) == pytest.approx(2.1)
    assert nightmare.top_rate(weak.limit * 0.8, weak) == nightmare.TOP_SPEED   # a song that's faster than that already


# ---------------------------------------------------------------------------
# The library (§5)
# ---------------------------------------------------------------------------

def test_measures_run_from_downbeat_to_downbeat(song):
    found = measures(parse_osu(next(song.glob("*.osu"))))
    assert [m.start for m in found] == [i * 1200 for i in range(len(found))]
    first = found[0]
    assert first.ticks == (0, 12, 24, 48, 72, 96, 120, 144, 168, 192)         # the last is the next measure's first note
    assert (first.first, first.last) == (0, 9) and len(first.colours) == 10
    assert found[-1].ticks is None                                            # the drum roll


def test_a_measure_off_the_grid_is_left_out(tmp_path):
    (tmp_path / "x.osu").write_bytes(_chart([0, 150, 300, 317, 600, 1200, 1500]).encode())
    assert [m.ticks is None for m in measures(parse_osu(tmp_path / "x.osu"))] == [True, False]


def test_library_counts_songs_and_survives_the_file(library, tmp_path):
    common = max(library.rhythms[4], key=lambda r: sum(r.songs.values()))
    assert sum(common.songs.values()) >= 2
    colours, songs = common.colourings[0]
    assert len(colours) == len(common.ticks) and all(n >= 2 for n in songs.values())
    library.save(tmp_path / "x" / "measures.gz")
    again = Library.load(tmp_path / "x" / "measures.gz")
    assert again.rhythms.keys() == library.rhythms.keys()
    assert [(r.ticks, r.songs, r.colourings) for r in again.rhythms[4]] == [(r.ticks, r.songs, r.colourings) for r in library.rhythms[4]]


def test_a_missing_or_foreign_library_file_is_no_library(tmp_path):
    assert Library.load(tmp_path / "none.gz") is None
    (tmp_path / "x.gz").write_bytes(b"not gzip")
    assert Library.load(tmp_path / "x.gz") is None


def test_a_measure_in_one_song_only_isnt_in_the_library(tmp_path):
    (tmp_path / "one").mkdir()
    shutil.copy(FIXTURES / "map.osu", tmp_path / "one")
    rhythms = [r for found in build_library(tmp_path).rhythms.values() for r in found]
    assert all(any(t % 12 for t in r.ticks) for r in rhythms)                 # but what's finer than 1/4 is rare enough to keep


# ---------------------------------------------------------------------------
# Writing (§6–8)
# ---------------------------------------------------------------------------

def _backbone(song):
    return backbones(song)[0]


def _objects(song, library, kind, stars=9.0):
    weak = _weakness()
    options = backbones(song)
    return options[0].beatmap, Mapper(options, weak, library).make(kind, stars)


@pytest.mark.parametrize("kind", ["stamina", "gaps"])
def test_every_measure_is_a_mappers_and_the_beats_stay(song, library, kind):
    bm, m = _objects(song, library, kind)
    times = [o.time for o in m.beatmap.hit_objects]
    assert times == sorted(set(times)) and min(b - a for a, b in zip(times, times[1:])) >= 40      # their fastest
    assert m.beatmap.hit_objects[-1].kind == NOTE_ROLL
    assert all(beat * 300 in times for beat in range(128))
    known = {(r.ticks, c) for r in library.rhythms[4] for c, _ in r.colourings}
    rhythms = {r.ticks for r in library.rhythms[4]}
    own = {x.ticks for x in measures(bm)}
    written = [x for x in measures(m.beatmap) if x.ticks]
    assert all((x.ticks, x.colours) in known or x.ticks in own - rhythms for x in written)
    assert sum((x.ticks, x.colours) in known for x in written) > len(written) / 2


def test_kinds_do_what_they_say(song, library):
    maps = {k: _objects(song, library, k)[1] for k in WRITTEN}
    assert maps["stamina"].longest_stream > 2 * maps["gaps"].longest_stream


def test_the_worst_pattern_is_written_more_often(song, library):
    """Colours come from what mappers use, weighted by how much worse than expected they are at it."""
    count = {}
    for bad in (1.0, 4.0):
        weak = _weakness(worst="1/4 KKDDK", bad=bad)
        mapper = Mapper(backbones(song), weak, library)
        maps = [mapper.write(mapper.options[0], "stamina", 20.0, number) for number in range(1, 9)]       # one map alone varies by half
        count[bad] = sum(("1/4 KKDDK" == k) for m in maps for i in range(1, len(m.notes)) for _, k in note_keys(m.notes, i, 1.0)) / sum(len(m.notes) for m in maps)
    assert count[4.0] > 1.2 * count[1.0]


def test_quiet_parts_stay_quiet(tmp_path, library):
    busy = [t for beat in range(64) for t in (beat * 300, beat * 300 + 75, beat * 300 + 150)]
    quiet = [beat * 300 for beat in range(64, 128, 4)]
    (tmp_path / "x [Oni].osu").write_bytes(_chart(busy + quiet).encode())
    weak = _weakness()
    m = Mapper(backbones(tmp_path), weak, library).make("stamina", 6.0)
    added = Counter(o.time >= 64 * 300 for o in m.beatmap.hit_objects)
    assert added[False] > len(busy) and added[True] < 4 * len(quiet)


@pytest.mark.parametrize("kind", ["stamina", "gaps"])
def test_maps_get_the_stars_asked_for(song, library, kind):
    mapper = Mapper(backbones(song), _weakness(), library)
    easiest, hardest = (mapper.write(mapper.options[0], kind, stars) for stars in (0.0, 20.0))
    assert easiest.stars < hardest.stars
    middle = (easiest.stars + hardest.stars) / 2
    m = mapper.make(kind, middle)
    assert abs(m.stars - middle) <= 1.5 * OFF                  # the little library hasn't much to choose from
    assert m.stars == star_rating(m.beatmap, 1.8) and m.name == f"Nightmare {KINDS[kind].name} {m.stars:.1f}"


def test_the_levels_are_the_stars_of_their_last_plays(song, tmp_path):
    path = next(song.glob("*.osu"))
    play = lambda day, mods="NM", p=path: {"osu_path": str(p), "date": f"2026-01-{day:02d}", "mods": mods}
    own, fast = star_rating(parse_osu(path), 1.8), star_rating(parse_osu(path), 1.8, 1.5)
    assert usual_stars([play(1), play(2, "HD+DT+NC"), play(3, p=tmp_path / "gone.osu"), {"date": "2026-01-04"}]) == [own, fast]
    made = song / "x [Nightmare Tech 8.2].osu"
    made.write_bytes(_chart(range(0, 38400, 75), version="Nightmare Tech 8.2").encode())
    edit = song / "x [Oni 1.2x].osu"
    edit.write_bytes(_chart(range(0, 38400, 75), version="Oni 1.2x").encode())
    assert usual_stars([play(1), *[play(5, p=made)] * 300, *[play(6, p=edit)] * 300]) == [own]      # nor do they use up the 200
    assert star_levels([i / 10 for i in range(100)]) == [5.0, 6.7, 8.0]
    assert star_levels([]) == [5.0, 6.0, 7.0]


def test_levels_follow_the_songs_speed_up_to_a_point(song):
    usual = [6.0, 7.0, 8.0]
    assert song_levels(usual, 300) == song_levels(usual, 400) == [7.0, 8.0, 9.0]
    assert song_levels(usual, 240) == [6.5, 7.5, 8.5]
    assert song_levels(usual, 180) == [5.4, 6.5, 7.7]                        # the hardest comes down least
    assert song_levels(usual, 130) == song_levels(usual, 90) == [4.8, 6.1, 7.4]
    assert main_bpm(_backbone(song)) == 200


def test_same_choice_gives_the_same_map_and_a_repeat_another(song, library):
    weak = _weakness()
    options = backbones(song)
    mapper = Mapper(options, weak, library)
    a, b = (mapper.write(options[0], "stamina", 6.0) for _ in range(2))
    other = mapper.write(options[0], "stamina", 6.0, number=2)
    assert a.beatmap.hit_objects == b.beatmap.hit_objects != other.beatmap.hit_objects
    assert other.name.endswith(" (2)")


def test_without_a_library_the_map_stays_as_it_was(song):
    weak = _weakness()
    m = Mapper(backbones(song), weak, Library({})).make("stamina", 6.0)
    assert m.beatmap.hit_objects == m.backbone.beatmap.hit_objects and not m.drills


def test_a_finisher_before_a_fast_note_becomes_a_normal_one(song, library):
    path = next(song.glob("*.osu"))
    path.write_bytes(path.read_bytes().replace(b",1,0,0:0", b",1,4,0:0"))
    m = _objects(song, library, "stamina")[1]
    objs = m.beatmap.hit_objects
    assert any(o.is_big for o in objs)
    old = [o.time for o in m.backbone.beatmap.hit_objects]
    had = set(zip(old, old[1:]))                               # fast in the original already: the mapper's choice
    assert not any(a.is_big and b.time - a.time < 150 and (a.time, b.time) not in had for a, b in zip(objs, objs[1:]))


# ---------------------------------------------------------------------------
# Speed (§14)
# ---------------------------------------------------------------------------

def test_speeds_come_from_their_fastest_long_streams():
    weak = _weakness()                                         # plays down to 40 ms: the bin's middle is 42.5
    assert nightmare.test_rates(85, weak) == [1.6, 1.8, 2.0]
    assert nightmare.test_rates(44, weak) == [1.05, 1.1, 1.16]      # nearly there already: still faster each time


def test_a_speed_test_is_the_song_itself_sped_up(song):
    tests, start = speed_tests(backbones(song), _weakness(), [5.0, 6.0, 7.0])
    assert len(tests) == 1 and start == 0
    for m, rate in zip(tests[0], nightmare.test_rates(75, _weakness())):
        old = _backbone(song).beatmap.hit_objects
        assert [(o.time, o.kind) for o in m.beatmap.hit_objects] == [(round(o.time / rate), o.kind) for o in old]
        assert m.name == f"Nightmare Speed {rate:.2f}x ({200 * rate:.0f} BPM) Oni" and is_made_here(f"Version:{m.name}")
    assert tests[0][0].stars < tests[0][1].stars < tests[0][2].stars


def test_the_hardest_difficulty_they_could_play_is_tested_first(song):
    (song / "x [Hell].osu").write_bytes(_chart(range(0, 38400, 75), version="Hell").encode())
    (song / "x [Slow].osu").write_bytes(_chart(range(0, 38400, 300), version="Slow").encode())      # no streams
    tests, start = speed_tests(backbones(song), _weakness(), [0, 0, 20])
    assert [t[0].backbone.beatmap.version for t in tests] == ["Hell", "Oni"] and start == 0
    assert speed_tests(backbones(song), _weakness(), [0, 0, 0])[1] == 1


def test_the_file_is_as_fast_as_the_map(song, library, tmp_path):
    path = next(song.glob("*.osu"))
    raw = path.read_bytes().decode().replace("Mode: 1\r\n", "PreviewTime: 3000\r\nMode: 1\r\n").replace(
        "[TimingPoints]", '[Events]\r\n0,0,"bg.jpg",0,0\r\nVideo,100,"v.avi"\r\n2,3000,6000\r\nSprite,Pass,Centre,"a.png",1,1\r\n F,0,1,2,0\r\n\r\n[TimingPoints]')
    path.write_bytes((raw + "256,192,39000,12,0,42000,0:0:0:0:\r\n").encode())
    test = speed_tests(backbones(song), _weakness(), [5.0, 6.0, 7.0])[0][0][1]
    written = Mapper(backbones(song), _weakness(), library).at(1.5).make("stamina", 8.0)
    for m in (test, written):
        rate = m.backbone.rate
        out = tmp_path / "out.osu"
        out.write_bytes(osu_text(m.backbone.raw, m).encode())
        bm, text = parse_osu(out), out.read_bytes().decode()
        key = lambda objs: [(o.time, o.kind) for o in objs]
        assert key(bm.hit_objects) == key(m.beatmap.hit_objects)
        assert bm.hit_objects[-1].end_time == round(42000 / rate)
        assert bm.audio_file == m.beatmap.audio_file == f"a {rate:.2f}x.mp3"
        assert f"PreviewTime: {round(3000 / rate)}\r\n" in text and f"2,{round(3000 / rate)},{round(6000 / rate)}\r\n" in text
        assert '0,0,"bg.jpg",0,0\r\n' in text and not any(x in text for x in ("Video", "Sprite", " F,"))
        assert bm.timing_points[0].beat_len == pytest.approx(300 / rate)
        roll = next(o for o in bm.hit_objects if o.kind == NOTE_ROLL)
        own = next(o for o in parse_osu(path).hit_objects if o.kind == NOTE_ROLL)
        assert roll.end_time - roll.time == pytest.approx((own.end_time - own.time) / rate, abs=2)


def test_a_song_sped_up_past_400_bpm_still_has_a_tempo(song):
    b = _backbone(song).sped(2.1)
    assert main_bpm(b) == 420 and len(measures(b.beatmap, b.rate)) == len(measures(_backbone(song).beatmap))
    assert not measures(b.beatmap)                             # in a map of its own, that fast is a scroll trick


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_saving_a_sped_up_map_packs_its_song(song):
    with wave.open(str(song / "a.wav"), "wb") as w:
        w.setparams((1, 2, 44100, 0, "NONE", ""))
        w.writeframes(b"\0\1" * 44100 * 4)
    path = next(song.glob("*.osu"))
    path.write_bytes(path.read_bytes().replace(b"a.mp3", b"a.wav"))
    m = speed_tests(backbones(song), _weakness(), [5.0, 6.0, 7.0])[0][0][1]
    with zipfile.ZipFile(save_map(m).path) as z:
        name = f"a {m.backbone.rate:.2f}x.mp3"
        assert sorted(z.namelist()) == sorted([name, f"Someone - Song (Mapper) [{m.name}].osu"])
        assert len(z.read(name)) == pytest.approx(4 / m.backbone.rate * 192000 / 8, rel=0.2)
    (song / "a.wav").unlink()
    with pytest.raises(OSError, match="isn't there"):
        save_map(m)


# ---------------------------------------------------------------------------
# The backbone (§4)
# ---------------------------------------------------------------------------

def test_backbone_is_the_busiest_taiko_difficulty_not_made_here(song):
    add = lambda version, times, mode=1: (song / f"x [{version.replace(':', '')}].osu").write_bytes(_chart(times, mode, version).encode())
    add("Kantan", range(0, 38400, 600))
    add("Insane", range(0, 38400, 75), mode=0)
    add("Nightmare Speed 90%", range(0, 38400, 75))
    add("Nightmare Tech 8.2 (2)", range(0, 38400, 75))
    add("Oni (practice 0:10-0:15)", range(0, 38400, 75))
    add("Broken", [])
    add("Oni 1.2x (240bpm)", range(0, 38400, 75))
    add("loppu", range(19200, 38400, 75))                      # half of the song
    assert [b.beatmap.version for b in backbones(song)] == ["Oni", "Kantan"]


def _with_audio(song, version, audio, times, tags="jazz"):
    (song / f"x [{version}].osu").write_bytes(_chart([round(t) for t in times], version=version).replace("a.mp3", audio).replace("Tags:jazz", f"Tags:{tags}").encode())


def test_rate_edits_that_dont_say_so_are_told_by_their_chart(song):
    times = sorted({t for beat in range(128) for t in (beat * 300, beat * 300 + 150, *([beat * 300 + 75] * (beat % 3 == 0)))})
    _with_audio(song, "Inner Oni", "a.mp3", times)
    _with_audio(song, "od10", "a120.mp3", [t / 1.2 for t in times])
    _with_audio(song, "end only", "a120.mp3", [t / 1.2 for t in range(0, 38400, 150)])        # its own chart, on the same sped up song
    _with_audio(song, "other audio", "a-hq.mp3", [t + 300 for t in times])                    # the same speed: not an edit
    assert {b.beatmap.version for b in backbones(song)} == {"Oni", "Inner Oni", "other audio"}


def test_a_rate_in_the_files_name_only_counts_beside_the_original(song, tmp_path):
    _with_audio(song, "stream", "a 1.200x.mp3", range(0, 38400, 75))
    assert [b.beatmap.version for b in backbones(song)] == ["Oni"]
    alone = tmp_path / "Speed Up Ver"
    alone.mkdir()
    _with_audio(alone, "Oni", "a 1.200x.mp3", range(0, 38400, 150))
    assert [b.beatmap.version for b in backbones(alone)] == ["Oni"]


def test_a_folder_of_rates_with_others_only_sped_up_keeps_the_songs_own_speed(song):
    """KawaiiBass's Sugar Loli: x1.0 to x1.2, and stream maps on the sped up songs only."""
    (song / "Someone - Song (Mapper) [Oni].osu").unlink()
    times = sorted({t for beat in range(128) for t in (beat * 300, beat * 300 + 150, *([beat * 300 + 75] * (beat % 3 == 0)))})
    for rate in (1.0, 1.1, 1.2):
        _with_audio(song, f"x{rate}", "a.mp3" if rate == 1 else f"a {rate:.3f}x.mp3", [t / rate for t in times])
    for rate in (1.2, 1.3):
        _with_audio(song, f"{205 * rate:.0f} stream", f"a {rate:.3f}x.mp3", [t / rate for t in range(0, 38400, 75)])
    assert [b.beatmap.version for b in backbones(song)] == ["x1.0"]


def test_a_renamed_one_is_still_known_by_its_tag(song, library):
    m = _objects(song, library, "stamina")[1]
    text = osu_text(m.backbone.path.read_bytes().decode(), m).replace(f"Version:{m.name}", "Version:my favourite")
    assert is_made_here(text) and not is_made_here(text.replace(TOOL_TAG, ""))
    (song / "x [my favourite].osu").write_bytes(text.encode())
    assert [b.beatmap.version for b in backbones(song)] == ["Oni"]


def test_a_mappers_own_nightmare_difficulty_is_usable(song):
    (song / "x [Nightmare].osu").write_bytes(_chart(range(0, 38400, 100), version="Nightmare").encode())
    assert _backbone(song).beatmap.version == "Nightmare"


def test_song_without_taiko_is_converted(tmp_path, library):
    (tmp_path / "x [Hard].osu").write_bytes(
        _chart(range(0, 38400, 300), mode=0, version="Hard", extra=[(38550, "100,100,38550,2,0,L|280:100,1,180")]).encode())
    weak = _weakness()
    b = _backbone(tmp_path)
    assert not b.taiko and [o.time for o in b.beatmap.hit_objects][-2:] == [38550, 38700]   # the slider's two ends
    m = Mapper([b], weak, library).make("stamina", 6.0)
    text = osu_text(b.path.read_bytes().decode(), m)
    assert "Mode: 1\r\n" in text and "SliderMultiplier:1.4\r\n" in text and "9600,-100,4,1,0,100,0,0\r\n" in text


# ---------------------------------------------------------------------------
# The file (§8)
# ---------------------------------------------------------------------------

def test_file_holds_the_map_and_keeps_the_rest(song, library, tmp_path):
    m = _objects(song, library, "stamina")[1]
    raw = m.backbone.path.read_bytes().decode()
    text = osu_text(raw, m)
    out = tmp_path / "out.osu"
    out.write_bytes(text.encode())
    assert parse_osu(out).hit_objects == m.beatmap.hit_objects
    head = lambda t: t.split("[TimingPoints]")[0]
    assert head(raw).replace("Version:Oni", f"Version:{m.name}").replace("Tags:jazz", f"Tags:jazz nightmare {TOOL_TAG}").replace(
        "BeatmapID:123", "BeatmapID:0") == head(text)
    points = [(tp.time, round(tp.beat_len, 6), tp.uninherited) for tp in m.beatmap.timing_points]
    assert [(tp.time, round(tp.beat_len, 6), tp.uninherited) for tp in parse_osu(out).timing_points] == points
    assert "256,192,38400,2,0,L|300:192,1,100\r\n" in text        # the roll, as it was
    assert text.count("\n") == text.count("\r\n")


def test_tech_scroll_speeds_are_a_mappers_and_drumrolls_last_as_long(song, library, tmp_path):
    m = _objects(song, library, "tech")[1]
    out = tmp_path / "out.osu"
    out.write_bytes(osu_text(m.backbone.raw, m).encode())
    bm = parse_osu(out)
    lines = sorted((tp.time, round(tp.sv_multiplier * 1.8 / 1.4, 2)) for tp in bm.timing_points if not tp.uninherited)
    notes = [o for o in bm.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    speeds = [next(sv for t, sv in reversed(lines) if t <= o.time) for o in notes]
    assert abs(Counter(speeds).most_common(1)[0][0] - 1.11) <= 0.05                     # tech's at 200 BPM, for the busy parts
    assert all(x == y for a, b, x, y in zip(notes, notes[1:], speeds, speeds[1:]) if b.time - a.time < 0.46 * 300)
    roll, own = (next(o for o in x.hit_objects if o.kind == NOTE_ROLL) for x in (bm, m.backbone.beatmap))
    assert (roll.time, roll.end_time) == (own.time, pytest.approx(own.end_time, abs=1))


def test_file_gets_tags_and_mode_when_the_original_has_none(song, library):
    m = _objects(song, library, "stamina")[1]
    raw = m.backbone.path.read_bytes().decode().replace("Tags:jazz\r\n", "").replace("Mode: 1\r\n", "")
    text = osu_text(raw, m)
    assert f"Tags:nightmare {TOOL_TAG}\r\n\r\n[Difficulty]" in text and "Mode: 1\r\n\r\n[Metadata]" in text


def test_saving_packs_it_and_the_next_one_gets_another_name(song, library):
    weak = _weakness()
    options = backbones(song)
    first = Mapper(options, weak, library).make("stamina", 5.0)
    diff = save_map(first)
    assert diff.path == song.with_name(song.name + ".osz") and diff.version == first.name
    second = Mapper(options, weak, library).make("stamina", 5.0)
    assert second.name != first.name
    save_map(second)
    with zipfile.ZipFile(diff.path) as z:
        assert sorted(z.namelist()) == sorted(f"Someone - Song (Mapper) [{m.name}].osu" for m in (first, second))


@pytest.mark.parametrize("line, edit", [("Tags:jazz osutrainer", True), ("Version:Oni 1.1x", True), ("Version:Oni (330bpm)", True),
                                        ("Version:Oni x1.05", True), ("Version:Oni", False), ("Version:15x", False), ("Version:1/6", False),
                                        ("Version:x1.0", False), ("Version:Oni 1,00x", False)])
def test_rate_edits_are_told_by_tag_or_name(line, edit):
    assert is_rate_edit(f"[Metadata]\r\nTitle:Song 1.5x\r\n{line}\r\n") is edit


@pytest.mark.parametrize("name", ["map.osu", "map2.osu", "mapN.osu"])
def test_real_maps_survive_the_round_trip(tmp_path, library, name):
    shutil.copy(FIXTURES / name, tmp_path / name)
    weak = _weakness()
    mapper = Mapper(backbones(tmp_path), weak, library)
    for kind in WRITTEN:
        m = mapper.make(kind, 6.0)
        out = tmp_path / "out.txt"
        out.write_bytes(osu_text(m.backbone.path.read_bytes().decode("utf-8", "surrogateescape"), m).encode("utf-8", "surrogateescape"))
        assert parse_osu(out).hit_objects == m.beatmap.hit_objects


# ---------------------------------------------------------------------------
# Songs (§2)
# ---------------------------------------------------------------------------

def test_songs_are_listed_once_the_most_played_first(song):
    other = song.parent / "1 Nobody"
    other.mkdir()
    (other / "a.osu").write_bytes(_chart([0, 300], version="A").encode().replace(b"Title:Song", b"Title:Another"))
    (other / "b.osu").write_bytes(_chart([0, 300], version="B").encode().replace(b"Title:Song", b"Title:Another"))
    (song.parent / "empty").mkdir()
    (song.parent / "only made here").mkdir()
    (song.parent / "only made here" / "x [Nightmare Tech 8.2].osu").write_bytes(_chart([0, 300], version="Nightmare Tech 8.2").encode())
    replays = [{"osu_path": str(next(song.glob("*.osu")))}, {"osu_path": None}]
    assert [(s.title, s.diffs, s.plays) for s in list_songs(song.parent, replays)] == [
        ("Someone - Song", 1, 1), ("Someone - Another", 2, 0)]
