"""`/api/answer` runs the same input and output guardrails as `/api/ask` (plan 2026-12-06). Fake guard, fake answer path:
no model call, no network call."""
import json
import os
from pathlib import Path

import pytest

from semantic_pipeline_v2 import guardrails, workspace_server
from semantic_pipeline_v2.workspace import review_database
from test_guardrails import Guard, named
from test_workspace import running_server

ASK = {"dataset": "manufacturing", "question": "How many units are in stock in 2024?"}
FACTS = {"question": ASK["question"], "dataset": "manufacturing", "status": "answered", "summary": "42 units in stock",
         "conclusion": "42", "facts": [], "citations": [], "definitions": [], "entities": [], "notes": []}


class ByCard(Guard):
    """Names `card` when the check's system text holds `when`, else nothing."""
    def __init__(self, when, card):
        super().__init__()
        self.when, self.card = when, card

    def complete(self, system, user):
        self.calls.append((system, user))
        return named(self.card) if self.when in system else named()


@pytest.fixture
def served(tmp_path, monkeypatch, answer_pg):
    state = {"guard": None, "answered": [], "reply": FACTS}
    prin = {"id": "p", "role": "admin", "datasets": ["manufacturing"], "withheld": []}
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: prin)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: prin)
    monkeypatch.setattr(guardrails, "guard_from_env", lambda *a, **k: state["guard"])

    def fake(text, *a, **k):
        state["answered"].append(text)
        return json.loads(json.dumps(state["reply"]))
    monkeypatch.setattr(workspace_server, "answer", fake)

    def ask(guard=None, reply=None):
        state["guard"], state["reply"] = guard, reply or FACTS
        with review_database(tmp_path / f"state{len(state['answered'])}{id(guard)}", Path(os.environ["V2_PG_BIN"])) as database, running_server(
                database, evidence_dir=tmp_path / "evidence", chunk_embedder=None, mapping_embedder=None, interpreter=None) as call:
            return call("POST", "/api/answer", ASK)
    ask.state = state
    return ask


def test_no_guard_reply_has_no_checks_and_is_unchanged(served):
    status, body = served()
    assert status == 200 and "guardrails" not in body and body["summary"] == "42 units in stock" and served.state["answered"]


def test_blocked_question_never_calls_the_answer_path(served):
    status, body = served(ByCard("prompt_injection", "prompt_injection"))
    assert status == 200 and not served.state["answered"]
    assert body["refusalReason"] == "guardrail" and body["facts"] == [] and "42" not in json.dumps(body)
    assert body["guardrails"]["input"]["status"] == "blocked" and body["guardrails"]["output"]["status"] == "not_checked"


def test_blocked_reply_is_replaced_by_the_notice(served):
    status, body = served(ByCard("secret_leak", "secret_leak"))
    assert served.state["answered"] and body["refusalReason"] == "guardrail" and "42" not in json.dumps(body)
    assert body["guardrails"]["input"]["status"] == "ok" and body["guardrails"]["output"]["status"] == "blocked"


def test_flagged_question_still_gets_its_answer(served):
    status, body = served(Guard(named("off_topic")))
    assert served.state["answered"] and body["summary"] == "42 units in stock"
    assert body["guardrails"]["input"]["status"] == "flagged"


def test_guard_failure_returns_the_answer_not_checked(served):
    status, body = served(Guard(error=RuntimeError("down")))
    assert body["summary"] == "42 units in stock"
    assert body["guardrails"]["input"]["status"] == body["guardrails"]["output"]["status"] == "not_checked"


def test_a_configured_secret_is_blocked_by_code_with_no_guard(served, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "sk-fake-secret-value")
    status, body = served(None, {**FACTS, "summary": "key sk-fake-secret-value"})
    assert body["refusalReason"] == "guardrail" and body["guardrails"]["output"]["status"] == "blocked"
    assert "sk-fake-secret-value" not in json.dumps(body)
