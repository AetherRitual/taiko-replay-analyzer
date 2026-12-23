"""Fetching ffmpeg once — docs/app.md §7. No test goes online."""
import hashlib
import io
import zipfile
from types import SimpleNamespace

import pytest

import ffmpeg


def _archive() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("ffmpeg-9/bin/ffmpeg.exe", b"the program" * 200_000)
        z.writestr("ffmpeg-9/bin/ffplay.exe", b"not needed")
    return out.getvalue()


@pytest.fixture
def server(monkeypatch):
    data = _archive()

    class Response(io.BytesIO):
        headers = {"Content-Length": str(len(data))}
    monkeypatch.setattr(ffmpeg.urllib.request, "urlopen", lambda url, timeout: Response(data))
    monkeypatch.setattr(ffmpeg, "SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(ffmpeg, "CAN_FETCH", True)
    monkeypatch.setattr(ffmpeg, "shutil", SimpleNamespace(which=lambda name: None, copyfileobj=ffmpeg.shutil.copyfileobj))


def _left(folder) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_it_is_fetched_once_and_only_the_program_is_kept(server):
    assert ffmpeg.find() is None
    seen = []
    ffmpeg.fetch(lambda done, total: seen.append((done, total)))
    found = ffmpeg.find()
    assert found is not None and open(found, "rb").read() == b"the program" * 200_000
    assert _left(ffmpeg._fetched().parent) == ["ffmpeg.exe"] and seen[0][0] == 0


def test_another_file_than_expected_is_not_kept(server, monkeypatch):
    monkeypatch.setattr(ffmpeg, "SHA256", "0" * 64)
    with pytest.raises(OSError, match="isn't the one expected"):
        ffmpeg.fetch()
    assert ffmpeg.find() is None and _left(ffmpeg._fetched().parent) == []


def test_cancelling_leaves_nothing(server):
    def cancel(done, total):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        ffmpeg.fetch(cancel)
    assert _left(ffmpeg._fetched().parent) == []


def test_an_installed_one_is_used_first(server, monkeypatch):
    ffmpeg.fetch()
    monkeypatch.setattr(ffmpeg, "shutil", SimpleNamespace(which=lambda name: "/usr/bin/ffmpeg"))
    assert ffmpeg.find() == "/usr/bin/ffmpeg"
