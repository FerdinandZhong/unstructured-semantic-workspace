"""V2_ASK_FIRST (28 November 2026), written before the code: with the agent on, the older path answers first and the
loop runs only when the older reply is not final. Both engines are fakes behind the real `/api/ask` route: the older
one at `answer_path.answer` (so `_answer` registers, masks and checks access as always), the loop at `ask_agent.answer`."""
import json
from types import SimpleNamespace

import pytest

from semantic_pipeline_v2 import answer_path, ask_actions, ask_agent, workspace_server
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_trace import ANSWER
from test_answer_plan import MFG

ID = "ef" * 16
BASE = {"definitions": [], "facts": [], "citations": [], "conclusion": None, "entities": [], "notes": []}
ANSWERED = {**BASE, "status": "answered", "reason": None, "summary": "42 orders.", "conclusion": 42}
WITHHELD = {**BASE, "status": "refused", "reason": "The source that answers this question is withheld for this account.",
            "refusalReason": "source withheld"}
CLARIFY = {**BASE, "status": "clarify", "reason": "Which order count?", "summary": "Which order count?",
           "hints": [{"label": "Orders placed", "text": "How many orders were placed in 2023?"}], "hintKind": "choice"}
NOT_STATED = {**BASE, "status": "refused", "reason": "The data and documents do not hold it.", "refusalReason": "no supported answer"}
REJECTED = {**BASE, "status": "refused", "reason": answer_path.PASSAGE_NO, "refusalReason": "no supported answer"}
NO_MODEL = {**BASE, "status": "refused", "reason": "The question could not be planned, because the model could not be reached: x",
            "refusalReason": "model unavailable"}
LOOP_ANSWER = {**BASE, "status": "answered", "reason": None, "summary": "Loop: 7 orders.", "conclusion": 7, "conversation": "c1",
               "agent": {"model": "mistral:x", "usage": {"modelCalls": 4, "toolCalls": 3}}}
LOOP_REFUSAL = {**BASE, "status": "refused", "reason": "No checked answer.", "refusalReason": "agent", "conversation": "c2",
                "agent": {"model": "mistral:x", "usage": {"modelCalls": 5, "toolCalls": 9}, "refusal": "timeout"}}
Q = "How many orders were placed in 2023?"


