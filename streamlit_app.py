"""Streamlit Community Cloud entry point."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from pipedash.app.main import run  # noqa: E402

run()
