# PyInstaller: the app in a folder with its own Python (windows/build.py runs this)
from pathlib import Path

ROOT = Path(SPECPATH).parent
BUILD = ROOT / "build"

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "skin"), "skin"), (str(ROOT / "hitsound"), "hitsound"), (str(ROOT / "examples.json.gz"), "."),
           (str(BUILD / "code_version.txt"), ".")],
    excludes=["numpy", "pytest", "setuptools", "pip"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Taiko Replay Analyzer", console=False,
          icon=str(BUILD / "icon.ico"), upx=False)
COLLECT(exe, a.binaries, a.datas, name="Taiko Replay Analyzer", upx=False)
