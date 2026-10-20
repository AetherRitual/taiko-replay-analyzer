"""Comparing two plays of one map, note by note."""
from analyzer import HIT_100, HIT_300, HIT_MISS, NoteResult
from compare_view import note_diffs
from osu_parser import NOTE_DON, HitObject


def _r(i, result):
    return NoteResult(HitObject(i * 100, NOTE_DON, False), result, 0.0, i * 100, 1, i)


def test_note_diffs_list_the_notes_one_play_hit_better():
    a = [_r(0, HIT_300), _r(1, HIT_100), _r(2, HIT_MISS), _r(3, HIT_300)]
    b = [_r(0, HIT_300), _r(1, HIT_300), _r(2, HIT_100), _r(3, HIT_MISS)]
    diffs = note_diffs(a, b)
    assert [(d.time, d.better) for d in diffs] == [(100, "b"), (200, "b"), (300, "a")]
    assert note_diffs(a, a) == []
