"""osr_header: the same header as the full parser, without the key presses."""
import dataclasses
from pathlib import Path

import pytest

from osr_header import read_osr_header
from osr_parser import parse_osr

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.osr")), ids=lambda p: p.name)
def test_header_matches_the_full_parser(path):
    full = dataclasses.replace(parse_osr(str(path)), frames=[], hit_events=[], score_id=0)
    assert read_osr_header(path) == full


def test_a_replay_still_being_written_is_refused(tmp_path):
    part = tmp_path / "part.osr"
    part.write_bytes((FIXTURES / "replay.osr").read_bytes()[:-500])
    with pytest.raises(ValueError):
        read_osr_header(part)
