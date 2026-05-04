"""Tests for finger and hand resolution — §3.4."""
import pytest
from pattern_reader import Finger, Hand, resolve_fingers, resolve_hand
from osr_parser import KEY_M1, KEY_M2, KEY_K1, KEY_K2


# ---------------------------------------------------------------------------
# resolve_fingers
# ---------------------------------------------------------------------------

def test_single_m1():
    assert resolve_fingers(KEY_M1) == frozenset({Finger.M1})

def test_single_m2():
    assert resolve_fingers(KEY_M2) == frozenset({Finger.M2})

def test_single_k1():
    assert resolve_fingers(KEY_K1) == frozenset({Finger.K1})

def test_single_k2():
    assert resolve_fingers(KEY_K2) == frozenset({Finger.K2})

def test_miss_returns_empty():
    assert resolve_fingers(0) == frozenset()

def test_don_double_m1_k1():
    # Both Don keys simultaneously (KDDK big Don)
    assert resolve_fingers(KEY_M1 | KEY_K1) == frozenset({Finger.M1, Finger.K1})

def test_kat_double_m2_k2():
    # Both Kat keys simultaneously (KDDK big Kat)
    assert resolve_fingers(KEY_M2 | KEY_K2) == frozenset({Finger.M2, Finger.K2})

def test_all_four_keys():
    mask = KEY_M1 | KEY_M2 | KEY_K1 | KEY_K2
    assert resolve_fingers(mask) == frozenset({Finger.M1, Finger.M2, Finger.K1, Finger.K2})


# ---------------------------------------------------------------------------
# resolve_hand — §3.4: M2/M1 = Left, K1/K2 = Right (layout-independent)
# ---------------------------------------------------------------------------

def test_hand_m1_is_left():
    assert resolve_hand(frozenset({Finger.M1})) == Hand.L

def test_hand_m2_is_left():
    assert resolve_hand(frozenset({Finger.M2})) == Hand.L

def test_hand_k1_is_right():
    assert resolve_hand(frozenset({Finger.K1})) == Hand.R

def test_hand_k2_is_right():
    assert resolve_hand(frozenset({Finger.K2})) == Hand.R

def test_hand_miss_is_none():
    assert resolve_hand(frozenset()) is None

def test_hand_don_double_kddk_is_lr():
    # KDDK big Don: M1 (L) + K1 (R) → LR
    assert resolve_hand(frozenset({Finger.M1, Finger.K1})) == Hand.LR

def test_hand_kat_double_kddk_is_lr():
    # KDDK big Kat: M2 (L) + K2 (R) → LR
    assert resolve_hand(frozenset({Finger.M2, Finger.K2})) == Hand.LR

def test_hand_both_left_fingers():
    # Two left-side keys → Left (same hand, not LR)
    assert resolve_hand(frozenset({Finger.M1, Finger.M2})) == Hand.L

def test_hand_both_right_fingers():
    # Two right-side keys → Right (same hand, not LR)
    assert resolve_hand(frozenset({Finger.K1, Finger.K2})) == Hand.R


# ---------------------------------------------------------------------------
# Layout-independence: same physical key, same hand regardless of layout
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("finger,expected_hand", [
    (Finger.M2, Hand.L),
    (Finger.M1, Hand.L),
    (Finger.K1, Hand.R),
    (Finger.K2, Hand.R),
])
def test_hand_is_layout_independent(finger, expected_hand):
    # The hand is purely determined by physical position; layout has no effect
    assert resolve_hand(frozenset({finger})) == expected_hand
