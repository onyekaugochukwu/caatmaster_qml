"""AI assistant: chat model, provider settings, and the bridge to the
engine's agent (services/agent_runner.py). Mixed into Backend.

Calls run on a worker thread with their own asyncio loop; results come
back to the GUI thread through a queued signal. Operations and new
datasets proposed by the AI are never applied here: the operation opens in
the normal OperationDialog for review, a dataset needs an explicit click.
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from .models import DictListModel, PolarsTableModel
from .ops import OpsMixin

CHAT_KEYS = ["id", "role", "kind", "text", "op", "opName", "params", "image", "sql", "name", "rows", "status"]


class AiMixin(OpsMixin):
    aiChanged = Signal()
    aiOpenOperation = Signal(str, "QVariantMap", str)   # op, params, message id
    _aiResult = Signal(object)

    def _init_ai(self):
        self.chat = DictListModel(CHAT_KEYS, self)
        self.aiPreview = PolarsTableModel(parent=self)
        self._ai_busy = False
        self._ai_turn = ""
        self._ai_history: List[str] = []
        self._ai_pending: Dict[str, Any] = {}
        self._ai_tmp = Path(tempfile.mkdtemp(prefix="caatmaster_ai_"))
        self._aiResult.connect(self._on_ai_result)
        try:
            from caatmaster.services.ai_service import AgentChat, create_ai_manager
            self.ai_manager = create_ai_manager()
            self.agent_chat = AgentChat(self.ai_manager)
        except Exception as e:  # AI is optional; the rest of the app works without it
            self.ai_manager = None
            self.agent_chat = None
            print(f"AI unavailable: {e}")

    def _attach_ai(self):
        if self.project and self.ai_manager:
            for ds in self.project.list_datasets():
                if ds.transformation_pipeline:
                    ds.transformation_pipeline.set_ai_manager(self.ai_manager)

    # ------------------------------------------------------------ settings
    @Property(bool, notify=aiChanged)
    def aiConfigured(self):
        return bool(self.ai_manager and self.ai_manager.providers)

    @Property(str, notify=aiChanged)
    def aiProviderLabel(self):
        if not self.aiConfigured:
            return "Not connected"
        from caatmaster.services.ai_service import AIProviderFactory
        name = self.ai_manager.default_provider
        if name not in self.ai_manager.providers:
            name = next(iter(self.ai_manager.providers))
        p = self.ai_manager.providers[name]
        return f"{AIProviderFactory.get_display_name(name)} · {getattr(p, 'model', '') or ''}".strip(" ·")

    @Property("QVariantList", notify=aiChanged)
    def aiProviders(self):
        from caatmaster.services.ai_service import AIProviderFactory, BaseAIProvider, get_ai_credentials
        out = []
        for key in AIProviderFactory.list_providers():
            cfg = BaseAIProvider.DEFAULT_CONFIGS.get(key, {})
            try:
                creds = get_ai_credentials(key) or {}
            except Exception:
                creds = {}
            live = self.ai_manager.providers.get(key) if self.ai_manager else None
            out.append({"key": key, "label": AIProviderFactory.get_display_name(key),
                        "local": AIProviderFactory.is_local_provider(key),
                        "needsKey": AIProviderFactory.requires_api_key(key),
                        "configured": live is not None, "hasKey": bool(creds.get("api_key")),
                        "model": (creds.get("model") or (getattr(live, "model", None)) or (cfg.get("models") or [""])[0]),
                        "models": cfg.get("models", []), "baseUrl": creds.get("base_url") or cfg.get("base_url", ""),
                        "isDefault": bool(self.ai_manager and self.ai_manager.default_provider == key and live)})
        return out

    @Slot(str, str, str, str, bool)
    def saveAiProvider(self, key: str, api_key: str, model: str, base_url: str, make_default: bool):
        from caatmaster.services.ai_service import get_ai_credentials, save_ai_credentials
        try:
            if not api_key:  # keep the stored key when the field was left blank
                api_key = (get_ai_credentials(key) or {}).get("api_key") or ""
            save_ai_credentials(key, api_key, model or None, base_url or None)
            self.ai_manager.add_provider(key, api_key, model or None, base_url or None)
            if make_default or len(self.ai_manager.providers) == 1:
                save_ai_credentials("default_provider", key, None, None)
                self.ai_manager.default_provider = key
            self._attach_ai()
            self.aiChanged.emit()
            self.toast.emit("AI provider saved", "success")
        except Exception as e:
            self.toast.emit(f"Couldn't save the provider: {e}", "error")

    @Slot(str)
    def removeAiProvider(self, key: str):
        from caatmaster.services.ai_service import save_ai_credentials
        if self.ai_manager:
            self.ai_manager.remove_provider(key)
            save_ai_credentials(key, "", None, None)
            self.aiChanged.emit()

    # ------------------------------------------------------------ chat
    @Property(bool, notify=aiChanged)
    def aiBusy(self):
        return self._ai_busy

    def _add_msg(self, **kw) -> str:
        item = {k: kw.get(k, "") for k in CHAT_KEYS}
        item["id"] = item["id"] or uuid.uuid4().hex[:10]
        item["params"] = kw.get("params") or {}
        self.chat.append(item)
        return item["id"]

    def _row(self, mid: str) -> int:
        return next((r for r, i in enumerate(self.chat.items) if i["id"] == mid), -1)

    def _update_msg(self, mid: str, **kw):
        r = self._row(mid)
        if r >= 0:
            self.chat.update_row(r, **kw)

    def _remove_msg(self, mid: str):
        r = self._row(mid)
        if r >= 0:
            self.chat.remove_row(r)

    @Slot(str)
    def sendAi(self, message: str):
        message = message.strip()
        if not message or self._ai_busy:
            return
        if not self.aiConfigured:
            self.toast.emit("Connect an AI provider first", "info")
            return
        self._add_msg(role="user", kind="text", text=message)
        typing_id = self._add_msg(role="assistant", kind="typing")
        self._ai_busy = True
        self.aiChanged.emit()

        from caatmaster.services.agent_runner import build_context, run_turn
        datasets, tables, active_df, active_name = {}, {}, None, ""
        if self.project:
            for d in self.project.list_datasets():
                try:
                    df = self._frame if (self.dataset and d.id == self.dataset.id) else d.get_current_dataframe()
                except Exception:
                    continue
                datasets[d.name] = df
                from .backend import sql_name
                tables[sql_name(d.name)] = df
            if self.dataset:
                active_df, active_name = self._frame, self.dataset.name
        context = build_context(self._ai_history, self.project.name if self.project else "",
                                (self.project.client_name or "") if self.project else "",
                                datasets, active_name, list(tables))
        self._ai_history.append(f"User: {message}")
        turn = uuid.uuid4().hex
        self._ai_turn = turn

        def work():
            loop = asyncio.new_event_loop()
            try:
                res = loop.run_until_complete(run_turn(self.ai_manager, self.agent_chat, context, message,
                                                       active_df, datasets, tables))
            except Exception as e:
                res = {"kind": "error", "text": str(e)}
            finally:
                loop.close()
            res["_turn"], res["_typing"] = turn, typing_id
            self._aiResult.emit(res)

        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def cancelAi(self):
        if self._ai_busy:
            self._ai_turn = ""
            self._ai_busy = False
            for i in [i for i in self.chat.items if i["kind"] == "typing"]:
                self._remove_msg(i["id"])
            self._add_msg(role="assistant", kind="text", text="Stopped.")
            self.aiChanged.emit()

    def _on_ai_result(self, res: dict):
        self._remove_msg(res["_typing"])
        if res["_turn"] != self._ai_turn:  # cancelled
            return
        self._ai_busy = False
        kind, text = res["kind"], res.get("text", "")
        self._ai_history = (self._ai_history + [f"Assistant: {text}"])[-16:]
        if kind == "operation":
            op = res["operation_id"]
            name = self._registry.get(op, {}).get("display_name", op)
            self._add_msg(role="assistant", kind="operation", text=text, op=op, opName=name,
                          params=res["params"], status="pending",
                          sql=self.describe_step(op, res["params"]))
        elif kind == "dataset":
            mid = self._add_msg(role="assistant", kind="dataset", text=text, sql=res["sql"], name=res["name"],
                                rows=f"{res['result'].height:,} rows × {res['result'].width} columns", status="pending")
            self._ai_pending[mid] = res["result"]
        elif kind == "chart":
            path = self._ai_tmp / f"{uuid.uuid4().hex}.png"
            path.write_bytes(res["image"])
            self._add_msg(role="assistant", kind="chart", text=text, image=QUrl.fromLocalFile(str(path)).toString())
        elif kind == "error":
            self._add_msg(role="assistant", kind="error", text=text)
        else:
            self._add_msg(role="assistant", kind="text", text=text, sql=res.get("sql", ""))
        self.aiChanged.emit()

    @Slot(str)
    def reviewAiProposal(self, mid: str):
        item = next((i for i in self.chat.items if i["id"] == mid), None)
        if not item:
            return
        if item["kind"] == "operation":
            self.aiOpenOperation.emit(item["op"], item["params"], mid)
        elif item["kind"] == "dataset" and mid in self._ai_pending:
            df = self._ai_pending.pop(mid)
            ds = self.add_derived_dataset(item["name"] or "AI_dataset", df,
                                          [self.dataset.id] if self.dataset else [], "ai_agent")
            self._update_msg(mid, status="applied")
            self._ai_history.append(f"System: the auditor approved and created dataset '{ds.name}' ({df.height} rows).")
            self.toast.emit(f"Created {ds.name}", "success")

    @Slot(str, bool)
    def markAiProposal(self, mid: str, applied: bool):
        item = next((i for i in self.chat.items if i["id"] == mid), None)
        if item:
            self._update_msg(mid, status="applied" if applied else "dismissed")
            self._ai_pending.pop(mid, None)
            verb = "approved and applied" if applied else "dismissed"
            self._ai_history.append(f"System: the auditor {verb} the proposed {item['opName'] or item['name']}.")

    @Slot(str, result="QVariantList")
    def aiPreviewRows(self, mid: str):
        df = self._ai_pending.get(mid)
        if df is None:
            return []
        return [list(map(str, df.columns))] + [[("" if v is None else str(v)) for v in r] for r in df.head(5).rows()]

    @Slot()
    def clearAi(self):
        self.chat.set_items([])
        self._ai_history = []
        self._ai_pending = {}
        self.aiChanged.emit()