@pytest.fixture
def served(answer_pg, tmp_path, monkeypatch):
    from test_ask_history import Chat
    import test_workspace
    from test_workspace import running_server
    prin = {"id": "p", "role": "admin", "datasets": [MFG], "withheld": []}
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: prin)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: prin)
    slow = test_workspace.HTTPConnection
    monkeypatch.setattr(test_workspace, "HTTPConnection", lambda host, port, timeout=5: slow(host, port, timeout=60))
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    for name in ("V2_ASK_FIRST", "V2_ASK_PLAN", "V2_ASK_VERIFY", "V2_ASK_AGENT_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    chat = Chat(None)
    with running_server(answer_pg, evidence_dir=tmp_path / "evidence", chunk_embedder=None, mapping_embedder=None,
                        interpreter=SimpleNamespace(chat=chat), catalog_chat=None, iceberg=None) as call:
        yield call, prin, chat


@pytest.fixture
def engines(monkeypatch):
    """Set the older reply and the loop's reply (a dict, or an exception to raise); `calls` records who ran, in order."""
    got = SimpleNamespace(older=ANSWERED, loop=LOOP_ANSWER, calls=[], limits=[], during=None)

    def older(text, workspace, principal, **k):
        from semantic_pipeline_v2 import ask_trace
        got.calls.append(("older", text, k.get("definition")))
        ask_trace.count("modelCalls")          # two model calls, counted as answer_path counts them (R-M1)
        ask_trace.count("modelCalls")
        return dict(got.older)

    def agent(req, principal, writer, dataset, text, history, conversation=None):
        got.calls.append(("loop", text, conversation))
        got.limits.append(ask_agent.LIMITS.get() if hasattr(ask_agent, "LIMITS") else "no LIMITS")
        if got.during:
            got.during()
        if isinstance(got.loop, Exception):
            raise got.loop
        return {**got.loop, "agent": {**got.loop["agent"], "usage": dict(got.loop["agent"]["usage"])}}
    monkeypatch.setattr(answer_path, "answer", older)
    monkeypatch.setattr(ask_agent, "answer", agent)
    return got


def ask(call, **extra):
    status, out = call("POST", "/api/ask", {"dataset": MFG, "text": Q, "context": {}, **extra})
    assert status == 200, out
    return out["result"]


def who(got):
    return [c[0] for c in got.calls]


def test_an_older_answer_is_returned_and_the_loop_never_runs(served, engines):
    out = ask(served[0])
    assert who(engines) == ["older"] and out["conclusion"] == 42, out
    assert out["agent"]["usage"] == {"first": "planner", "plannerCalls": 2, "modelCalls": 2}, out     # R-M1: older alone


def test_an_access_refusal_is_returned_at_once_and_never_retried_through_the_loop(served, engines):
    call, prin, _ = served
    prin["withheld"] = ["closed-memo"]
    engines.older = WITHHELD
    out = ask(call)
    assert who(engines) == ["older"] and out["status"] == "refused" and out["refusalReason"] == "source withheld", out
    assert "fallback" not in out["agent"]["usage"]


def test_a_dataset_the_account_cannot_read_reaches_neither_engine(served, engines):
    call, prin, _ = served
    prin["datasets"] = []
    status, out = call("POST", "/api/ask", {"dataset": MFG, "text": Q, "context": {}})
    assert status == 403 and engines.calls == [], out


def test_a_clarification_runs_the_loop_and_its_answer_is_returned(served, engines):
    engines.older = CLARIFY
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7, out
    # the loop's own counts, once: the older path's calls are never added to them
    # R-M1, fallback: the true total and its split; the loop's own counts are never summed twice
    assert out["agent"]["usage"] == {"modelCalls": 6, "plannerCalls": 2, "loopCalls": 4, "toolCalls": 3, "first": "planner",
                                     "fallback": "clarify"}, out


def test_a_clarification_stands_when_the_loop_does_not_finish(served, engines):
    engines.older, engines.loop = CLARIFY, LOOP_REFUSAL
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["status"] == "clarify" and out["reason"] == "Which order count?", out
    assert out["hints"] and "conversation" not in out, out    # the older path's question: no loop run to resume
    assert out["agent"]["usage"] == {"modelCalls": 7, "plannerCalls": 2, "loopCalls": 5, "toolCalls": 9, "first": "planner",
                                     "fallback": "clarify", "returned": "planner"}, out     # R-M1: kept clarification
    engines.calls, engines.loop = [], RuntimeError("the loop broke")
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["status"] == "clarify" and out["reason"] == "Which order count?", out


@pytest.mark.parametrize("older, code", [(REJECTED, "verify_rejected"), (NO_MODEL, "model_error"), (NOT_STATED, "refused")])
def test_a_refusal_that_is_no_access_decision_runs_the_loop(served, engines, older, code):
    engines.older = older
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7, out
    assert out["agent"]["usage"]["fallback"] == code, out
    engines.calls, engines.loop = [], LOOP_REFUSAL      # a refusal after a refusal: the loop's result is returned
    out = ask(served[0])
    assert out["reason"] == "No checked answer." and out["agent"]["usage"]["fallback"] == code, out


def test_first_agent_runs_the_loop_only_as_today(served, engines, monkeypatch):
    monkeypatch.setenv("V2_ASK_FIRST", "agent")
    out = ask(served[0])
    assert who(engines) == ["loop"] and out["conclusion"] == 7, out
    assert engines.limits == [None], engines.limits                 # the loop's plan step and time as today
    assert out["agent"]["usage"]["first"] == "agent" and "fallback" not in out["agent"]["usage"], out
    assert out["agent"]["usage"]["modelCalls"] == 4 and "plannerCalls" not in out["agent"]["usage"], out    # loop alone


def test_with_the_agent_off_only_the_older_path_runs_and_the_reply_is_as_today(served, engines, monkeypatch):
    monkeypatch.delenv("V2_ASK_AGENT")
    engines.older = CLARIFY
    out = ask(served[0])
    assert who(engines) == ["older"] and out["status"] == "clarify" and "agent" not in out, out


def test_the_loop_gets_the_time_the_older_path_left_and_no_plan_step(served, engines, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "100")
    now = [1000.0]
    monkeypatch.setattr(ask_actions, "_clock", lambda: now[0])

    def slow(text, workspace, principal, **k):
        from semantic_pipeline_v2 import ask_trace
        engines.calls.append(("older", text, None))
        ask_trace.count("modelCalls")
        now[0] += 30                                               # the older path took 30 seconds
        return dict(CLARIFY)
    monkeypatch.setattr(answer_path, "answer", slow)
    ask(served[0])
    assert engines.limits == [{"seconds": 70.0, "plan": False}], engines.limits
    monkeypatch.setenv("V2_ASK_PLAN", "1")                         # only an explicit 1 keeps the plan step
    ask(served[0])
    assert engines.limits[-1] == {"seconds": 70.0, "plan": True}, engines.limits
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "35")           # 5 seconds left: too little for the loop, never run
    engines.calls = []
    out = ask(served[0])
    assert who(engines) == ["older"] and out["status"] == "clarify", out
    assert out["agent"]["usage"] == {"first": "planner", "fallback_skipped": "time", "plannerCalls": 1, "modelCalls": 1}, out


