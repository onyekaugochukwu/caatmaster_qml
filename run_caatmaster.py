"""Entry point for the packaged app (PyInstaller) and for `python run_caatmaster.py`."""
import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
