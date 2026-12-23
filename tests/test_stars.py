"""Star rating — docs/nightmare-maps.md §9."""
from dataclasses import replace
from pathlib import Path

import pytest

from osu_parser import parse_osu
from stars import star_rating

FIXTURES = Path(__file__).parent / "fixtures"


# What osu!stable (2026-11-18) has in its own database for these maps
@pytest.mark.parametrize("name, rate, stars", [
    ("map", 1.0, 5.19275), ("map", 1.5, 7.04193), ("map", 0.75, 4.13601),
    ("map2", 1.0, 6.68256), ("map2", 1.5, 9.31898), ("map2", 0.75, 5.30056),
    ("mapN", 1.0, 6.63306), ("mapN", 1.5, 9.01099), ("mapN", 0.75, 5.30852)])
def test_stars_are_the_games_own(name, rate, stars):
    assert star_rating(parse_osu(FIXTURES / f"{name}.osu"), 1.4, rate) == pytest.approx(stars, abs=0.002)


def test_next_to_no_notes_have_no_stars():
    bm = parse_osu(FIXTURES / "map.osu")
    assert [star_rating(replace(bm, hit_objects=bm.hit_objects[:n])) for n in (0, 1, 2)] == [0.0, 0.0, 0.0]
