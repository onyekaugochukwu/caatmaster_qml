"""Scripted AI provider for screenshots and tests: no network, deterministic.
Not used in normal runs."""
from __future__ import annotations

import json
from typing import Dict, List

SCRIPT = [
    # (substring of user question, decision, follow-up answer for queries)
    ("self-approved", {"type": "query", "sql": "SELECT COUNT(*) AS n, SUM(Amount) AS total FROM GL_Journal_FY2026 WHERE Posted_By = Approved_By",
                       "reason": "Count self-approved journals"},
     "**35 journals** were posted and approved by the same person, totalling **₦28.4m**.\n\n"
     "Most sit with *s.okoro* and *t.adeyemi*. These break the segregation-of-duties control; I'd test the seven above the ₦1m threshold first."),
    ("filter", {"type": "operation", "operation_id": "filter_advanced",
              "params": {"conditions": [{"column": "Amount", "operator": ">=", "value": 4500000},
                                        {"column": "Amount", "operator": "<", "value": 5000000}],
                         "combine_operator": "AND"},
              "reason": "I can narrow the journal to entries just under the ₦5m approval limit so you can review them together."}, ""),
    ("chart", {"type": "chart", "dataset": "GL_Journal_FY2026", "chart_type": "bar",
               "params": {"category_column": "Account", "value_column": "Amount"},
               "reason": "Consulting and Marketing carry the largest totals."}, ""),
    ("dataset", {"type": "dataset", "name": "Near_limit_consulting",
                 "sql": "SELECT * FROM GL_Journal_FY2026 WHERE Account = '6400 Consulting' AND Amount BETWEEN 4500000 AND 4999999.99",
                 "reason": "A working dataset of consulting journals just under the approval limit."}, ""),
]


def install(manager):
    from caatmaster.services.ai_service import AIResponse, BaseAIProvider

    class ScriptedProvider(BaseAIProvider):
        def __init__(self):
            super().__init__("", "scripted-demo", "")
            self.pending_answer = ""

        def initialize(self):
            return True

        @property
        def provider_name(self):
            return "demo"

        async def complete(self, messages: List[Dict[str, str]], temperature=0.1, max_tokens=4000, response_format=None):
            user = messages[-1]["content"]
            question = user.split("User Question:")[-1].split("\n")[0].lower() if "User Question:" in user else user.lower()
            if "Query result" in user or "query result" in user or "SQL" in user and self.pending_answer and "decide" not in user:
                if self.pending_answer and ("result" in user.lower()):
                    a, self.pending_answer = self.pending_answer, ""
                    return AIResponse(content=a, model=self.model, provider="demo")
            for key, decision, follow in SCRIPT:
                if key in question:
                    self.pending_answer = follow
                    return AIResponse(content=json.dumps(decision), model=self.model, provider="demo")
            return AIResponse(content=json.dumps({"type": "answer", "answer": "I can help with that."}), model=self.model, provider="demo")

    manager.providers["demo"] = ScriptedProvider()
    manager.default_provider = "demo"
