"""Studio desktop app: `uv run python studio_main.py [--machine simulator]` from desktop/, or
the entry script PyInstaller freezes into Studio.app (build.sh)."""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from studio_desktop.main import main  # noqa: E402

if __name__ == "__main__":
    main()