def test_the_time_before_the_older_path_counts_against_the_limit_too(served, engines, monkeypatch):
    """M-2: the question's limit starts when the request does: the rewrite and routing calls before the engines count."""
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "100")
    now = [1000.0]
    monkeypatch.setattr(ask_actions, "_clock", lambda: now[0])
    real = ask_actions.routed

    def slow_route(*a, **k):
        now[0] += 20                                               # routing took 20 seconds
        return real(*a, **k)

    def slow(text, workspace, principal, **k):
        now[0] += 30
        return dict(CLARIFY)
    monkeypatch.setattr(ask_actions, "routed", slow_route)
    monkeypatch.setattr(answer_path, "answer", slow)
    ask(served[0])
    assert engines.limits == [{"seconds": 50.0, "plan": False}], engines.limits


def test_the_loop_reads_the_limits_set_for_its_request(monkeypatch):
    monkeypatch.delenv("V2_ASK_AGENT_MAX_SECONDS", raising=False)     # M-6: independent of the developer's shell
    monkeypatch.delenv("V2_ASK_PLAN", raising=False)
    token = ask_agent.LIMITS.set({"seconds": 70.0, "plan": False})
    try:
        assert loop.budget()[1] == 70.0 and loop.planning() is False
    finally:
        ask_agent.LIMITS.reset(token)
    assert loop.budget()[1] == 180.0 and loop.planning() is True


def test_one_trace_runs_on_while_the_loop_takes_over(served, engines):
    """M-1: when the loop takes over, its steps start again from waiting (never a finished step that turns again), and the
    route step says a fallback happened and why."""
    from semantic_pipeline_v2 import ask_trace
    call, _, _ = served
    engines.older = CLARIFY
    live = []

    def during():
        ask_trace.mark("understand")
        live.append(call("GET", f"/api/ask/progress?id={ID}&dataset={MFG}"))
    engines.during = during
    status, out = call("POST", "/api/ask", {"dataset": MFG, "text": Q, "context": {}, "requestId": ID})
    assert status == 200 and [s["key"] for s in out["trace"]] == [k for k, _ in ANSWER], out
    assert out["trace"][0]["detail"]["fallback"] == "clarify", out["trace"][0]
    assert len(live) == 1 and live[0][0] == 200 and live[0][1]["done"] is False, live    # still running, one record
    steps = live[0][1]["steps"]
    assert [s["key"] for s in steps] == [k for k, _ in ANSWER], live
    assert [s["state"] for s in steps] == ["done", "running", "waiting", "waiting", "waiting", "waiting"], steps
    status, after = call("GET", f"/api/ask/progress?id={ID}&dataset={MFG}")
    assert status == 200 and after["done"] is True, after


