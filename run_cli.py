"""Development launcher for the headless converter."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from deep_explorer.cli import main


if __name__ == "__main__":
    main()
