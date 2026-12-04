"""The UI only draws symbols every system font has (WGL4), so none shows as an empty box on Windows or Linux."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
UI_FILES = ["app.py", "viewer.py", "profile_viewer.py", "compare_view.py", "ui_common.py"]
# Beyond ASCII: punctuation, maths and the arrows and shapes in WGL4 (DejaVu Sans and Segoe UI both have them)
SAFE = set("·…×–—§’−≠≈≥≤±÷←↑→↓↔▲▼►●○■▬♦")


@pytest.mark.parametrize("name", UI_FILES)
def test_ui_draws_only_safe_symbols(name):
    unsafe = {}
    for i, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
        code = line.split("#")[0]
        for ch in re.findall(r"[^\x00-\x7f]", code):
            if ch not in SAFE:
                unsafe.setdefault(ch, i)
    assert not unsafe, {f"{c} (U+{ord(c):04X})": f"line {i}" for c, i in unsafe.items()}
