"""Shared pytest fixtures."""
from pathlib import Path

import pytest

import config as cfg
import osu_parser
import practice
import profile as store
from osr_parser import parse_osr
from osu_parser import parse_osu

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_user_data(tmp_path_factory, monkeypatch):
    """No test reads or writes the real profiles, playstyle data, config or beatmap cache."""
    home = tmp_path_factory.mktemp("user-data")
    monkeypatch.setattr(store, "PROFILE_DIR", home / "profiles")
    monkeypatch.setattr(store, "PLAYSTYLE_DIR", home / "playstyle")
    monkeypatch.setattr(store, "EXAMPLES_PATH", home / "examples.json.gz")     # none unless a test makes them
    monkeypatch.setattr(cfg, "_CONFIG_PATH", home / "config.txt")
    monkeypatch.setattr(cfg, "_OLD_PATH", home / "old" / "config.txt")
    monkeypatch.setattr(osu_parser, "_CACHE_PATH", home / "beatmap_cache.json")
    monkeypatch.setattr(practice, "_osu_running", lambda: False)   # nor sends maps to a running osu!


@pytest.fixture(scope="session")
def fixture_replay():
    return parse_osr(str(FIXTURES / "replay.osr"))


@pytest.fixture(scope="session")
def fixture_beatmap():
    return parse_osu(FIXTURES / "map.osu")
