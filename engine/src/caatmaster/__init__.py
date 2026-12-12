"""CaatMaster engine: data import, transformation steps, audit tests,
reports and the .caat project format. Qt-free, so it runs in the desktop
app, on a server, in a container, or from an orchestrator."""

__version__ = "0.3.0"


def build_commit() -> str:
    """The git commit this engine was built from ("" if unknown). Release
    builds write it to _build.py; source checkouts ask git."""
    try:
        from ._build import COMMIT  # type: ignore
        return COMMIT
    except ImportError:
        pass
    try:
        import subprocess
        from pathlib import Path
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def run_workflow(workflow, **kwargs):
    """Run a workflow (.caatflow) headless. See caatmaster.runner.run_workflow."""
    from .runner import run_workflow as _run
    return _run(workflow, **kwargs)
