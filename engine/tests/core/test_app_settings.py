"""The engine (core/ and services/) must work without PySide6 installed,
because the Excel add-in runs it headless. These tests pin that down."""
import importlib
import pkgutil
import subprocess
import sys
import textwrap
from pathlib import Path

from caatmaster.core import app_settings

REPO = Path(__file__).resolve().parents[2]


def test_json_backend_round_trip(tmp_path):
    app_settings.use_json_backend(tmp_path / "settings.json")
    try:
        assert app_settings.get("ai/max_tokens", 4000, type_=int) == 4000
        app_settings.set("ai/max_tokens", 2048)
        app_settings.set("auth/enabled", True)
        assert app_settings.get("ai/max_tokens", 4000, type_=int) == 2048
        assert app_settings.get("auth/enabled", False, type_=bool) is True
    finally:
        app_settings._backend = None  # let other tests pick the default backend


def test_json_backend_coerces_string_bools(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"auth/enabled": "false"}', encoding="utf-8")
    app_settings.use_json_backend(path)
    try:
        assert app_settings.get("auth/enabled", True, type_=bool) is False
    finally:
        app_settings._backend = None


def test_engine_imports_without_qt():
    """Import every core/ and services/ module in a fresh interpreter where
    PySide6 (and the Qt-only helpers) cannot be imported."""
    script = textwrap.dedent(f"""
        import sys, importlib, pkgutil
        class Block:
            def find_spec(self, name, path=None, target=None):
                if name.split('.')[0] in ('PySide6', 'shiboken6', 'pyqtgraph', 'qtawesome'):
                    raise ImportError('blocked ' + name)
        sys.meta_path.insert(0, Block())
        sys.path[:0] = [{str(REPO / 'src')!r}, {str(REPO)!r}]
        bad = []
        for pkg in ('core', 'services'):
            for m in pkgutil.iter_modules([{str(REPO / 'src')!r} + '/' + pkg]):
                try:
                    importlib.import_module(pkg + '.' + m.name)
                except Exception as e:
                    bad.append(pkg + '.' + m.name + ': ' + repr(e))
        print('\\n'.join(bad))
        sys.exit(1 if bad else 0)
    """)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
