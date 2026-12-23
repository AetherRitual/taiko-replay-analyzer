"""
The header of an osu! replay (.osr), without decoding its key presses: enough to
tell whose play it is, of which map, and how it went. Kept out of osr_parser.py,
whose source fingerprints the stored replay summaries (profile.CODE_VERSION).
"""
import struct
from pathlib import Path

from osr_parser import OsrReplay, _read_osu_str


def read_osr_header(path: str | Path) -> OsrReplay:
    """The replay with no frames or hit events. ValueError if the file isn't all there yet."""
    data = Path(path).read_bytes()
    mode, version = struct.unpack_from("<Bi", data, 0)
    beatmap_md5, o = _read_osu_str(data, 5)
    player, o = _read_osu_str(data, o)
    replay_md5, o = _read_osu_str(data, o)
    n300, n100, n50, ngeki, nkatu, nmiss, score, combo, perfect, mods = struct.unpack_from("<6HiHBi", data, o)
    o += struct.calcsize("<6HiHBi")
    life_bar, o = _read_osu_str(data, o)
    timestamp, length = struct.unpack_from("<qi", data, o)
    if o + 12 + length > len(data):
        raise ValueError("The replay file is incomplete")
    return OsrReplay(mode, version, beatmap_md5, player, replay_md5, n300, n100, n50, ngeki, nkatu, nmiss,
                     score, combo, bool(perfect), mods, life_bar, timestamp, [], [], 0)
