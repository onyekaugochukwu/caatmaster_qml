"""Datasets as a dependency graph that recomputes.

Every dataset is one of three kinds (Dataset.recipe_kind()):

    input     read from a file (or pasted); refreshed by re-reading it
    derived   made from parent datasets by an operation, a SQL query or a
              copy; rebuilt from its parents' current output
    snapshot  a frozen copy, kept as it is (AI results, files from format 1,
              or anything the auditor freezes on purpose)

refresh() rebuilds a set of datasets in dependency order. It is
all-or-nothing: every new frame is built and every step is replayed on the
side first; only if all of it succeeds are the datasets updated. The first
failure stops the refresh and names the dataset and the step, and nothing is
changed.

Staleness: each derived dataset records a token for each parent's state
when it was built (the parent's file fingerprint or recipe, plus its steps).
If a parent's token has changed since, the dataset is stale: built from an
older version of its parent.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import polars as pl

from .project_manager import Dataset, Project

DATASET_REFS = "__datasets__"       # in source_params: {name used in params: dataset id}


class GraphError(Exception):
    """The graph can't be rebuilt (a cycle, a missing parent, a recipe that
    can't be replayed). Carries the dataset and, when known, the step."""

    def __init__(self, message: str, dataset: Optional[str] = None, step: Optional[int] = None):
        super().__init__(message)
        self.dataset = dataset
        self.step = step


# --------------------------------------------------------------- structure

def parents_of(project: Project, ds: Dataset) -> List[Dataset]:
    return [project.datasets[i] for i in (ds.source_dataset_ids or []) if i in project.datasets]


def children_map(project: Project) -> Dict[str, List[str]]:
    kids: Dict[str, List[str]] = {d.id: [] for d in project.list_datasets()}
    for d in project.list_datasets():
        for p in d.source_dataset_ids or []:
            if p in kids:
                kids[p].append(d.id)
    return kids


def descendants(project: Project, ids: Iterable[str]) -> Set[str]:
    kids = children_map(project)
    seen: Set[str] = set()
    stack = list(ids)
    while stack:
        i = stack.pop()
        for k in kids.get(i, []):
            if k not in seen:
                seen.add(k)
                stack.append(k)
    return seen


def ancestors(project: Project, ids: Iterable[str]) -> Set[str]:
    seen: Set[str] = set()
    stack = list(ids)
    while stack:
        i = stack.pop()
        d = project.datasets.get(i)
        for p in (d.source_dataset_ids if d else []) or []:
            if p in project.datasets and p not in seen:
                seen.add(p)
                stack.append(p)
    return seen


def topological_order(project: Project, ids: Optional[Iterable[str]] = None) -> List[Dataset]:
    """Datasets (all, or those in `ids`) parents first. Raises GraphError on
    a cycle."""
    wanted = set(ids) if ids is not None else set(project.datasets)
    state: Dict[str, int] = {}          # 1 = visiting, 2 = done
    out: List[Dataset] = []

    def visit(i: str, path: List[str]):
        st = state.get(i)
        if st == 2:
            return
        if st == 1:
            names = [project.datasets[x].name for x in path[path.index(i):]] + [project.datasets[i].name]
            raise GraphError("These datasets depend on each other in a loop: " + " → ".join(names))
        state[i] = 1
        for p in project.datasets[i].source_dataset_ids or []:
            if p in project.datasets:
                visit(p, path + [i])
        state[i] = 2
        if i in wanted:
            out.append(project.datasets[i])

    for i in sorted(project.datasets, key=lambda k: project.datasets[k].metadata.get("created_at", "")):
        visit(i, [])
    return out


def depth_map(project: Project) -> Dict[str, int]:
    """Column for each dataset in a left-to-right lineage drawing."""
    depth: Dict[str, int] = {}
    for d in topological_order(project):
        ps = [p.id for p in parents_of(project, d)]
        depth[d.id] = 1 + max((depth[p] for p in ps), default=-1)
    return depth


# --------------------------------------------------------------- staleness

