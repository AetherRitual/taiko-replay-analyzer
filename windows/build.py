"""
Makes the Windows installer — docs/app.md §8. On Windows, from the repo root:

    pip install -r requirements.txt -r windows/requirements.txt
    python windows/build.py            (needs Inno Setup 6.3 or newer; --no-installer without it)

The app's folder comes out in build/dist/, TaikoReplayAnalyzer-Setup.exe in build/.
"""
import io
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
BUILD = ROOT / "build"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import PyInstaller.__main__  # noqa: E402

import profile  # noqa: E402
from app import app_icon  # noqa: E402
from version import VERSION  # noqa: E402

ICON_SIZES = (16, 32, 48, 256)


def write_icon(path: Path) -> None:
    """The app's icon as an .ico: a header, then a PNG for each size."""
    images = []
    for size in ICON_SIZES:
        png = io.BytesIO()
        pygame.image.save(app_icon(size), png, "icon.png")
        images.append(png.getvalue())
    out = struct.pack("<3H", 0, 1, len(images))
    at = len(out) + 16 * len(images)
    for size, png in zip(ICON_SIZES, images):
        out += struct.pack("<4B2H2I", size % 256, size % 256, 0, 0, 1, 32, len(png), at)
        at += len(png)
    path.write_bytes(out + b"".join(images))


def inno_setup() -> str:
    found = shutil.which("ISCC")
    roots = [Path(os.environ[v]) for v in ("ProgramFiles", "ProgramFiles(x86)") if v in os.environ]
    roots.append(Path.home() / "AppData" / "Local" / "Programs")
    places = [root / name / "ISCC.exe" for root in roots for name in ("Inno Setup 7", "Inno Setup 6")]
    found = found or next((str(p) for p in places if p.exists()), None)
    if found is None:
        sys.exit("Inno Setup isn't installed: https://jrsoftware.org/isinfo.php")
    return found


def main() -> None:
    if profile.examples_code() != profile.CODE_VERSION:
        sys.exit("examples.json.gz was made by other analysis code: run python examples.py first (docs/app.md §5).")
    BUILD.mkdir(exist_ok=True)
    write_icon(BUILD / "icon.ico")
    (BUILD / "code_version.txt").write_text(profile.CODE_VERSION)
    PyInstaller.__main__.run([str(ROOT / "windows" / "app.spec"), "--noconfirm",
                              "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work")])
    if "--no-installer" not in sys.argv:
        subprocess.run([inno_setup(), f"/DVersion={VERSION}", str(ROOT / "windows" / "installer.iss")], check=True)


if __name__ == "__main__":
    main()
