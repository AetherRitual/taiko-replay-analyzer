"""End-to-end tests for read_patterns() and infer_layout() — §3."""
import math
import pytest
from osu_parser import NOTE_DON, NOTE_KAT
from pattern_reader import (
    read_patterns, infer_layout,
    Layout, Hand, DensityBucket, NoteRecord,
)


# ---------------------------------------------------------------------------
# Basic structural correctness
# ---------------------------------------------------------------------------

def test_record_count_matches_beatmap_notes(fixture_replay, fixture_beatmap):
    notes = [o for o in fixture_beatmap.hit_objects if o.kind in (NOTE_DON, NOTE_KAT)]
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    assert len(records) == len(notes)


def test_records_are_in_note_order(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    times = [r.time_ms for r in records]
    assert times == sorted(times)


def test_all_records_have_valid_color(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    assert all(r.color in (NOTE_DON, NOTE_KAT) for r in records)


def test_all_records_have_valid_hit_quality(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    assert all(r.hit_quality in ("300", "100", "miss") for r in records)


def test_miss_has_nan_offset(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if r.hit_quality == "miss":
            assert math.isnan(r.offset_ms)
        else:
            assert not math.isnan(r.offset_ms)


def test_miss_has_empty_fingers_pressed(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if r.hit_quality == "miss":
            assert r.fingers_pressed == frozenset()
            assert r.finger is None
            assert r.hand is None


# ---------------------------------------------------------------------------
# fingers_pressed and finger convenience alias
# ---------------------------------------------------------------------------

def test_normal_hits_have_single_finger(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if r.hit_quality != "miss" and not r.was_hit_double:
            assert len(r.fingers_pressed) == 1
            assert r.finger is not None
            assert r.finger in r.fingers_pressed


def test_double_hit_finger_alias_is_none(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if r.was_hit_double:
            assert r.finger is None          # convenience alias is None for doubles
            assert len(r.fingers_pressed) == 2


# ---------------------------------------------------------------------------
# Hand resolution
# ---------------------------------------------------------------------------

def test_non_miss_hits_have_hand(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if r.hit_quality != "miss":
            assert r.hand is not None


def test_hands_are_valid_values(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    valid_hands = {Hand.L, Hand.R, Hand.LR, None}
    assert all(r.hand in valid_hands for r in records)


# ---------------------------------------------------------------------------
# Snapping and density
# ---------------------------------------------------------------------------

def test_all_snappings_are_positive(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    assert all(r.snapping > 0 for r in records)


def test_density_bucket_consistent_with_snapping(fixture_replay, fixture_beatmap):
    from pattern_reader import density_bucket
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        assert r.density_bucket == density_bucket(r.snapping)


def test_fixture_has_main_density_notes(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    main = [r for r in records if r.density_bucket == DensityBucket.MAIN]
    assert len(main) > 0


# ---------------------------------------------------------------------------
# Stream tagging
# ---------------------------------------------------------------------------

def test_stream_min_length_three(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    from collections import defaultdict
    streams: dict[int, list] = defaultdict(list)
    for r in records:
        if r.stream_id is not None:
            streams[r.stream_id].append(r)
    assert all(len(s) >= 3 for s in streams.values())


def test_stream_positions_contiguous(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    from collections import defaultdict
    streams: dict[int, list[int]] = defaultdict(list)
    for r in records:
        if r.stream_id is not None:
            streams[r.stream_id].append(r.stream_position)
    for positions in streams.values():
        assert sorted(positions) == list(range(len(positions)))


def test_stream_first_last_flags_correct(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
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
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    for r in records:
        if not r.in_stream:
            assert r.stream_id is None
            assert r.stream_position == 0
            assert not r.is_first_in_stream
            assert not r.is_last_in_stream


# ---------------------------------------------------------------------------
# infer_layout — smoke test (fixture is a KDDK player)
# ---------------------------------------------------------------------------

def test_infer_layout_returns_kddk_for_fixture(fixture_replay, fixture_beatmap):
    records = read_patterns(fixture_replay, fixture_beatmap, Layout.KDDK)
    inferred = infer_layout(records)
    assert inferred == Layout.KDDK


def test_infer_layout_insufficient_data():
    # With no records → falls back to KDDK
    assert infer_layout([]) == Layout.KDDK
