"""
.caat project file format (format 2) and .caatflow workflow files.

A .caat file is a zip container holding everything needed to reopen,
re-run and evidence an audit engagement on any machine:

    manifest.json                 format 2, kind, engine and app versions
    project.json                  engagement details, parameters
    graph.json                    every dataset as a node: how it is made
                                  (input slot, or parents + operation +
                                  parameters, or a frozen snapshot), then
                                  its own steps
    inputs/<slot>.json            one per input slot: dataset id, the file it
                                  was last loaded from (name + path hint),
                                  its fingerprint, and its data contract
    data/<slot>.parquet           the imported snapshot (the evidence)
    data/<slot>.rejects.parquet   rows the import could not load (Phase 1)
    data/snapshots/<id>.parquet   datasets kept as frozen copies
    cache/<id>.parquet            the starting frame of a derived dataset;
                                  safe to delete, rebuilt from its parents
    runs/<run-id>/...             run manifests, findings, review decisions
                                  and sign-off; kept byte for byte
    ui_state.json                 last active dataset

Only sources and steps are stored, never a dataset's transformed result, so
every dataset can be refreshed and replayed.

A workflow (.caatflow) is the same structure without data/, cache/ and runs/:
a single readable JSON document with the manifest, project, graph and inputs
sections, so "Save as workflow" is an export and workflows diff cleanly.

Saves are atomic: the new file is written next to the old one and swapped in
only when complete, so a crash or full disk mid-save leaves the previous file
intact. Files written in format 1 (datasets/<id>/source.parquet +
steps.json) open and are upgraded on the next save; their derived datasets
become marked snapshots, because format 1 never recorded how they were made.
"""
import io
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import polars as pl

from .project_manager import Project, Dataset

CAAT_FORMAT_VERSION = 2
APP_VERSION = "1.0.0"
CAAT_EXTENSION = ".caat"
WORKFLOW_EXTENSION = ".caatflow"


def _engine_version() -> str:
    try:
        from caatmaster import __version__
        return __version__
    except Exception:
        return "unknown"


class CaatFormatError(ValueError):
    """Raised for invalid or unsupported .caat / .caatflow files."""


# ------------------------------------------------------------------ helpers

def _slugify(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", name or "").strip("_")
    if not s:
        s = "input"
    if s[0].isdigit():
        s = "_" + s
    return s[:60]


def assign_input_slots(project: Project) -> None:
    """Give every input dataset a unique slot name (kept once assigned)."""
    used = {d.input_slot for d in project.list_datasets() if d.input_slot}
    for d in project.list_datasets():
        if d.recipe_kind() == "input" and not d.input_slot:
            base = _slugify(d.name)
            slot, i = base, 2
            while slot in used:
                slot, i = f"{base}_{i}", i + 1
            d.input_slot = slot
            used.add(slot)


def _source_frame(dataset: Dataset) -> pl.DataFrame:
    pipeline = dataset.transformation_pipeline
    df = pipeline.original_df if pipeline is not None else dataset.original_dataframe
    return df if df is not None else pl.DataFrame()


def _graph_node(dataset: Dataset) -> Dict[str, Any]:
    d = dataset.to_dict()
    node = {
        "id": d["id"],
        "name": d["name"],
        "kind": dataset.recipe_kind(),
        "input_slot": dataset.input_slot if dataset.recipe_kind() == "input" else None,
        "parents": list(dataset.source_dataset_ids or []),
        "operation": dataset.source_operation,
        "params": dataset.source_params,
        "output": dataset.source_output,
        "pipeline": d["pipeline"],
        "metadata": d["metadata"],
    }
    return node


def _input_record(dataset: Dataset) -> Dict[str, Any]:
    fp = dataset.fingerprint or {}
    return {
        "slot": dataset.input_slot,
        "dataset_id": dataset.id,
        "source": {
            "file_name": Path(dataset.source_file_path).name if dataset.source_file_path else None,
            # Where the file was on the machine that saved the project. A hint
            # only: a workflow run is given its files by slot name.
            "path_hint": dataset.source_file_path,
            "sheet": dataset.source_sheet_name,
        },
        "fingerprint": fp or None,
        # For runs given a folder: which file fills this slot (e.g.
        # "payments_*.csv"; the last match by name is used).
        "file_pattern": dataset.metadata.get("file_pattern"),
        "contract": getattr(dataset, "contract", None),
        "import_report": getattr(dataset, "import_report", None),
    }


def _project_meta(project: Project) -> Dict[str, Any]:
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "client_name": project.client_name,
        "phase": project.phase,
        "engagement_type": project.engagement_type,
        "risk_score": project.risk_score,
        "objectives": project.objectives,
        "metadata": project.metadata,
        "parameters": project.parameters,
        "findings_register": getattr(project, "findings_register", {}) or {},
    }