def test_a_reply_to_the_loops_clarification_resumes_the_loop_and_a_click_that_fixes_a_definition_stays_with_the_older_path(
        served, engines):
    out = ask(served[0], conversation="c9", history=[{"text": "How many orders?", "status": "clarify", "said": "Which?"}])
    assert who(engines) == ["loop"] and engines.calls[0][2] == "c9" and out["conclusion"] == 7, out
    assert engines.limits == [{"plan": False}], engines.limits        # resumed: the whole time, no plan step
    engines.calls, engines.older = [], CLARIFY
    out = ask(served[0], hint=True, definition="metric/orders")
    assert who(engines) == ["older"] and out["status"] == "clarify", out       # never handed to the loop
    assert engines.calls[0][2] == "metric/orders"


def test_a_click_on_the_loops_own_hint_resumes_the_loop(served, engines):
    out = ask(served[0], hint=True, definition="metric/orders", conversation="c9")
    assert who(engines) == ["loop"] and engines.calls[0][2] == "c9" and out["conclusion"] == 7, out


def test_a_hint_click_that_fixes_no_definition_follows_the_normal_route(served, engines):
    """I-1: an older hint with no definition, or a router-level clarification's hint, is a standalone question: older
    path first, then the loop."""
    engines.older = CLARIFY
    out = ask(served[0], hint=True)
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7, out
    assert out["agent"]["usage"]["fallback"] == "clarify", out


def test_an_internal_error_of_the_older_path_runs_the_loop_and_a_second_failure_is_the_500(served, engines, monkeypatch):
    """I-2: `_answer` turns OSError, ValueError and KeyError into a 500; the loop then answers. If the loop raises too,
    the original 500 is returned."""
    def broken(text, workspace, principal, **k):
        from semantic_pipeline_v2 import ask_trace
        engines.calls.append(("older", text, None))
        ask_trace.count("modelCalls")                              # one call made before it broke: still counted
        raise KeyError("measure")
    monkeypatch.setattr(answer_path, "answer", broken)
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7 and out["agent"]["usage"]["fallback"] == "error", out
    assert {k: out["agent"]["usage"][k] for k in ("modelCalls", "plannerCalls", "loopCalls")} == \
        {"modelCalls": 5, "plannerCalls": 1, "loopCalls": 4}, out
    engines.calls, engines.loop = [], RuntimeError("the loop broke")
    status, out = served[0]("POST", "/api/ask", {"dataset": MFG, "text": Q, "context": {}})
    assert status == 500 and who(engines) == ["older", "loop"], out


def test_a_loop_exception_after_a_refusal_returns_the_older_refusal(served, engines):
    engines.older, engines.loop = NOT_STATED, RuntimeError("the loop broke")
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["reason"] == NOT_STATED["reason"], out
    assert out["agent"]["usage"] == {"first": "planner", "fallback": "refused", "returned": "planner", "plannerCalls": 2,
                                     "modelCalls": 2}, out      # the loop raised: its calls are unknown, never guessed


def test_no_configured_model_is_final_and_never_runs_the_loop(served, engines):
    """M-4: "No model is configured" is no failed call: the loop would have no usable model either."""
    engines.older = {**NO_MODEL, "reason": answer_path.NO_MODEL}
    out = ask(served[0])
    assert who(engines) == ["older"] and out["reason"] == answer_path.NO_MODEL, out


def test_a_kept_older_clarification_is_masked_like_any_reply(served, engines, monkeypatch):
    def masked(self, value):
        return json.loads(json.dumps(value).replace("CUST-0042", "[masked]"))
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "masked", masked)
    engines.older = {**CLARIFY, "hints": [{"label": "Orders placed", "text": "How many orders were placed in 2023?"},
                                          {"label": "CUST-0042", "text": "How many orders did CUST-0042 place?"}]}
    engines.loop = LOOP_REFUSAL
    status, out = served[0]("POST", "/api/ask", {"dataset": MFG, "text": Q, "context": {}})
    assert status == 200 and out["result"]["status"] == "clarify", out
    assert [h["label"] for h in out["result"]["hints"]] == ["Orders placed"] and "CUST-0042" not in json.dumps(out), out


