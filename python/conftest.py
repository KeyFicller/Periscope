"""Make `periscope` importable when pytest is launched from the repo root."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
_src_text = str(_SRC)
if _src_text not in sys.path:
    sys.path.insert(0, _src_text)