def _manifest(project: Project, kind: str, author: Optional[str]) -> Dict[str, Any]:
    return {
        "format_version": CAAT_FORMAT_VERSION,
        "kind": kind,
        "engine_version": _engine_version(),
        "app_version": APP_VERSION,
        "project_id": project.id,
        "author": author,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }


def _dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, default=str)


def _atomic_replace(tmp_path: Path, final_path: Path) -> None:
    with open(tmp_path, "rb+") as f:
        os.fsync(f.fileno())
    os.replace(tmp_path, final_path)


# --------------------------------------------------------------------- save

def save_caat(project: Project, file_path: str, author: Optional[str] = None,
              active_dataset_id: Optional[str] = None) -> str:
    """Save a Project as a .caat file (format 2), atomically.

    Saves to `file_path` exactly as given (including e.g. an
    "x.caat.autosave" recovery path); callers that need the ".caat"
    extension for a Save dialog enforce it themselves.
    """
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    assign_input_slots(project)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".saving", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tempfile.TemporaryDirectory() as work, \
                zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            work_dir = Path(work)

            def put_frame(name: str, df: pl.DataFrame):
                # Parquet is already compressed: store it as is.
                f = work_dir / "frame.parquet"
                df.write_parquet(f)
                zf.write(f, name, compress_type=zipfile.ZIP_STORED)
                f.unlink()

            zf.writestr("manifest.json", _dumps(_manifest(project, "project", author)))
            zf.writestr("project.json", _dumps(_project_meta(project)))

            nodes: List[Dict[str, Any]] = []
            for ds in project.list_datasets():
                nodes.append(_graph_node(ds))
                kind = ds.recipe_kind()
                frame = _source_frame(ds)
                if kind == "input":
                    zf.writestr(f"inputs/{ds.input_slot}.json", _dumps(_input_record(ds)))
                    put_frame(f"data/{ds.input_slot}.parquet", frame)
                    rejects = getattr(ds, "rejected_rows", None)
                    if isinstance(rejects, pl.DataFrame) and rejects.height:
                        put_frame(f"data/{ds.input_slot}.rejects.parquet", rejects)
                elif kind == "snapshot":
                    put_frame(f"data/snapshots/{ds.id}.parquet", frame)
                else:
                    put_frame(f"cache/{ds.id}.parquet", frame)
            zf.writestr("graph.json", _dumps({"datasets": nodes}))

            for name, data in sorted(getattr(project, "preserved_entries", {}).items()):
                zf.writestr(name, data)

            zf.writestr("ui_state.json", _dumps({"last_active_dataset_id": active_dataset_id}))
        _atomic_replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return str(path)


# --------------------------------------------------------------------- load

def _read_json(zf: zipfile.ZipFile, name: str, required_for: Optional[str] = None):
    try:
        return json.loads(zf.read(name))
    except KeyError:
        if required_for:
            raise CaatFormatError(f"'{required_for}' is not a valid .caat file: missing {name}")
        return None


def _read_frame(zf: zipfile.ZipFile, name: str) -> Optional[pl.DataFrame]:
    try:
        with zf.open(name) as f:
            return pl.read_parquet(io.BytesIO(f.read()))
    except KeyError:
        return None


