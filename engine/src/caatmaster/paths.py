"""Where the engine keeps per-user files.

Everything lives under ~/.caatmaster unless CAATMASTER_HOME points
elsewhere (useful in containers, CI and orchestrator workers, where the
home folder may be read-only or shared). Never under the package folder:
an installed package may sit in a read-only location."""

import os
from pathlib import Path


def home() -> Path:
    root = os.environ.get("CAATMASTER_HOME")
    return Path(root).expanduser() if root else Path.home() / ".caatmaster"


def data_dir() -> Path:
    d = home() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def models_dir() -> Path:
    d = home() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d
