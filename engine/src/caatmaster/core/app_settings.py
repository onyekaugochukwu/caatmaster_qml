"""
Persistent app settings without a hard Qt dependency.

The engine (core/ and services/) must import cleanly without PySide6 so the
same code can run headless, for example behind the Excel add-in. Settings
used to be read and written with QSettings directly inside services; this
module keeps that behaviour for the desktop app and falls back to a small
JSON file everywhere else.

Backend choice, made once per process:
- PySide6 importable  -> QSettings("CaatMaster", "CaatMaster"), the same
  store the desktop app has always used, so existing user settings carry over.
- otherwise           -> ~/.caatmaster/settings.json

Call ``use_json_backend()`` before first use to force the JSON store (the
Excel engine host does this so it never touches the desktop app's registry
keys).
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Optional

_ORG = "CaatMaster"
_APP = "CaatMaster"
_JSON_PATH = Path.home() / ".caatmaster" / "settings.json"

_lock = threading.Lock()
_backend: Optional["_Backend"] = None


class _Backend:
    def get(self, key: str, default: Any = None, type_: Optional[type] = None) -> Any:
        raise NotImplementedError

    def set(self, key: str, value: Any) -> None:
        raise NotImplementedError


class _QtBackend(_Backend):
    def __init__(self):
        from PySide6.QtCore import QSettings  # imported lazily on purpose
        self._settings_cls = QSettings

    def _settings(self):
        # Same organisation/application as main.py sets on QApplication, so
        # this resolves to the same store whether or not a QApplication exists.
        return self._settings_cls(_ORG, _APP)

    def get(self, key, default=None, type_=None):
        s = self._settings()
        if type_ is not None:
            return s.value(key, default, type=type_)
        return s.value(key, default)

    def set(self, key, value):
        self._settings().setValue(key, value)


class _JsonBackend(_Backend):
    def __init__(self, path: Path = _JSON_PATH):
        self._path = path

    def _load(self) -> dict:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def get(self, key, default=None, type_=None):
        value = self._load().get(key, default)
        if type_ is None or value is None:
            return value
        try:
            if type_ is bool and isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return type_(value)
        except (TypeError, ValueError):
            return default

    def set(self, key, value):
        with _lock:
            data = self._load()
            data[key] = value
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
            tmp.replace(self._path)


def _get_backend() -> _Backend:
    global _backend
    if _backend is None:
        with _lock:
            if _backend is None:
                try:
                    _backend = _QtBackend()
                except ImportError:
                    _backend = _JsonBackend()
    return _backend


def use_json_backend(path: Optional[Path] = None) -> None:
    """Force the JSON store (optionally at a custom path). Call before first use."""
    global _backend
    with _lock:
        _backend = _JsonBackend(path or _JSON_PATH)


def get(key: str, default: Any = None, type_: Optional[type] = None) -> Any:
    return _get_backend().get(key, default, type_)


def set(key: str, value: Any) -> None:  # noqa: A001 - mirrors QSettings.setValue
    _get_backend().set(key, value)