def load_caat(file_path: str) -> Project:
    """Load a Project from a .caat file (format 1 or 2), replaying each
    dataset's steps against its stored starting data."""
    path = Path(file_path)
    if not path.exists():
        raise CaatFormatError(f"File not found: {path}")
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile:
        raise CaatFormatError(f"'{path.name}' is not a valid .caat file.")

    with zf:
        manifest = _read_json(zf, "manifest.json", path.name)
        version = manifest.get("format_version", 1)
        if version > CAAT_FORMAT_VERSION:
            raise CaatFormatError(
                f"'{path.name}' was saved with a newer version of CaatMaster "
                f"(.caat format v{version}); this version supports up to "
                f"v{CAAT_FORMAT_VERSION}. Please update CaatMaster to open it."
            )
        if manifest.get("kind", "project") != "project":
            raise CaatFormatError(f"'{path.name}' is a {manifest.get('kind')}, not a project.")

        project = Project.from_dict(_read_json(zf, "project.json", path.name))
        project.loaded_format_version = version
        project.preserved_entries = {}

        if version == 1:
            _load_v1_datasets(zf, project)
        else:
            _load_v2_datasets(zf, project, path.name)
            for name in zf.namelist():
                if name.startswith("runs/") and not name.endswith("/"):
                    project.preserved_entries[name] = zf.read(name)

        project.last_active_dataset_id = None
        ui = _read_json(zf, "ui_state.json")
        if isinstance(ui, dict):
            project.last_active_dataset_id = ui.get("last_active_dataset_id")
    # Steps that read {{parameters}} (materiality, dates...) need them on
    # every pipeline as soon as the project is loaded, whoever loads it.
    for d in project.list_datasets():
        if d.transformation_pipeline:
            d.transformation_pipeline.set_parameters(project.parameters)
    return project


def _load_v1_datasets(zf: zipfile.ZipFile, project: Project) -> None:
    ids = sorted({n.split("/")[1] for n in zf.namelist()
                  if n.startswith("datasets/") and n.count("/") >= 2})
    for ds_id in ids:
        df = _read_frame(zf, f"datasets/{ds_id}/source.parquet")
        meta = _read_json(zf, f"datasets/{ds_id}/steps.json")
        if df is None or meta is None:
            continue
        ds = Dataset.from_dict(meta, df)
        # Format 1 never recorded how a derived dataset was made, so it can
        # only be kept as the frozen copy it always was.
        ds.set_recipe_kind("snapshot" if ds.source_operation else "input")
        project.add_dataset(ds)
    assign_input_slots(project)


def _load_v2_datasets(zf: zipfile.ZipFile, project: Project, label: str) -> None:
    graph = _read_json(zf, "graph.json", label) or {}
    inputs: Dict[str, Dict[str, Any]] = {}
    for name in zf.namelist():
        if name.startswith("inputs/") and name.endswith(".json"):
            rec = json.loads(zf.read(name))
            inputs[rec.get("dataset_id")] = rec

    missing: List[str] = []
    for node in graph.get("datasets", []):
        kind = node.get("kind", "input")
        rec = inputs.get(node["id"]) or {}
        if kind == "input":
            df = _read_frame(zf, f"data/{node.get('input_slot')}.parquet")
        elif kind == "snapshot":
            df = _read_frame(zf, f"data/snapshots/{node['id']}.parquet")
        else:
            df = _read_frame(zf, f"cache/{node['id']}.parquet")
        if df is None:
            if kind != "derived":
                raise CaatFormatError(f"'{label}': dataset '{node.get('name')}' has no stored data.")
            missing.append(node["id"])
            df = pl.DataFrame()

        src = rec.get("source") or {}
        meta = {
            "id": node["id"],
            "name": node.get("name", ""),
            "metadata": node.get("metadata") or {},
            "pipeline": node.get("pipeline"),
            "source_file_path": src.get("path_hint"),
            "source_sheet_name": src.get("sheet"),
            "source_dataset_ids": node.get("parents") or [],
            "source_operation": node.get("operation"),
            "source_params": node.get("params"),
            "source_output": node.get("output"),
            "input_slot": node.get("input_slot"),
            "recipe_kind": kind,
            "fingerprint": rec.get("fingerprint"),
            "import_report": rec.get("import_report"),
            "contract": rec.get("contract"),
        }
        ds = Dataset.from_dict(meta, df)
        if kind == "input":
            rejects = _read_frame(zf, f"data/{node.get('input_slot')}.rejects.parquet")
            if rejects is not None:
                ds.rejected_rows = rejects
        project.add_dataset(ds)

    if missing:
        # Derived datasets saved without their starting data are rebuilt
        # from their parents, exactly as a refresh would.
        from .dataset_graph import rebuild_missing
        result = rebuild_missing(project, missing)
        if not result.ok:
            raise CaatFormatError(f"'{label}': couldn't rebuild a dataset from its parents: {result.error}")


