"""Findings register: each finding carried across runs with its owner,
management response, due date, status and history.

A finding is keyed by its dataset and test (flag column, or the dataset's
import or whole-dataset checks), so the same test on next month's data
updates the same entry. The register lives in the project
(project.findings_register) and is saved with it.

  merge(project, findings)  findings as raised now, joined with what the
                            register knows; read-only, for display
  sync(project, findings)   records a run: first/last seen, counts, history;
                            a resolved finding raised again is reopened
  update(project, key, ...) the auditor's fields: status, owner, response...

Nothing is decided automatically except two plain rules: a finding raised
again after being marked resolved is reopened, and an open finding past its
due date is overdue.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

STATUSES = ["Open", "In progress", "Resolved", "Accepted risk"]
SEVERITIES = ["High", "Medium", "Low"]
EDITABLE = {"status", "owner", "response", "due_date", "severity", "notes", "communicate"}
HISTORY_KEEP = 24


def key_of(f: Dict[str, Any]) -> str:
    return f"{f.get('datasetId') or f.get('dataset')}::{f['column']}"


def _register(project) -> Dict[str, Dict[str, Any]]:
    reg = getattr(project, "findings_register", None)
    if reg is None:
        reg = {}
        project.findings_register = reg
    return reg


def _overdue(e: Dict[str, Any], today: dt.date) -> bool:
    if e.get("status") in ("Resolved", "Accepted risk") or not e.get("due_date"):
        return False
    try:
        return dt.date.fromisoformat(str(e["due_date"])[:10]) < today
    except ValueError:
        return False


def _blank(f: Dict[str, Any]) -> Dict[str, Any]:
    return {"key": key_of(f), "dataset": f.get("dataset"), "datasetId": f.get("datasetId"), "column": f["column"],
            "title": f.get("label") or f["column"].replace("_", " "), "status": "Open", "severity": "",
            "owner": "", "response": "", "due_date": "", "notes": "", "communicate": False,
            "first_seen": None, "last_seen": None, "last_count": None, "history": [], "raised": True}


def merge(project, findings: List[Dict[str, Any]], today: Optional[dt.date] = None) -> List[Dict[str, Any]]:
    """Findings raised now, each with its register fields (or 'New'), then
    register entries no longer raised, so they stay visible until closed."""
    today = today or dt.date.today()
    reg = _register(project) if project is not None else {}
    out, seen = [], set()
    for f in findings:
        k = key_of(f)
        seen.add(k)
        e = reg.get(k)
        row = dict(f)
        row["key"] = k
        if e:
            row.update({x: e.get(x) for x in ("status", "owner", "response", "due_date", "severity", "notes",
                                              "communicate", "first_seen", "last_seen", "last_count")})
            row["registered"] = True
            row["change"] = (None if e.get("last_count") is None or e["last_count"] == f.get("count")
                             else f.get("count", 0) - e["last_count"])
        else:
            row.update({"status": "New", "owner": "", "response": "", "due_date": "", "severity": "", "notes": "",
                        "communicate": False, "registered": False, "change": None})
        row["raised"] = True
        row["overdue"] = _overdue(row, today)
        out.append(row)
    for k, e in reg.items():
        if k in seen or e.get("status") in ("Resolved", "Accepted risk"):
            continue
        out.append({"key": k, "dataset": e.get("dataset"), "datasetId": e.get("datasetId"), "column": e["column"],
                    "label": e.get("title"), "count": 0, "total": 0, "share": 0.0, "step": 0, "op": "",
                    "hasReport": False, "kind": "register", "registered": True, "raised": False,
                    "detail": f"not raised in the current data (last {e.get('last_count') or 0:,} on {str(e.get('last_seen') or '')[:10]}): "
                              "confirm it is resolved",
                    **{x: e.get(x) for x in ("status", "owner", "response", "due_date", "severity", "notes", "communicate",
                                             "first_seen", "last_seen", "last_count")},
                    "change": None, "overdue": _overdue(e, today)})
    return out


def sync(project, findings: List[Dict[str, Any]], run_label: str = "", when: Optional[str] = None) -> Dict[str, Any]:
    """Record the findings of a run in the register. Returns a summary
    {new, reopened, still_open, no_longer_raised}."""
    when = when or dt.datetime.now().isoformat(timespec="seconds")
    reg = _register(project)
    summary = {"new": [], "reopened": [], "still_raised": [], "no_longer_raised": []}
    seen = set()
    for f in findings:
        k = key_of(f)
        seen.add(k)
        e = reg.get(k)
        if e is None:
            e = reg[k] = _blank(f)
            e["first_seen"] = when
            summary["new"].append(k)
        else:
            # A resolved finding is reopened when it is raised again: after
            # it had cleared, or with a different number of rows than when
            # it was resolved. Resolving it while the same data is still
            # loaded doesn't reopen it on the next save.
            changed = (not e.get("raised")) or (e.get("resolved_count") is not None and f.get("count") != e.get("resolved_count"))
            if e.get("status") == "Resolved" and changed:
                e["status"] = "Open"
                e.pop("resolved_count", None)
                e["notes"] = (e.get("notes") or "") + f"{' ' if e.get('notes') else ''}[Reopened {when[:10]}: raised again]"
                summary["reopened"].append(k)
            else:
                summary["still_raised"].append(k)
        e.update({"dataset": f.get("dataset"), "title": f.get("label") or e.get("title"), "last_seen": when,
                  "last_count": f.get("count"), "raised": True})
        e["history"] = (e.get("history") or [])[-(HISTORY_KEEP - 1):] + [{"at": when, "count": f.get("count"), "run": run_label}]
    for k, e in reg.items():
        if k not in seen and e.get("raised"):
            e["raised"] = False
            e["history"] = (e.get("history") or [])[-(HISTORY_KEEP - 1):] + [{"at": when, "count": 0, "run": run_label}]
            summary["no_longer_raised"].append(k)
    return summary


def update(project, key: str, field: str, value: Any, finding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Set one of the auditor's fields. A finding not yet in the register
    is added (with `finding` as raised now)."""
    if field not in EDITABLE:
        raise ValueError(f"Findings register: {field!r} can't be edited (editable: {', '.join(sorted(EDITABLE))})")
    if field == "status" and value not in STATUSES:
        raise ValueError(f"Findings register: status must be one of {', '.join(STATUSES)}")
    if field == "severity" and value not in SEVERITIES + [""]:
        raise ValueError(f"Findings register: severity must be one of {', '.join(SEVERITIES)}")
    if field == "due_date" and value:
        try:
            dt.date.fromisoformat(str(value)[:10])
        except ValueError:
            raise ValueError(f"Findings register: due date {value!r} isn't a date (YYYY-MM-DD)")
        value = str(value)[:10]
    if field == "communicate":
        value = bool(value)
    reg = _register(project)
    e = reg.get(key)
    if e is None:
        if not finding:
            raise ValueError(f"Findings register: no finding {key!r}")
        e = reg[key] = _blank(finding)
        when = dt.datetime.now().isoformat(timespec="seconds")
        e.update(first_seen=when, last_seen=when, last_count=finding.get("count"),
                 history=[{"at": when, "count": finding.get("count"), "run": "app"}])
    if field == "status" and value == "Resolved":
        e["resolved_count"] = e.get("last_count") if not finding else finding.get("count", e.get("last_count"))
    e[field] = value
    return e


def rows(project, today: Optional[dt.date] = None) -> List[Dict[str, Any]]:
    """The register as rows for reports and exports, open items first."""
    today = today or dt.date.today()
    order = {"Open": 0, "In progress": 1, "Accepted risk": 2, "Resolved": 3}
    out = []
    for e in _register(project).values():
        out.append({"finding": e.get("title"), "dataset": e.get("dataset"), "severity": e.get("severity") or "",
                    "status": e.get("status"), "owner": e.get("owner") or "", "due": e.get("due_date") or "",
                    "overdue": _overdue(e, today), "response": e.get("response") or "",
                    "raised_now": bool(e.get("raised")), "last_count": e.get("last_count"),
                    "first_seen": str(e.get("first_seen") or "")[:10], "last_seen": str(e.get("last_seen") or "")[:10],
                    "communicate": bool(e.get("communicate"))})
    out.sort(key=lambda r: (order.get(r["status"], 9), {"High": 0, "Medium": 1, "Low": 2}.get(r["severity"], 3), r["finding"] or ""))
    return out