def state_token(project: Project, ds: Dataset, _memo: Optional[Dict[str, str]] = None) -> str:
    """A short hash of everything that decides a dataset's output: where its
    starting data comes from (file fingerprint, or recipe + parents' tokens,
    or the snapshot itself) and its own steps."""
    memo = _memo if _memo is not None else {}
    if ds.id in memo:
        return memo[ds.id]
    kind = ds.recipe_kind()
    h = hashlib.sha256()
    h.update(kind.encode())
    if kind == "input":
        fp = ds.fingerprint or {}
        base = fp.get("sha256") or f"rows:{_base_height(ds)}:{ds.metadata.get('created_at', '')}"
        h.update(base.encode())
    elif kind == "snapshot":
        h.update(f"snapshot:{ds.id}:{ds.metadata.get('built_at') or ds.metadata.get('created_at', '')}".encode())
    else:
        h.update(json.dumps([ds.source_operation, ds.source_params, ds.source_output], sort_keys=True, default=str).encode())
        for p in parents_of(project, ds):
            h.update(state_token(project, p, memo).encode())
    steps = ds.transformation_pipeline.steps if ds.transformation_pipeline else []
    h.update(json.dumps([[s.operation_id, s.params, bool(getattr(s, "enabled", True))] for s in steps],
                        sort_keys=True, default=str).encode())
    tok = h.hexdigest()[:16]
    memo[ds.id] = tok
    return tok


def _base_height(ds: Dataset) -> int:
    p = ds.transformation_pipeline
    df = p.original_df if p is not None else ds.original_dataframe
    return df.height if df is not None else 0


def mark_built(project: Project, ds: Dataset, memo: Optional[Dict[str, str]] = None) -> None:
    """Record the parents' state this dataset was just built from."""
    memo = memo if memo is not None else {}
    ds.metadata["built_from"] = {p.id: state_token(project, p, memo) for p in parents_of(project, ds)}
    ds.metadata["built_at"] = datetime.now().isoformat(timespec="seconds")


def is_stale(project: Project, ds: Dataset, memo: Optional[Dict[str, str]] = None) -> bool:
    """True when a derived dataset was built from an older version of a
    parent. Datasets with no record (older files) are not called stale."""
    if ds.recipe_kind() != "derived":
        return False
    built = ds.metadata.get("built_from")
    if not built:
        return False
    memo = memo if memo is not None else {}
    return any(built.get(p.id) != state_token(project, p, memo) for p in parents_of(project, ds))


def stale_datasets(project: Project) -> List[Dataset]:
    """Stale datasets, plus every derived dataset downstream of one."""
    memo: Dict[str, str] = {}
    stale = {d.id for d in project.list_datasets() if is_stale(project, d, memo)}
    stale |= {i for i in descendants(project, stale) if project.datasets[i].recipe_kind() == "derived"}
    return [d for d in topological_order(project, stale)]


# ---------------------------------------------------------------- replaying

def resolve_name(params: Dict[str, Any], name: str) -> Optional[str]:
    return (params.get(DATASET_REFS) or {}).get(name)


def run_recipe(project: Project, ds: Dataset, parent_output: Callable[[str], pl.DataFrame],
               ai_manager=None) -> pl.DataFrame:
    """The starting frame of a derived dataset, computed from its parents'
    current output. parent_output(id) gives a parent's output frame."""
    op = ds.source_operation
    params = dict(ds.source_params or {})
    refs = params.pop(DATASET_REFS, {}) or {}
    pids = [p for p in (ds.source_dataset_ids or [])]
    missing = [p for p in pids if p not in project.datasets]
    if missing:
        raise GraphError(f"'{ds.name}' was made from a dataset that no longer exists", ds.name)
    if not pids:
        raise GraphError(f"'{ds.name}' has no parent dataset to rebuild from", ds.name)
    first = parent_output(pids[0])

    if op == "duplicate":
        return first
    if op == "sql_query":
        from caatmaster.services.sql_query_service import SQLQueryService
        from .data_processor import substitute_parameters
        svc = SQLQueryService()
        tables = params.get("tables") or {}
        for table, pid in tables.items():
            if pid not in project.datasets:
                raise GraphError(f"'{ds.name}': the query uses table {table}, whose dataset no longer exists", ds.name)
            svc.register_dataframe(table, parent_output(pid))
        if not tables:
            from caatmaster.services.sql_query_service import sanitize_table_name
            for pid in pids:
                svc.register_dataframe(sanitize_table_name(project.datasets[pid].name), parent_output(pid))
        return svc.execute_query(substitute_parameters(params["query"], project.parameters or {}))

    from caatmaster.services.operation_forms import run

    def other(name: str) -> Optional[pl.DataFrame]:
        pid = refs.get(name)
        if pid is None:     # older recipe without references: match by name
            pid = next((d.id for d in project.list_datasets() if d.name == name), None)
        if pid is None or pid not in project.datasets:
            raise GraphError(f"'{ds.name}': the dataset '{name}' it was made from no longer exists", ds.name)
        return parent_output(pid)

    metrics: Dict[str, Any] = {}
    out, extra = run(op, params, first, dataset_frame=other, parameters=project.parameters or {},
                     ai_manager=ai_manager, metrics=metrics)
    # The checks of the step that made this dataset (statements balance,
    # eliminations net to zero ...) stay with it, refreshed on each rebuild.
    ds.metadata["source_metrics"] = metrics
    if ds.source_output is not None:
        match = [df for n, df in extra if str(n) == str(ds.source_output)]
        if not match:
            raise GraphError(f"'{ds.name}': output '{ds.source_output}' is no longer produced "
                             f"(the values it was split on have changed)", ds.name)
        return match[0]
    if out is None:
        raise GraphError(f"'{ds.name}': the operation produced no dataset", ds.name)
    return out