# ---------------------------------------------------------------- workflows

def workflow_document(project: Project, author: Optional[str] = None) -> Dict[str, Any]:
    """The project's recipe without its data: what a .caatflow holds."""
    assign_input_slots(project)
    inputs = {}
    for ds in project.list_datasets():
        if ds.recipe_kind() == "input":
            rec = _input_record(ds)
            fp = rec.pop("fingerprint") or {}
            # The schema seen last time seeds the input's contract.
            rec["expected_columns"] = fp.get("columns")
            rec.pop("import_report", None)
            rec["source"] = {"file_name": rec["source"]["file_name"], "sheet": rec["source"]["sheet"]}
            inputs[ds.input_slot] = rec
    settings = project.metadata.get("workflow") or {}
    return {
        "manifest": _manifest(project, "workflow", author),
        "project": _project_meta(project),
        "inputs": inputs,
        "graph": {"datasets": [_graph_node(ds) for ds in project.list_datasets()]},
        # What a run writes, when it counts as having findings, and whether
        # it may call an AI model. Defaults are the strict ones.
        "outputs": settings.get("outputs") or {"project": True, "report": "html", "workbook": True, "extracts": True},
        "rules": settings.get("rules") or {"max_findings": {"*": 0}},
        "ai": settings.get("ai") or {"allowed": False, "max_calls": 0},
    }


def save_workflow(project: Project, file_path: str, author: Optional[str] = None) -> str:
    """Export the project as a workflow (.caatflow): readable JSON, no data."""
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = workflow_document(project, author)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".saving", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_dumps(doc))
        _atomic_replace(Path(tmp_name), path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return str(path)


def load_workflow(file_path: str) -> Dict[str, Any]:
    """Read a .caatflow document and check it is one this engine can run."""
    path = Path(file_path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CaatFormatError(f"File not found: {path}")
    except json.JSONDecodeError as e:
        raise CaatFormatError(f"'{path.name}' is not a valid workflow file: {e}")
    manifest = doc.get("manifest") or {}
    if manifest.get("kind") != "workflow":
        raise CaatFormatError(f"'{path.name}' is not a workflow file.")
    if manifest.get("format_version", 0) > CAAT_FORMAT_VERSION:
        raise CaatFormatError(f"'{path.name}' needs a newer version of CaatMaster.")
    for key in ("project", "inputs", "graph"):
        if key not in doc:
            raise CaatFormatError(f"'{path.name}' is not a valid workflow file: missing {key}")
    return doc


# ------------------------------------------------------------------ peeking

def peek_caat_metadata(file_path: str) -> dict:
    """Read just the manifest and project details (no data) from a .caat
    file: cheap enough to call for every file in a projects list."""
    path = Path(file_path)
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json")) if "manifest.json" in names else {}
        project_meta = json.loads(zf.read("project.json")) if "project.json" in names else {}
        if "graph.json" in names:
            dataset_count = len(json.loads(zf.read("graph.json")).get("datasets", []))
        else:
            dataset_count = len({n.split("/")[1] for n in names
                                 if n.startswith("datasets/") and "/" in n[len("datasets/"):]})

    return {
        "name": project_meta.get("name", path.stem),
        "client_name": project_meta.get("client_name"),
        "engagement_type": project_meta.get("engagement_type"),
        "phase": project_meta.get("phase"),
        "risk_score": project_meta.get("risk_score"),
        "description": project_meta.get("description"),
        "objectives": project_meta.get("objectives"),
        "dataset_count": dataset_count,
        "saved_at": manifest.get("saved_at"),
        "author": manifest.get("author"),
        "format_version": manifest.get("format_version", 1),
        "path": str(path),
    }


def is_caat_file(file_path: str) -> bool:
    return Path(file_path).suffix == CAAT_EXTENSION


def is_workflow_file(file_path: str) -> bool:
    return Path(file_path).suffix == WORKFLOW_EXTENSION
