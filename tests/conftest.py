"""Shared pytest fixtures for pattern reader tests."""
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixture_replay():
    from osr_parser import parse_osr
    return parse_osr(str(FIXTURES / "replay.osr"))


@pytest.fixture(scope="session")
def fixture_beatmap():
    from osu_parser import parse_osu
    return parse_osu(FIXTURES / "map.osu")
