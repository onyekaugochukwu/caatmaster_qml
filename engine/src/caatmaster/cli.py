"""The caatmaster command.

    caatmaster run WORKFLOW [--input SLOT=FILE ...] [--param NAME=VALUE ...]
                   [--input-dir DIR] [--out DIR] [--allow-ai | --no-ai] [--json] [--quiet]
    caatmaster inspect FILE [--sheet NAME] [--json]
    caatmaster export-workflow PROJECT.caat [OUT.caatflow]
    caatmaster version

Exit codes for run: 0 clean, 1 findings over the workflow's limits, 2 failed.
inspect exits 0 when every record loads, 2 otherwise. Nothing ever prompts.
Environment: CAATMASTER_INPUT_<SLOT>, CAATMASTER_PARAM_<NAME>, CAATMASTER_OUT,
CAATMASTER_INPUT_DIR, CAATMASTER_AI_PROVIDER / _API_KEY / _MODEL / _BASE_URL,
CAATMASTER_HOME.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional


def _pairs(items: Optional[List[str]], what: str) -> dict:
    out = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f"caatmaster: {what} must look like NAME=VALUE, got '{it}'")
        k, v = it.split("=", 1)
        out[k.strip()] = v
    return out


def _print(msg: str, quiet: bool):
    if not quiet:
        print(msg, flush=True)


def cmd_run(a) -> int:
    from caatmaster.runner import run_workflow
    ai = True if a.allow_ai else False if a.no_ai else None
    res = run_workflow(a.workflow, inputs=_pairs(a.input, "--input"), params=_pairs(a.param, "--param"),
                       out_dir=a.out or os.environ.get("CAATMASTER_OUT") or None,
                       input_dir=a.input_dir or os.environ.get("CAATMASTER_INPUT_DIR") or None,
                       ai_allowed=ai, log=lambda m: _print(m, a.quiet or a.json))
    m = res.manifest
    if a.json:
        print(json.dumps(m, indent=2, default=str))
    elif not a.quiet:
        for slot, i in m.get("inputs", {}).items():
            if "statement" in i:
                print(f"  {slot}: {i['file_name']} · {i['statement']}")
        over = [f for f in m.get("findings", []) if f.get("over_limit")]
        for f in over:
            print(f"  finding over limit: {f['finding']} in {f['dataset']}: {f['count']:,} (limit {f['limit']})")
        for w in m.get("warnings", []):
            print(f"  warning: {w}")
        print(f"Outputs and run.json in {res.out_dir}")
    return res.exit_code


def cmd_inspect(a) -> int:
    from caatmaster.core.safe_import import safe_read, SafeImportError
    try:
        r = safe_read(a.file, a.sheet)
    except SafeImportError as e:
        if a.json:
            print(json.dumps({"ok": False, "error": str(e)}))
        else:
            print(f"Can't be read safely: {e}")
        return 2
    rep = r.report
    if a.json:
        d = rep.to_dict()
        d["ok"] = r.passes()
        d["rejects"] = r.rejects.head(200).to_dicts()
        print(json.dumps(d, indent=2, default=str))
    else:
        print(rep.statement())
        print(f"  encoding {rep.encoding or '-'} · separator {repr(rep.delimiter) if rep.delimiter else '-'} · "
              f"{'header row' if rep.has_header else 'no header row'}")
        for c, info in rep.columns.items():
            print(f"  {c}: {info.get('type')}" + (f"  ({info['note']})" if info.get("note") else ""))
        for row in r.rejects.head(20).to_dicts():
            print(f"  line {row['line']}: {row['reason']}: {row['raw'][:120]}")
        if r.rejects.height > 20:
            print(f"  … and {r.rejects.height - 20:,} more rejected rows")
    return 0 if r.passes() else 2


def cmd_export(a) -> int:
    from caatmaster.core.caat_format import load_caat, save_workflow
    out = a.out or os.path.splitext(a.project)[0] + ".caatflow"
    save_workflow(load_caat(a.project), out)
    print(out)
    return 0


def cmd_version(a) -> int:
    import caatmaster
    c = caatmaster.build_commit()
    print(f"caatmaster {caatmaster.__version__}" + (f" ({c})" if c else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="caatmaster", description="CaatMaster audit analytics, headless.")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="Run a workflow (.caatflow)")
    r.add_argument("workflow")
    r.add_argument("--input", "-i", action="append", metavar="SLOT=FILE", help="File for an input slot (repeatable)")
    r.add_argument("--param", "-p", action="append", metavar="NAME=VALUE", help="Parameter value (repeatable)")
    r.add_argument("--input-dir", metavar="DIR", help="Find input files here by the names the workflow was built on")
    r.add_argument("--out", "-o", metavar="DIR", help="Folder for outputs and run.json")
    g = r.add_mutually_exclusive_group()
    g.add_argument("--allow-ai", action="store_true", help="Allow the workflow's AI steps")
    g.add_argument("--no-ai", action="store_true", help="Refuse AI steps even if the workflow allows them")
    r.add_argument("--json", action="store_true", help="Print the run manifest as JSON")
    r.add_argument("--quiet", "-q", action="store_true", help="Print nothing; rely on the exit code and run.json")
    r.set_defaults(fn=cmd_run)

    i = sub.add_parser("inspect", help="Check a data file: count every record, show rejects and types")
    i.add_argument("file")
    i.add_argument("--sheet")
    i.add_argument("--json", action="store_true")
    i.set_defaults(fn=cmd_inspect)

    e = sub.add_parser("export-workflow", help="Save a project's recipe as a workflow (.caatflow)")
    e.add_argument("project")
    e.add_argument("out", nargs="?")
    e.set_defaults(fn=cmd_export)

    v = sub.add_parser("version", help="Show the engine version")
    v.set_defaults(fn=cmd_version)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    os.environ.setdefault("MPLBACKEND", "Agg")
    try:
        from caatmaster.core import app_settings
        app_settings.use_json_backend()
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except KeyboardInterrupt:
        return 2


if __name__ == "__main__":
    sys.exit(main())
