"""ffmpeg, which makes sped-up songs — found on the computer, or fetched once on Windows (docs/app.md §7)."""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

import profile

URL = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
SIZE_MB = 120
CAN_FETCH = sys.platform == "win32"
_PART = 1 << 20

# Without this a console window flashes up when the installed app starts ffmpeg
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _fetched() -> Path:
    return profile.data_dir() / "ffmpeg" / "ffmpeg.exe"


def find() -> str | None:
    """The ffmpeg to run, or None if there is none."""
    return shutil.which("ffmpeg") or (str(_fetched()) if CAN_FETCH and _fetched().exists() else None)


def fetch(progress: Callable[[int, int], None] = lambda done, total: None) -> None:
    """Download ffmpeg, check that it's the one expected, and keep ffmpeg.exe. progress gets MB; it may raise to cancel."""
    target = _fetched()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        archive, digest, done = Path(folder) / "ffmpeg.zip", hashlib.sha256(), 0
        with urllib.request.urlopen(URL, timeout=30) as response, archive.open("wb") as f:
            total = int(response.headers.get("Content-Length") or 0)
            while part := response.read(_PART):
                progress(done // _PART, total // _PART)
                f.write(part)
                digest.update(part)
                done += len(part)
        if digest.hexdigest() != SHA256:
            raise OSError("The downloaded ffmpeg isn't the one expected, so it wasn't kept. Try again later.")
        with zipfile.ZipFile(archive) as z:
            name = next(n for n in z.namelist() if n.endswith("/bin/ffmpeg.exe"))
            exe = Path(folder) / "ffmpeg.exe"
            with z.open(name) as source, exe.open("wb") as f:
                shutil.copyfileobj(source, f)
        os.replace(exe, target)