def replay_steps(ds: Dataset, base: pl.DataFrame, parameters: Dict[str, Any]) -> Tuple[Any, pl.DataFrame]:
    """Apply ds's steps to a new starting frame without touching ds. Returns
    (the new pipeline, its output). Raises GraphError naming the step."""
    from .data_processor import TransformationPipeline, TransformationStep
    old = ds.transformation_pipeline
    pipe = TransformationPipeline(base)
    if old is not None:
        for s in old.steps:
            ns = TransformationStep(s.operation_id, dict(s.params), s.step_number, getattr(s, "enabled", True))
            ns.created_columns = list(getattr(s, "created_columns", []) or [])
            ns.timestamp = s.timestamp
            pipe.steps.append(ns)
        pipe._column_tracking = dict(getattr(old, "_column_tracking", {}) or {})
        pipe.ai_manager = getattr(old, "ai_manager", None)
    pipe.set_parameters(parameters or {})
    for i in range(1, len(pipe.steps) + 1):
        try:
            pipe.apply(i)
        except Exception as e:
            from .operation_registry import OPERATION_REGISTRY
            label = OPERATION_REGISTRY.get(pipe.steps[i - 1].operation_id, {}).get("display_name",
                                                                                 pipe.steps[i - 1].operation_id)
            raise GraphError(f"'{ds.name}', step {i} ({label}): {e}", ds.name, i)
    return pipe, pipe.apply()


# ------------------------------------------------------------------ refresh

@dataclass
class RefreshItem:
    dataset_id: str
    name: str
    kind: str
    action: str              # reread | recomputed | kept
    rows_before: Optional[int] = None
    rows_after: Optional[int] = None
    note: str = ""


@dataclass
class RefreshResult:
    ok: bool
    items: List[RefreshItem] = field(default_factory=list)
    error: str = ""
    failed_dataset: Optional[str] = None
    failed_step: Optional[int] = None

    def summary(self) -> str:
        if not self.ok:
            return f"Nothing was changed. {self.error}"
        n_read = sum(1 for i in self.items if i.action == "reread")
        n_rec = sum(1 for i in self.items if i.action == "recomputed")
        parts = []
        if n_read:
            parts.append(f"re-read {n_read} source file{'s' if n_read != 1 else ''}")
        if n_rec:
            parts.append(f"rebuilt {n_rec} dataset{'s' if n_rec != 1 else ''}")
        return ("Refreshed: " + ", ".join(parts)) if parts else "Everything was already up to date."


