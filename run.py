"""Start First Read:  python run.py"""
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit(f"First Read needs Python 3.11 or later. This is {sys.version.split()[0]}.")
sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

from firstread.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
