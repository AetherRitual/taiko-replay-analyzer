"""End-to-end tests for read_patterns() — §3."""
import dataclasses
import math
import pytest
from osr_parser import MOD_DOUBLETIME
from osu_parser import NOTE_DON, NOTE_KAT
from pattern_reader import (
    read_patterns,
    Hand, DensityBucket, NoteRecord,
)


# ---------------------------------------------------------------------------
# Basic structural correctness
# ---------------------------------------------------------------------------

def test_record_count_matches_beatmap_notes(fixture_replay, fixture_beatmap):
    notes = [o for o in fixture_beatmap.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    records = read_patterns(fixture_replay, fixture_beatmap)
    assert len(records) == len(notes)


def test_records_are_in_note_order(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    times = [r.time_ms for r in records]
    assert times == sorted(times)


def test_all_records_have_valid_color(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    assert all(r.color in (NOTE_DON, NOTE_KAT) for r in records)


def test_all_records_have_valid_hit_quality(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    assert all(r.hit_quality in ("300", "100", "miss") for r in records)


def test_miss_has_nan_offset(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if r.hit_quality == "miss":
            assert math.isnan(r.offset_ms)
        else:
            assert not math.isnan(r.offset_ms)


def test_miss_has_empty_fingers_pressed(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if r.hit_quality == "miss":
            assert r.fingers_pressed == frozenset()
            assert r.finger is None
            assert r.hand is None


# ---------------------------------------------------------------------------
# fingers_pressed and finger convenience alias
# ---------------------------------------------------------------------------

def test_normal_hits_have_single_finger(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if r.hit_quality != "miss" and not r.was_hit_double:
            assert len(r.fingers_pressed) == 1
            assert r.finger is not None
            assert r.finger in r.fingers_pressed


def test_double_hit_finger_alias_is_none(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if r.was_hit_double:
            assert r.finger is None          # convenience alias is None for doubles
            assert len(r.fingers_pressed) == 2


# ---------------------------------------------------------------------------
# Hand resolution
# ---------------------------------------------------------------------------

def test_non_miss_hits_have_hand(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if r.hit_quality != "miss":
            assert r.hand is not None


def test_hands_are_valid_values(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    valid_hands = {Hand.L, Hand.R, Hand.LR, None}
    assert all(r.hand in valid_hands for r in records)


# ---------------------------------------------------------------------------
# Snapping and density
# ---------------------------------------------------------------------------

def test_all_snappings_are_positive(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    assert all(r.snapping > 0 for r in records)


def _neighbour_real_gaps(records, rate):
    times = [r.time_ms / rate for r in records]
    for i in range(len(times)):
        gaps = []
        if i > 0:
            gaps.append(times[i] - times[i - 1])
        if i + 1 < len(times):
            gaps.append(times[i + 1] - times[i])
        yield gaps


def _check_density_invariants(records, rate):
    from pattern_reader import ALWAYS_STREAM_GAP_MS, NEVER_STREAM_GAP_MS, FAST_GAP_MS
    for r, gaps in zip(records, _neighbour_real_gaps(records, rate)):
        if r.in_stream:
            assert r.density_bucket != DensityBucket.SLOW
        if r.density_bucket == DensityBucket.SLOW:
            # Gaps this short always link, so a slow note can't have one
            assert all(g > ALWAYS_STREAM_GAP_MS for g in gaps)
        else:
            # Linked notes need a neighbour within the outer bound
            assert any(g <= NEVER_STREAM_GAP_MS for g in gaps)
        if r.density_bucket == DensityBucket.FAST:
            assert any(g < FAST_GAP_MS for g in gaps)


def test_density_bucket_follows_stream_links(fixture_replay, fixture_beatmap):
    _check_density_invariants(read_patterns(fixture_replay, fixture_beatmap), 1.0)


def test_double_time_uses_real_gaps(fixture_replay, fixture_beatmap):
    dt_replay = dataclasses.replace(fixture_replay, mods=fixture_replay.mods | MOD_DOUBLETIME)
    nm = read_patterns(fixture_replay, fixture_beatmap)
    dt = read_patterns(dt_replay, fixture_beatmap)
    _check_density_invariants(dt, 1.5)
    # Faster play → gaps shrink → strictly more notes join streams on this map
    assert sum(r.in_stream for r in dt) > sum(r.in_stream for r in nm)
    # Snapping is chart-space and must not change with rate
    assert [r.snapping for r in dt] == [r.snapping for r in nm]


def test_fixture_has_main_density_notes(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    main = [r for r in records if r.density_bucket == DensityBucket.MAIN]
    assert len(main) > 0


# ---------------------------------------------------------------------------
# Stream tagging
# ---------------------------------------------------------------------------

def test_stream_min_length_three(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    from collections import defaultdict
    streams: dict[int, list] = defaultdict(list)
    for r in records:
        if r.stream_id is not None:
            streams[r.stream_id].append(r)
    assert all(len(s) >= 3 for s in streams.values())


def test_stream_positions_contiguous(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    from collections import defaultdict
    streams: dict[int, list[int]] = defaultdict(list)
    for r in records:
        if r.stream_id is not None:
            streams[r.stream_id].append(r.stream_position)
    for positions in streams.values():
        assert sorted(positions) == list(range(len(positions)))


def test_stream_first_last_flags_correct(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    from collections import defaultdict
    streams: dict[int, list] = defaultdict(list)
    for r in records:
        if r.stream_id is not None:
            streams[r.stream_id].append(r)
    for sid, recs in streams.items():
        by_pos = sorted(recs, key=lambda r: r.stream_position)
        assert by_pos[0].is_first_in_stream
        assert by_pos[-1].is_last_in_stream
        for r in by_pos[1:-1]:
            assert not r.is_first_in_stream
            assert not r.is_last_in_stream


def test_non_stream_notes_have_null_stream_id(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap)
    for r in records:
        if not r.in_stream:
            assert r.stream_id is None
            assert r.stream_position == 0
            assert not r.is_first_in_stream
            assert not r.is_last_in_stream