def refresh(project: Project, ids: Optional[Iterable[str]] = None, *, reread: bool = True,
            include_descendants: bool = True, ai_manager=None, replay_inputs: bool = False,
            on_progress: Optional[Callable[[str], None]] = None) -> RefreshResult:
    """Rebuild datasets in dependency order, all or nothing.

    ids: the datasets to start from (default: every dataset). With
    include_descendants, everything downstream is rebuilt too. With reread,
    input datasets among them re-read their files (through safe import,
    under their data contracts); otherwise their current data is used.
    Snapshots are kept as they are.
    """
    from .safe_import import safe_read, SafeImportError
    from .project_manager import file_fingerprint

    start = set(ids) if ids is not None else set(project.datasets)
    targets = set(start)
    if include_descendants:
        targets |= descendants(project, start)
    try:
        order = topological_order(project, targets)
    except GraphError as e:
        return RefreshResult(False, error=str(e))

    staged_base: Dict[str, pl.DataFrame] = {}
    staged_pipe: Dict[str, Any] = {}
    staged_out: Dict[str, pl.DataFrame] = {}
    staged_input: Dict[str, Tuple[Any, Dict[str, Any]]] = {}
    items: List[RefreshItem] = []

    def output(pid: str) -> pl.DataFrame:
        if pid in staged_out:
            return staged_out[pid]
        return project.datasets[pid].get_current_dataframe()

    for ds in order:
        kind = ds.recipe_kind()
        before = None
        try:
            before = ds.get_current_dataframe().height
        except Exception:
            pass
        try:
            if kind == "snapshot":
                items.append(RefreshItem(ds.id, ds.name, kind, "kept", before, before, "kept as a snapshot"))
                continue
            if kind == "input":
                if not (reread and ds.id in start and ds.can_refresh()):
                    if not (replay_inputs and ds.id in start):
                        items.append(RefreshItem(ds.id, ds.name, kind, "kept", before, before))
                        continue
                    # Keep the data, but replay its steps (naming any that fail).
                    pipe0 = ds.transformation_pipeline
                    base = pipe0.original_df if pipe0 is not None else ds.original_dataframe
                    pipe, out = replay_steps(ds, base, project.parameters or {})
                    staged_base[ds.id], staged_pipe[ds.id], staged_out[ds.id] = base, pipe, out
                    items.append(RefreshItem(ds.id, ds.name, kind, "replayed", before, out.height))
                    continue
                if on_progress:
                    on_progress(f"Reading {ds.name}…")
                result = safe_read(ds.source_file_path, ds.source_sheet_name, contract=ds.contract)
                tol = int((ds.contract or {}).get("reject_tolerance", 0))
                if not result.passes(tol):
                    r = result.report
                    raise GraphError(f"'{ds.name}': {r.file_name}: {r.statement()}"
                                     + ("" if r.contract_passed else " · data contract not met"), ds.name)
                base = result.frame
                staged_input[ds.id] = (result, file_fingerprint(ds.source_file_path, base, ds.source_sheet_name))
                action = "reread"
            else:
                if on_progress:
                    on_progress(f"Rebuilding {ds.name}…")
                base = run_recipe(project, ds, output, ai_manager)
                action = "recomputed"
            pipe, out = replay_steps(ds, base, project.parameters or {})
        except GraphError as e:
            return RefreshResult(False, items, str(e), e.dataset or ds.name, e.step)
        except SafeImportError as e:
            return RefreshResult(False, items, f"'{ds.name}': {e}", ds.name)
        except Exception as e:
            return RefreshResult(False, items, f"'{ds.name}': {type(e).__name__}: {e}", ds.name)
        staged_base[ds.id], staged_pipe[ds.id], staged_out[ds.id] = base, pipe, out
        items.append(RefreshItem(ds.id, ds.name, kind, action, before, out.height))

    # Everything built: now update the datasets.
    memo: Dict[str, str] = {}
    for ds in order:
        if ds.id not in staged_pipe:
            continue
        old = ds.transformation_pipeline
        new = staged_pipe[ds.id]
        if old is not None:
            # Keep the same pipeline object (the app holds it); take over the
            # replayed state, so the steps aren't run a second time.
            old.original_df = new.original_df
            old.steps = new.steps
            old.parameters = new.parameters
            old._cache = new._cache
        else:
            ds.set_pipeline(new)
        ds.original_dataframe = staged_base[ds.id]
        ds.metadata["row_count"] = staged_base[ds.id].height
        ds.metadata["column_count"] = staged_base[ds.id].width
        ds.metadata["columns"] = list(staged_base[ds.id].columns)
        if ds.id in staged_input:
            result, fp = staged_input[ds.id]
            ds.import_report = result.report.to_dict()
            ds.rejected_rows = result.rejects if result.rejects.height else None
            ds.fingerprint = fp
            ds.metadata["built_at"] = datetime.now().isoformat(timespec="seconds")
    for ds in order:
        if ds.id in staged_pipe and ds.recipe_kind() == "derived":
            mark_built(project, ds, memo)
    return RefreshResult(True, items)


def rebuild_missing(project: Project, ids: Iterable[str]) -> RefreshResult:
    """Rebuild derived datasets whose starting data isn't stored (a workflow,
    or a project saved without its cache). Inputs aren't re-read."""
    return refresh(project, ids, reread=False, include_descendants=False)