def test_a_chinese_question_falls_back_with_its_language_and_shown_question(served, engines):
    from semantic_pipeline_v2 import ui_lang
    call, _, chat = served
    chat.rewrite = lambda system, user: {"english": Q, "standalone": Q}
    engines.older = CLARIFY
    seen = []
    engines.during = lambda: seen.append(ui_lang.current())
    status, out = call("POST", "/api/ask", {"dataset": MFG, "text": "2023年下了多少订单？", "context": {}},
                       headers={ui_lang.HEADER: ui_lang.ZH})
    assert status == 200 and who(engines) == ["older", "loop"], out
    assert engines.calls[0][1] == Q and engines.calls[1][1] == "2023年下了多少订单？", engines.calls   # as each engine read it
    assert seen == [ui_lang.ZH] and out["question"] == "2023年下了多少订单？" and out["questionEnglish"] == Q, out


def test_the_real_loop_refuses_a_restricted_account_after_an_older_refusal_without_a_withheld_value(
        answer_pg, tmp_path, monkeypatch):
    """The access pair end to end: a non-access refusal of the older path, then the real loop (fake model, real SQL and
    gates) on a value only the withheld workbook could hold. No withheld value or date reaches the reply."""
    from pydantic_ai.models.function import FunctionModel
    from test_ask_access import CUSTOMERS, PRIVAT, RESTRICTED, SEGMENT, shown
    from test_ask_agent_loop import Script, understood
    from test_ask_history import Chat
    from test_answer_plan import FIN
    import test_workspace
    from test_workspace import running_server
    prin = dict(RESTRICTED)
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: prin)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: prin)
    slow = test_workspace.HTTPConnection
    monkeypatch.setattr(test_workspace, "HTTPConnection", lambda host, port, timeout=5: slow(host, port, timeout=60))
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    for name in ("V2_ASK_FIRST", "V2_ASK_PLAN", "V2_ASK_VERIFY", "V2_ONTOLOGY", "V2_CONCEPT_SEARCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(answer_path, "answer", lambda *a, **k: dict(NOT_STATED))
    q = {"measure": CUSTOMERS, "time": "2026-11-06", "filters": [{"field": SEGMENT, "value": "Privat"}]}
    script = Script(understood(), ("tool", "query", {"plan": q}), ("refuse", {"reason": "The data for this is withheld."}))
    real = loop.run
    monkeypatch.setattr(loop, "run", lambda s, text, history, resume=None: real(s, text, history, model=FunctionModel(script),
                                                                                  resume=resume))
    with running_server(answer_pg, evidence_dir=tmp_path / "evidence", chunk_embedder=None, mapping_embedder=None,
                        interpreter=SimpleNamespace(chat=Chat(None)), catalog_chat=None, iceberg=None) as call:
        status, out = call("POST", "/api/ask", {"dataset": FIN, "text": PRIVAT, "context": {}})
    assert status == 200 and out["result"]["status"] == "refused" and out["result"]["refusalReason"] == "agent", out
    assert out["result"]["agent"]["usage"]["fallback"] == "refused" and script.requests >= 2, out
    assert not shown(out), shown(out)
    assert out["result"]["agent"]["refusal"] == "refused", out["result"]["agent"]      # the model's own conclusion


def test_every_refusal_reason_of_the_older_path_is_classified():
    """I-3: every refusalReason `answer_path` can return is either an access decision (ACCESS_REASONS: final, never
    retried) or listed here as no access decision. A new reason fails this test until it is classified."""
    import ast
    import inspect
    not_access = {"no supported answer", "model unavailable", "not planned", "not read", "not checked", "query failed",
                  "period outside the data", "unknown party", "units or periods disagree"}
    tree = ast.parse(inspect.getsource(answer_path))
    found = set()

    def value(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and isinstance(getattr(answer_path, node.id, None), str):
            return getattr(answer_path, node.id)
        raise AssertionError(f"a refusalReason that is no constant, line {node.lineno}: {ast.unparse(node)}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "refusalReason" and not (isinstance(kw.value, ast.Name) and kw.value.id == "why"):
                    found.add(value(kw.value))
            if isinstance(node.func, ast.Name) and node.func.id == "stop" and len(node.args) >= 2:
                found.add(value(node.args[1]))      # `_verified`'s stop(reason, why)
        if isinstance(node, ast.Dict):
            found |= {value(v) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "refusalReason"}
    assert answer_path.ACCESS_REASONS == {"source withheld"}, answer_path.ACCESS_REASONS
    assert found and not answer_path.ACCESS_REASONS & not_access, found
    assert found <= answer_path.ACCESS_REASONS | not_access, found - answer_path.ACCESS_REASONS - not_access
    assert "source withheld" in found
    assert answer_path.NO_MODEL in inspect.getsource(answer_path._answer)      # M-4 compares the reason with it


# ---------------------------------------------------------------- rule change after the live measurement (28 November)

FINDINGS = ("out_of_scope", "not_held", "evaluator_gap", "withheld", "refused")
NOT_FINISHED = ("not_checked", "budget", "limit", "timeout", "failed")


@pytest.mark.parametrize("code", FINDINGS)
def test_after_an_older_clarification_a_loop_refusal_with_a_finding_is_returned(served, engines, code):
    """The loop finished its work and found no supported answer (or an access decision): its refusal is the answer."""
    engines.older = CLARIFY
    engines.loop = {**LOOP_REFUSAL, "reason": "The data and documents do not hold it.",
                    "agent": {**LOOP_REFUSAL["agent"], "refusal": code}}
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["status"] == "refused", out
    assert out["reason"] == "The data and documents do not hold it." and out["conversation"] == "c2", out
    assert out["agent"]["usage"] == {"modelCalls": 7, "plannerCalls": 2, "loopCalls": 5, "toolCalls": 9, "first": "planner",
                                     "fallback": "clarify"}, out


@pytest.mark.parametrize("code", [*NOT_FINISHED, None])
def test_after_an_older_clarification_a_loop_that_did_not_finish_returns_the_clarification(served, engines, code):
    """Raised, timed out, out of budget, model unreachable, not checked, or no code at all: the older question stands."""
    engines.older = CLARIFY
    agent = {k: v for k, v in LOOP_REFUSAL["agent"].items() if k != "refusal"}
    engines.loop = {**LOOP_REFUSAL, "agent": {**agent, **({"refusal": code} if code else {})}}
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["status"] == "clarify" and out["reason"] == "Which order count?", out
    assert out["agent"]["usage"]["returned"] == "planner", out


def test_the_loop_reply_carries_its_refusal_code_and_every_loop_refusal_is_classified():
    """Every refusal `loop.py` builds names a machine code (never shown), and each code is either a finding or a run that
    did not finish (ask_agent.FINDINGS, ask_agent.NOT_FINISHED): a new refusal fails here until it is classified."""
    import ast
    import inspect
    assert set(ask_agent.FINDINGS) == set(FINDINGS) and set(ask_agent.NOT_FINISHED) == set(NOT_FINISHED)
    assert not set(ask_agent.FINDINGS) & set(ask_agent.NOT_FINISHED)
    codes, missing = set(), []
    for node in ast.walk(ast.parse(inspect.getsource(loop))):
        if isinstance(node, ast.Dict):
            items = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
            if isinstance(items.get("kind"), ast.Constant) and items["kind"].value == "refuse":
                code = items.get("code")
                if isinstance(code, ast.Constant):
                    codes.add(code.value)
                elif isinstance(code, ast.IfExp) and all(isinstance(b, ast.Constant) for b in (code.body, code.orelse)):
                    codes |= {code.body.value, code.orelse.value}
                else:
                    missing.append(node.lineno)
    assert not missing, f"refusals without a constant code at lines {missing}"
    assert codes == set(FINDINGS) | set(NOT_FINISHED), codes
    out = {"kind": "refuse", "reason": "x", "code": "refused", "usage": {}}
    assert "code" not in ask_agent._reply(out, "q", MFG) and "refusalCode" not in ask_agent._reply(out, "q", MFG)
