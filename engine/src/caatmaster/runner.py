"""Run a workflow without anyone at the keyboard.

A workflow (.caatflow) is a project's recipe without its data: input slots
with their data contracts, parameters, every dataset's recipe and steps,
which outputs to write, pass/fail rules and the AI policy. run_workflow()
fills the slots with this period's files, rebuilds everything, writes the
outputs and a run manifest (run.json), and returns an exit code:

    0  clean: every input loaded under its contract, no findings over limits
    1  findings: the run completed, but findings exceed the workflow's limits
    2  failed: an input couldn't be read safely, a contract wasn't met, a
       step failed, or the workflow itself is invalid. Nothing is trusted.

It never prompts. Inputs, parameters and AI keys can come from arguments or
environment variables, so the same workflow runs from the desktop, Windows
Task Scheduler, Airflow, Dagster, Kestra or a container.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import polars as pl

EXIT_CLEAN, EXIT_FINDINGS, EXIT_FAILED = 0, 1, 2
STATUS = {EXIT_CLEAN: "clean", EXIT_FINDINGS: "findings", EXIT_FAILED: "failed"}

DEFAULT_OUTPUTS = {"project": True, "report": "html", "workbook": True, "extracts": True}
DEFAULT_RULES = {"max_findings": {"*": 0}}
DEFAULT_AI = {"allowed": False, "max_calls": 0}


class RunFailed(Exception):
    """Stop the run with exit code 2 and this message."""


class RunResult:
    def __init__(self, exit_code: int, manifest: Dict[str, Any], out_dir: Optional[Path]):
        self.exit_code = exit_code
        self.manifest = manifest
        self.out_dir = out_dir

    @property
    def status(self) -> str:
        return STATUS[self.exit_code]

    def __repr__(self):
        return f"RunResult(exit_code={self.exit_code}, status={self.status!r}, out_dir={str(self.out_dir)!r})"


# ------------------------------------------------------------------ helpers

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def coerce_value(text: Any) -> Any:
    """'25000000' → 25000000, '0.5' → 0.5, 'true' → True, else the text."""
    if not isinstance(text, str):
        return text
    t = text.strip()
    if re.fullmatch(r"[+-]?\d+", t):
        return int(t)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?", t):
        return float(t)
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    return t


def env_inputs(environ=None) -> Dict[str, str]:
    """CAATMASTER_INPUT_<SLOT>=path for every slot given in the environment."""
    environ = os.environ if environ is None else environ
    return {k[len("CAATMASTER_INPUT_"):]: v for k, v in environ.items() if k.startswith("CAATMASTER_INPUT_") and v}


def env_params(environ=None) -> Dict[str, Any]:
    """CAATMASTER_PARAM_<name>=value for every parameter given in the environment."""
    environ = os.environ if environ is None else environ
    return {k[len("CAATMASTER_PARAM_"):]: coerce_value(v) for k, v in environ.items()
            if k.startswith("CAATMASTER_PARAM_")}


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "x"


def _find_slot_key(given: Dict[str, Any], slot: str) -> Optional[str]:
    for k in given:
        if k == slot or k.lower() == slot.lower():
            return k
    return None


# --------------------------------------------------------------------- AI

class _CappedAI:
    """Wraps an AI manager and stops the run after max_calls model calls."""

    def __init__(self, inner, max_calls: int, log: List[Dict[str, Any]]):
        self._inner, self._max, self._log = inner, max_calls, log

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if callable(attr) and (name.startswith("complete") or name.startswith("chat")):
            def counted(*a, **kw):
                if self._max and len(self._log) >= self._max:
                    raise RunFailed(f"The workflow's AI limit of {self._max} model calls was reached.")
                self._log.append({"call": name, "at": datetime.now().isoformat(timespec="seconds")})
                return attr(*a, **kw)
            return counted
        return attr


def make_ai_manager(environ=None):
    """An AI manager configured from the environment: CAATMASTER_AI_PROVIDER
    (openai, anthropic, google, ...), CAATMASTER_AI_API_KEY (or the
    provider's usual variable, e.g. OPENAI_API_KEY), CAATMASTER_AI_MODEL,
    CAATMASTER_AI_BASE_URL. Falls back to the settings saved on this
    computer by the desktop app."""
    environ = os.environ if environ is None else environ
    from caatmaster.services.ai_service import AIManager, create_ai_manager
    provider = environ.get("CAATMASTER_AI_PROVIDER")
    if provider:
        key = environ.get("CAATMASTER_AI_API_KEY") or environ.get(f"{provider.upper()}_API_KEY", "")
        m = AIManager()
        if not m.add_provider(provider, key, environ.get("CAATMASTER_AI_MODEL") or None,
                              environ.get("CAATMASTER_AI_BASE_URL") or None):
            raise RunFailed(f"Couldn't set up the AI provider '{provider}'.")
        m.set_default_provider(provider)
        return m
    m = create_ai_manager()
    if not getattr(m, "providers", None):
        raise RunFailed("The workflow uses AI but no AI provider is configured. Set CAATMASTER_AI_PROVIDER "
                        "and CAATMASTER_AI_API_KEY, or set one up in the desktop app.")
    return m


def _ai_steps(doc: Dict[str, Any]) -> List[str]:
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    used = []
    for node in doc["graph"]["datasets"]:
        for s in ((node.get("pipeline") or {}).get("steps") or []):
            if OPERATION_REGISTRY.get(s["operation_id"], {}).get("category") == "ai" and s.get("enabled", True):
                used.append(f"{node['name']}: {OPERATION_REGISTRY[s['operation_id']].get('display_name', s['operation_id'])}")
    return used


# ----------------------------------------------------------------- the run

def _clear_previous_run(out: Path) -> None:
    """A folder reused for runs (common with orchestrators) is cleared of the
    previous run's outputs first, so nothing stale is mistaken for this
    run's. Only files the previous run.json lists are removed."""
    prev = out / "run.json"
    if not prev.exists():
        return
    try:
        listed = json.loads(prev.read_text(encoding="utf-8")).get("outputs") or {}
    except Exception:
        listed = {}
    names = []
    for v in listed.values():
        names.extend(v if isinstance(v, list) else [v])
    for n in names:
        f = (out / str(n)).resolve()
        if out.resolve() in f.parents and f.is_file():
            f.unlink()
    prev.unlink()


def run_workflow(workflow: str | Path | Dict[str, Any], *, inputs: Optional[Dict[str, str]] = None,
                 params: Optional[Dict[str, Any]] = None, out_dir: Optional[str | Path] = None,
                 input_dir: Optional[str | Path] = None, ai_allowed: Optional[bool] = None,
                 use_env: bool = True, log: Optional[Callable[[str], None]] = None) -> RunResult:
    """Run a workflow. Returns RunResult(exit_code, manifest, out_dir).

    inputs: {slot: file path}. Slots not given are looked up in the
        environment (CAATMASTER_INPUT_<SLOT>), then in input_dir by the file
        name the workflow was built from.
    params: {name: value}, over the workflow's defaults and
        CAATMASTER_PARAM_<name> variables.
    out_dir: where outputs and run.json go (default ./caatmaster-runs/<run id>).
    ai_allowed: overrides the workflow's AI policy (None = as the workflow says).
    """
    from caatmaster import __version__, build_commit
    say = log or (lambda m: None)
    started = time.time()
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    manifest: Dict[str, Any] = {
        "caatmaster": {"engine_version": __version__, "build_commit": build_commit()},
        "run": {"id": run_id, "started_at": datetime.now().isoformat(timespec="seconds")},
        "workflow": {}, "parameters": {}, "inputs": {}, "datasets": [], "findings": [], "outputs": {},
        "ai": {}, "warnings": [],
    }
    out = Path(out_dir) if out_dir else Path.cwd() / "caatmaster-runs" / run_id
    # The findings register outlives each run: in a reused output folder it
    # sits there; otherwise beside the run folders. Not a run output, so
    # clearing a previous run never removes it.
    reg_file = os.environ.get("CAATMASTER_FINDINGS_REGISTER") if use_env else None
    manifest["findings_register"] = {"file": str(Path(reg_file) if reg_file else
                                                 (out if out_dir else out.parent) / "findings-register.json")}
    exit_code, message = EXIT_FAILED, ""
    try:
        out.mkdir(parents=True, exist_ok=True)
        _clear_previous_run(out)
        exit_code, message = _run(workflow, inputs or {}, params or {}, out, input_dir, ai_allowed,
                                  use_env, manifest, say)
    except RunFailed as e:
        message = str(e)
    except Exception as e:  # never a traceback instead of a manifest
        message = f"{type(e).__name__}: {e}"
        manifest["run"]["traceback"] = traceback.format_exc(limit=8)
    manifest["run"].update({
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "duration_seconds": round(time.time() - started, 2),
        "exit_code": exit_code, "status": STATUS[exit_code], "message": message,
    })
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / "run.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    except Exception as e:
        manifest["run"]["message"] += f" (run.json could not be written: {e})"
    say(f"{STATUS[exit_code].upper()}: {message}" if message else STATUS[exit_code].upper())
    return RunResult(exit_code, manifest, out)


def _run(workflow, inputs, params, out: Path, input_dir, ai_allowed, use_env, manifest, say):
    from caatmaster.core.caat_format import load_workflow, CaatFormatError, save_caat
    from caatmaster.core.data_processor import TransformationPipeline, TransformationStep
    from caatmaster.core.project_manager import Dataset, Project, file_fingerprint
    from caatmaster.core.safe_import import safe_read, SafeImportError
    from caatmaster.core import dataset_graph as g

    # ---- the workflow
    if isinstance(workflow, dict):
        doc, wf_path = workflow, None
    else:
        wf_path = Path(workflow)
        try:
            doc = load_workflow(str(wf_path))
        except CaatFormatError as e:
            raise RunFailed(str(e))
    proj_meta = doc.get("project") or {}
    manifest["workflow"] = {
        "file": str(wf_path.resolve()) if wf_path else None,
        "sha256": _sha256(wf_path) if wf_path else None,
        "name": proj_meta.get("name"),
        "saved_at": (doc.get("manifest") or {}).get("saved_at"),
        "engine_version": (doc.get("manifest") or {}).get("engine_version"),
    }
    outputs = {**DEFAULT_OUTPUTS, **(doc.get("outputs") or {})}
    rules = {**DEFAULT_RULES, **(doc.get("rules") or {})}
    ai_policy = {**DEFAULT_AI, **(doc.get("ai") or {})}
    if ai_allowed is not None:
        ai_policy["allowed"] = bool(ai_allowed)
    say(f"Workflow: {proj_meta.get('name') or (wf_path.name if wf_path else 'workflow')}")

    # ---- parameters
    parameters = dict(proj_meta.get("parameters") or {})

    def known(name: str) -> str:
        # Windows upper-cases environment variable names: match the
        # workflow's own parameter name regardless of case.
        return next((p for p in parameters if p.lower() == name.lower()), name)
    if use_env:
        parameters.update({known(k): v for k, v in env_params().items()})
    parameters.update({known(k): coerce_value(v) for k, v in params.items()})
    manifest["parameters"] = parameters

    # ---- AI policy
    ai_used = _ai_steps(doc)
    ai_log: List[Dict[str, Any]] = []
    manifest["ai"] = {"allowed": bool(ai_policy["allowed"]), "max_calls": ai_policy.get("max_calls", 0),
                      "steps": ai_used, "calls": ai_log}
    ai_manager = None
    if ai_used:
        if not ai_policy["allowed"]:
            raise RunFailed("The workflow has AI steps (" + "; ".join(ai_used) + ") and AI isn't allowed in "
                            "unattended runs. Allow it in the workflow (ai.allowed) or with --allow-ai.")
        ai_manager = _CappedAI(make_ai_manager(), int(ai_policy.get("max_calls") or 0), ai_log)

    # ---- build the project
    project = Project(id=proj_meta.get("id"), name=proj_meta.get("name") or "Workflow run",
                      description=proj_meta.get("description") or "", client_name=proj_meta.get("client_name"),
                      phase=proj_meta.get("phase") or "fieldwork",
                      engagement_type=proj_meta.get("engagement_type") or "financial audit")
    project.parameters = parameters
    env_in = env_inputs() if use_env else {}
    slots = doc.get("inputs") or {}
    nodes = {n["id"]: n for n in doc["graph"]["datasets"]}

    def steps_of(node) -> List[TransformationStep]:
        out_steps = []
        for i, sd in enumerate(((node.get("pipeline") or {}).get("steps")) or []):
            st = TransformationStep(sd["operation_id"], dict(sd.get("params") or {}),
                                    sd.get("step_number", i + 1), sd.get("enabled", True))
            st.created_columns = list(sd.get("created_columns") or [])
            out_steps.append(st)
        return out_steps

    # Which file fills each slot.
    missing, resolved = [], {}
    for slot, rec in slots.items():
        key = _find_slot_key(inputs, slot)
        path = inputs[key] if key else None
        if path is None:
            key = _find_slot_key(env_in, slot)
            path = env_in[key] if key else None
        if path is None and input_dir:
            name = ((rec.get("source") or {}).get("file_name")) or ""
            pattern = rec.get("file_pattern") or name
            cands = sorted(p for p in Path(input_dir).iterdir() if p.is_file() and pattern and fnmatch.fnmatch(p.name, pattern))
            if cands:
                path = str(cands[-1])
        if path is None:
            missing.append(slot)
        else:
            resolved[slot] = path
    unknown = [k for k in inputs if not any(k.lower() == s.lower() for s in slots)]
    if unknown:
        raise RunFailed(f"No input slot named {', '.join(unknown)}. This workflow's inputs are: {', '.join(slots)}.")
    if missing:
        raise RunFailed(f"No file given for input {', '.join(missing)}. Pass --input {missing[0]}=<file>, set "
                        f"CAATMASTER_INPUT_{missing[0]}, or use --input-dir.")

    # Inputs: read safely under each slot's contract, replay their steps.
    for slot, rec in slots.items():
        path = Path(resolved[slot])
        node = nodes.get(rec.get("dataset_id")) or {}
        contract = rec.get("contract")
        if contract is None and rec.get("expected_columns"):
            # No contract written yet: at least the columns it was built on must be there.
            contract = {"columns": [{"name": c} for c in rec["expected_columns"]]}
        sheet = (rec.get("source") or {}).get("sheet")
        say(f"Reading {slot}: {path.name}")
        info: Dict[str, Any] = {"file": str(path.resolve()), "file_name": path.name}
        manifest["inputs"][slot] = info
        if not path.exists():
            raise RunFailed(f"Input {slot}: file not found: {path}")
        try:
            result = safe_read(str(path), sheet, contract=contract)
        except SafeImportError as e:
            info["error"] = str(e)
            raise RunFailed(f"Input {slot} ({path.name}) can't be read safely: {e}")
        r = result.report
        fp = file_fingerprint(str(path), result.frame, sheet)
        tol = int((contract or {}).get("reject_tolerance", rules.get("max_rejected_rows", 0)) or 0)
        info.update({
            "sha256": fp["sha256"], "size_bytes": fp["size_bytes"], "sheet": sheet,
            "records_in_file": r.records_in_file, "rows_loaded": r.rows_loaded, "rows_rejected": r.rows_rejected,
            "statement": r.statement(), "encoding": r.encoding, "delimiter": r.delimiter,
            "contract_checks": r.contract_checks, "reject_tolerance": tol,
            "rejects_sample": result.rejects.head(20).to_dicts(),
        })
        if not r.reconciles:
            raise RunFailed(f"Input {slot}: record counts don't reconcile ({r.statement()}).")
        if r.rows_rejected > tol:
            raise RunFailed(f"Input {slot} ({path.name}): {r.statement()}. Allowed: {tol}. "
                            f"First: line {result.rejects['line'][0]}: {result.rejects['reason'][0]}")
        if not r.contract_passed:
            failed = [c for c in r.contract_checks if not c.get("passed")]
            raise RunFailed(f"Input {slot} ({path.name}) doesn't meet its data contract: "
                            + "; ".join(f"{c['name']} ({c.get('detail', '')})" for c in failed))
        ds = Dataset(id=rec.get("dataset_id"), name=node.get("name") or slot, dataframe=result.frame,
                     source_file_path=str(path), source_sheet_name=sheet, input_slot=slot, recipe_kind="input")
        ds.fingerprint = fp
        ds.import_report = r.to_dict()
        ds.rejected_rows = result.rejects if result.rejects.height else None
        ds.contract = rec.get("contract")
        pipe = TransformationPipeline(result.frame)
        pipe.steps = steps_of(node)
        ds.set_pipeline(pipe)
        if ai_manager is not None:
            pipe.ai_manager = ai_manager
        project.add_dataset(ds)

    # Derived and snapshot datasets from the graph.
    skipped = set()
    for node in doc["graph"]["datasets"]:
        if node["id"] in project.datasets:
            continue
        kind = node.get("kind")
        if kind == "input":
            raise RunFailed(f"Dataset '{node.get('name')}' is an input but the workflow has no slot for it.")
        if kind == "snapshot":
            skipped.add(node["id"])
            continue
        ds = Dataset(id=node["id"], name=node.get("name", ""), dataframe=pl.DataFrame(),
                     source_dataset_ids=node.get("parents") or [], source_operation=node.get("operation"),
                     source_params=node.get("params"), source_output=node.get("output"), recipe_kind=kind)
        pipe = TransformationPipeline(pl.DataFrame())
        pipe.steps = steps_of(node)
        if ai_manager is not None:
            pipe.ai_manager = ai_manager
        ds.set_pipeline(pipe)
        project.add_dataset(ds)
    # Anything made from a snapshot can't run unattended: a snapshot has no
    # recipe to rebuild it from this period's data.
    blocked = g.descendants(project, skipped) | {i for i in project.datasets
                                                 if set(project.datasets[i].source_dataset_ids or []) & skipped}
    for i in skipped:
        manifest["warnings"].append(f"'{nodes[i]['name']}' is a snapshot and isn't part of unattended runs.")
    for i in sorted(blocked):
        manifest["warnings"].append(f"'{project.datasets[i].name}' is made from a snapshot and was left out.")
        project.remove_dataset(i)

    # ---- rebuild: inputs' steps, then every derived dataset in order
    say("Rebuilding datasets…")
    res = g.refresh(project, [d.id for d in project.list_datasets()], reread=False,
                    include_descendants=False, ai_manager=ai_manager, replay_inputs=True)
    if not res.ok:
        raise RunFailed(f"{res.error}")
    for d in g.topological_order(project):
        try:
            d.get_current_dataframe()
        except Exception as e:
            raise RunFailed(f"'{d.name}': {e}")

    # ---- datasets in the manifest, with rows in/out per step
    from caatmaster.core.data_processor import row_change_note
    from caatmaster.core.operation_registry import OPERATION_REGISTRY
    for d in g.topological_order(project):
        steps = d.transformation_pipeline.steps if d.transformation_pipeline else []
        manifest["datasets"].append({
            "id": d.id, "name": d.name, "kind": d.recipe_kind(), "slot": d.input_slot,
            "parents": [project.datasets[p].name for p in (d.source_dataset_ids or []) if p in project.datasets],
            "starting_rows": d.transformation_pipeline.original_df.height if d.transformation_pipeline else None,
            "rows": d.get_current_dataframe().height,
            "steps": [{"n": i + 1, "operation": s.operation_id,
                       "label": OPERATION_REGISTRY.get(s.operation_id, {}).get("display_name", s.operation_id),
                       "enabled": bool(s.enabled), "rows_in": s.rows_in, "rows_out": s.rows_out,
                       "note": (row_change_note(s) or (None, None))[1]} for i, s in enumerate(steps)],
        })

    # ---- findings against the rules
    from caatmaster.services.engagement_report import project_findings
    found = project_findings(project)
    limits = rules.get("max_findings") or {"*": 0}
    over_any = False
    for f in found:
        # The column is the finding's stable name (limits, file names); the
        # label is what it means, for people reading run.json.
        name = f["column"] if not f["column"].startswith("__") else (f.get("label") or f["column"])
        limit = None
        for key in (f["column"], name, f"{f['dataset']}:{f['column']}"):
            if key in limits:
                limit = limits[key]
        if limit is None:
            limit = limits.get("*")
        over = limit is not None and f["count"] > int(limit)
        over_any = over_any or over
        manifest["findings"].append({"dataset": f["dataset"], "finding": name, "label": f.get("label") or name,
                                     "column": f["column"],
                                     "count": f["count"], "total": f["total"], "limit": limit, "over_limit": over,
                                     "detail": f.get("detail", "")})
    say(f"Findings: {len(found)} ({sum(1 for x in manifest['findings'] if x['over_limit'])} over limit)")
    # The register carries each finding across runs: new, reopened, still
    # raised, no longer raised; and the open items with owner and due date.
    from caatmaster.core import findings_register as fr
    reg_path = Path(manifest["findings_register"]["file"])
    if reg_path.exists():
        try:
            saved = json.loads(reg_path.read_text(encoding="utf-8"))
            project.findings_register = {**(getattr(project, "findings_register", None) or {}), **(saved.get("entries") or {})}
        except Exception as e:
            manifest["warnings"].append(f"The findings register {reg_path} couldn't be read ({e}); starting a new one")
    reg = fr.sync(project, found, run_label=manifest["run"]["id"])
    open_items = [r for r in fr.rows(project) if r["status"] in ("Open", "In progress")]
    manifest["findings_register"].update({k: len(v) for k, v in reg.items()})
    manifest["findings_register"]["open"] = len(open_items)
    manifest["findings_register"]["overdue"] = [r["finding"] for r in open_items if r["overdue"]]
    try:
        reg_path.parent.mkdir(parents=True, exist_ok=True)
        reg_path.write_text(json.dumps({"project": project.name, "updated": manifest["run"]["id"],
                                        "entries": project.findings_register}, indent=2, default=str), encoding="utf-8")
    except Exception as e:
        manifest["warnings"].append(f"The findings register couldn't be saved to {reg_path}: {e}")
    if reg["new"] or reg["reopened"]:
        say(f"Findings register: {len(reg['new'])} new, {len(reg['reopened'])} reopened, {len(open_items)} open")

    # ---- outputs
    written = manifest["outputs"]
    if outputs.get("project"):
        p = out / f"{_slug(project.name)}.caat"
        save_caat(project, str(p), author="caatmaster run")
        written["project"] = p.name
    if outputs.get("report"):
        from caatmaster.services.engagement_report import build_html
        try:
            html, _ = build_html(project, title=f"{project.name}: run {manifest['run']['id']}",
                                 author="caatmaster run", embed_images=True)
            p = out / "report.html"
            p.write_text(html, encoding="utf-8")
            written["report"] = p.name
        except Exception as e:
            manifest["warnings"].append(f"The report couldn't be written: {e}")
    if outputs.get("workbook"):
        from caatmaster.services.engagement_report import write_workbook
        try:
            p = out / "findings.xlsx"
            write_workbook(project, str(p))
            written["workbook"] = p.name
        except Exception as e:
            manifest["warnings"].append(f"The workbook couldn't be written: {e}")
    if outputs.get("extracts") and found:
        from caatmaster.services.report_data import import_finding_rows
        ex_dir = out / "findings"
        ex_dir.mkdir(exist_ok=True)
        written["extracts"] = []
        for f in found:
            d = project.datasets.get(f["datasetId"])
            if d is None:
                continue
            if f["column"].startswith("__"):
                rows = import_finding_rows(d, f["column"])
            else:
                df = d.get_current_dataframe()
                rows = df.filter(pl.col(f["column"])) if f["column"] in df.columns else None
            if rows is None:
                continue
            p = ex_dir / f"{_slug(d.name)}__{_slug(f['column'] if not f['column'].startswith('__') else (f.get('label') or f['column']))}.csv"
            rows.write_csv(p)
            written["extracts"].append(f"findings/{p.name}")
    if isinstance(outputs.get("datasets"), list):
        ds_dir = out / "datasets"
        ds_dir.mkdir(exist_ok=True)
        written["datasets"] = []
        for name in outputs["datasets"]:
            d = next((x for x in project.list_datasets() if x.name == name), None)
            if d is None:
                manifest["warnings"].append(f"Output dataset '{name}' doesn't exist.")
                continue
            p = ds_dir / f"{_slug(name)}.csv"
            d.get_current_dataframe().write_csv(p)
            written["datasets"].append(f"datasets/{p.name}")

    if over_any:
        n = sum(1 for x in manifest["findings"] if x["over_limit"])
        return EXIT_FINDINGS, f"{n} finding{'s' if n != 1 else ''} over the workflow's limits"
    return EXIT_CLEAN, "Every input loaded under its contract; no findings over the limits"
