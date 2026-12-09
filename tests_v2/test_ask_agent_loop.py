"""Ask as an agent loop, stage 1 (docs/plans/2026-11-26-v2-ask-agent-loop.md, A1 to A4). Fake models, real SQL.
Each test states one guard of the loop; no exam question, file name or demo figure is a rule of the code."""
import json
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from semantic_pipeline_v2 import ask_agent, ui_lang, workspace_server
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import FIN, MFG, Index, plan

CUSTOMERS = "metric/customers_on_business_date"
SEGMENT = "field/Customers/CustomerSegment"
DOCS = {"open-memo": "Synthetic memo. The service level for the pilot is 48 hours for every request.",
        "closed-memo": "Synthetic memo. The service level for the pilot is 12 hours for every request."}


@pytest.fixture(autouse=True)
def _loop_only(monkeypatch):
    """The tests written before the plan step script the loop's turns: they run with the plan step off (V2_ASK_PLAN=0
    is today's behaviour). The plan step's tests switch it on."""
    monkeypatch.setenv("V2_ASK_PLAN", "0")


def session(pg, question, dataset=FIN, withheld=(), docs=DOCS, history=()):
    ws = load_workspace(dataset)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in docs)]}
    who = {"id": "p", "role": "admin", "datasets": [dataset], "withheld": list(withheld)}
    return Session(question, ws, who, database=pg, chunks=Index(docs), links=lambda: [], entity_keys=EntityKeys(ws), history=history)


class Script:
    """A fake model: each step is ("tool", name, args) or (output kind, args). Every request takes the next step."""

    def __init__(self, *steps):
        self.steps, self.requests, self.seen = list(steps), 0, []

    def __call__(self, messages, info):
        self.requests += 1
        self.seen.append(messages)
        step = self.steps.pop(0) if self.steps else self.steps_end(info)
        if step[0] == "tool":
            return ModelResponse(parts=[ToolCallPart(step[1], step[2])])
        if step[0] == "text":           # a reply that is no typed result
            return ModelResponse(parts=[TextPart(step[1])])
        tools = info.output_tools
        name = tools[0].name if len(tools) == 1 else next(t.name for t in tools if t.name.lower().endswith(step[0].lower()))
        return ModelResponse(parts=[ToolCallPart(name, step[1])])

    def steps_end(self, info):
        raise AssertionError("the script ran out of steps")


def verdict(gap="", chose=(), covered=True):
    """The evaluator's reply: every condition covered unless `covered` is False; `chose`: what the answer chose for the user."""
    return ("verdict", {"conditions": [{"condition": "segment Private", "covered": covered}], "answers_the_question": True,
                        "chose_for_user": list(chose), "gap": gap})


OK = verdict()


def understood(kind="data", concepts=("customers",), unclear=(), **kw):
    return ("understood", {"kind": kind, "concepts": list(concepts), "conditions": [], "limit": None, "order": None,
                           "language": "en", "unclear": list(unclear), "clarify_question": None, **kw})


# ---------------------------------------------------------------- tools: access, invented values, unknown definitions

def test_a_passage_search_never_returns_a_withheld_source(answer_pg):
    s = session(answer_pg, "What is the service level of the pilot?", withheld=["closed-memo"])
    found = s.search_passages("service level pilot")
    assert found["passages"] and {p["source"] for p in found["passages"]} == {"open-memo"}, found
    assert "12 hours" not in json.dumps(found) and "closed-memo" not in json.dumps(s.trace)
    assert "error" in s.read_passage("P9")      # an id no search returned reads nothing


def test_a_filter_value_from_nowhere_is_rejected_and_one_values_of_returned_is_accepted(answer_pg):
    s = session(answer_pg, "How many customers are in the segment I care about?")
    bad = s.query({"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}]})
    assert "error" in bad and "values_of" in bad["error"], bad
    values = s.values_of(SEGMENT)
    assert "Private" in values["values"], values
    good = s.query({"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}]})
    assert "error" not in good, good


def test_a_plan_naming_an_unknown_definition_is_rejected(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    out = s.query({"measure": "metric/customers_everywhere"})
    assert "error" in out and "customers_everywhere" in out["error"], out


def test_a_missing_business_date_is_asked_with_the_latest_date_never_assumed(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    out = s.query({"measure": CUSTOMERS})
    assert out.get("needs") == "business date" and out["latest"], out
    assert "value" not in out and not s.facts            # nothing is answered on a date the user did not pick
    dated = s.query({"measure": CUSTOMERS, "time": out["latest"]})
    assert "error" in dated                               # the latest date was offered, not stated: the user picks it
    s.heard.append(out["latest"])                         # the user's reply to the clarification
    dated = s.query({"measure": CUSTOMERS, "time": out["latest"]})
    assert dated.get("value") is not None and dated["id"] == "F1", dated


def test_find_concepts_names_the_definitions_a_word_matches(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    found = s.find_concepts("customers")
    assert CUSTOMERS in [c["id"] for c in found["concepts"]], found
    assert s.find_concepts("zzqx")["concepts"] == []


# ---------------------------------------------------------------- the gate, the budget, the number check

def test_a_vague_question_ends_in_a_clarification_with_choices_and_runs_no_query(answer_pg):
    s = session(answer_pg, "How are things going?")
    model = FunctionModel(Script(understood(kind="unclear", concepts=(), unclear=["what to measure"])))
    out = loop.run(s, "How are things going?", [], model=model)
    assert out["kind"] == "clarify" and out["choices"], out
    assert not [t for t in s.trace if t["tool"] == "query"]


def test_nothing_matched_in_the_semantic_layer_ends_in_a_clarification(answer_pg):
    s = session(answer_pg, "How many zzqx are there?")
    model = FunctionModel(Script(understood(concepts=["zzqx"])))
    out = loop.run(s, "How many zzqx are there?", [], model=model)
    assert out["kind"] == "clarify" and out["choices"], out
    assert not [t for t in s.trace if t["tool"] == "query"]


def test_a_spent_budget_ends_in_a_refusal_with_the_reason_never_a_guess(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "3")
    s = session(answer_pg, "How many customers are there?")
    model = FunctionModel(Script(understood(), *[("tool", "find_concepts", {"words": "customers"})] * 10))
    out = loop.run(s, "How many customers are there?", [], model=model)
    assert out["kind"] in ("refuse", "clarify") and "3" in out["reason"], out
    assert "search and query calls" in out["reason"], out       # the budget was spent: the message names it


def test_the_budget_counts_only_search_and_query_calls_that_ran(answer_pg):
    s = session(answer_pg, "How many customers in segment Private?")
    s.max_calls = 3
    p = s.call("search_passages", words="service level pilot")["passages"][0]["id"]      # counted: 1
    for _ in range(5):                                                                    # rereads are free
        assert "error" not in s.call("read_passage", passage_id=p), s.trace[-1]
    assert "error" in s.call("values_of", field="field/Nowhere/Nothing")                 # an error is not counted
    assert s.call("find_concepts", words="customers").get("concepts"), s.trace[-1]       # counted: 2
    assert s.call("values_of", field=SEGMENT).get("values"), s.trace[-1]                 # counted: 3
    spent = s.call("query", plan={"measure": CUSTOMERS})
    assert "spent" in spent.get("error", ""), spent                                       # the budget is used up
    again = s.call("read_passage", passage_id=p)
    assert "error" not in again and " hours" in json.dumps(again), again                 # reading still works
    assert s.call("compare", a="48 hours", b="12 hours", op="difference").get("value") == 36, s.trace[-1]


def test_reads_do_not_use_up_the_budget_of_a_loop_that_then_answers(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "3")
    other, plan_, _ = _dated(answer_pg, lambda d: [])
    value = other.query(plan_)["value"]          # read once in another session, to script the model's sentence
    s, plan_, _ = _dated(answer_pg, lambda d: [])
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(), ("tool", "search_passages", {"words": "service level pilot"}),
                    *[("tool", "read_passage", {"passage_id": "P1"})] * 5, ("tool", "query", {"plan": plan_}), answer, OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value, out


def test_a_loop_of_free_calls_still_stops_at_the_backstop(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "3")
    s = session(answer_pg, "How many customers are there?")
    s.call("search_passages", words="service level pilot")
    before = len(s.trace)
    model = FunctionModel(Script(understood(), *[("tool", "read_passage", {"passage_id": "P1"})] * 40))
    out = loop.run(s, "How many customers are there?", [], model=model)
    assert out["kind"] == "refuse" and "search and query" not in out["reason"], out    # no budget was spent
    assert "tool calls and model turns" in out["reason"], out
    reads = [t for t in s.trace[before:] if t["tool"] == "read_passage"]
    assert len(reads) == 2 * 3 + loop.GRACE, len(reads)


def test_a_number_no_tool_returned_never_reaches_an_answer(answer_pg):
    s = session(answer_pg, "How many customers in segment Private on the latest date?")
    s.heard.append("Private")
    latest = s.query({"measure": CUSTOMERS})["latest"]
    s.heard.append(latest)
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    invented = ("answer", {"value_from": "F1", "sentence": "There are 4711 private customers.", "facts": ["F1"],
                           "citations": [], "assumed": []})
    model = FunctionModel(Script(understood(), ("tool", "query", {"plan": plan_}), invented, invented, invented))
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=model)
    assert out["kind"] != "answer" and "4711" not in json.dumps(out), out


def test_an_answer_takes_its_value_from_the_fact_the_tool_returned(answer_pg):
    s = session(answer_pg, "How many customers in segment Private on the latest date?")
    s.heard.append("Private")
    latest = s.query({"measure": CUSTOMERS})["latest"]
    s.heard.append(latest)
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    value = s.query(plan_)["value"]          # F1, read once to script the model's sentence
    model = FunctionModel(Script(understood(), ("tool", "query", {"plan": plan_}),
                                 ("answer", {"value_from": "F2", "sentence": f"{value} customers.", "facts": ["F2"],
                                             "citations": [], "assumed": []}), OK))
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=model)
    assert out["kind"] == "answer" and out["conclusion"] == value and not isinstance(out["conclusion"], str), out
    assert out["facts"][0]["definition"].endswith(CUSTOMERS) and out["definitions"], out


# ---------------------------------------------------------------- stage 2, S1: no tool lets an exception escape

class Phrase(Index):
    """The text index of the live run: a query with a quoted phrase is rejected (no positions in the index)."""

    def search(self, datasets, query, vector, exclude_sources=(), limit=20):
        if '"' in query:
            raise ValueError("Invalid input, position is not found but required for phrase queries")
        return super().search(datasets, query, vector, exclude_sources, limit)


class Broken(Index):
    def search(self, *a, **k):
        raise RuntimeError("index unavailable")


def test_a_query_the_text_index_rejects_is_searched_again_without_its_phrase(answer_pg):
    s = session(answer_pg, "What is the service level of the pilot?")
    s.ctx.chunks = Phrase(DOCS)
    found = s.call("search_passages", words='"service level" pilot')
    assert found.get("passages"), found


def test_an_unexpected_tool_failure_is_a_tool_error_the_model_reads_and_is_in_the_trace(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    s.ctx.chunks = Broken(DOCS)
    model = FunctionModel(Script(understood(), ("tool", "search_passages", {"words": "customers"}),
                                 ("refuse", {"reason": "The search failed."})))
    out = loop.run(s, "How many customers are there?", [], model=model)
    assert out["kind"] == "refuse" and out["reason"] == "The search failed.", out
    failed = [t for t in s.trace if t["tool"] == "search_passages"]
    assert failed and "error" in failed[0]["result"], s.trace


# ---------------------------------------------------------------- S2: no budget spent on what is already known

def test_the_loop_starts_from_the_concepts_found_and_a_repeated_call_is_answered_from_the_cache(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    script = Script(understood(), ("tool", "find_concepts", {"words": "the Customers"}), ("refuse", {"reason": "stop"}))
    loop.run(s, "How many customers are there?", [], model=FunctionModel(script))
    first = json.dumps([str(m) for m in script.seen[1]])           # the loop's first request
    assert CUSTOMERS in first, first
    calls = [t for t in s.trace if t["tool"] == "find_concepts"]
    assert len(calls) == 2 and "already returned" in calls[1]["result"], calls


def test_a_withheld_source_that_matches_best_is_reported_once_without_its_content(answer_pg):
    docs = {"open-memo": "Synthetic memo. The service level for the pilot is 48 hours for every request.",
            "closed-memo": "Synthetic memo. The escalation desk answers every escalation within 12 hours."}
    s = session(answer_pg, "How fast does the escalation desk answer?", withheld=["closed-memo"], docs=docs)
    first = s.call("search_passages", words="escalation desk answers")
    again = s.call("search_passages", words="escalation desk answer time")
    assert "withheld" in first and "withheld" in again and first["withheld"] != again["withheld"], (first, again)
    shown = json.dumps([first, again, s.trace])
    assert "closed-memo" not in shown and "12 hours" not in shown, shown


def test_a_search_for_an_identifier_finds_the_passage_that_states_it(answer_pg):
    docs = {**DOCS, "ref-memo": "Synthetic memo.\nReference: REF-4417\nThe desk reviewed the case."}
    s = session(answer_pg, "What does REF-4417 say?", docs=docs)
    found = s.call("search_passages", words="REF-4417")
    assert [p["source"] for p in found["passages"]][:1] == ["ref-memo"], found
    assert any("REF-4417" in m for m in found["passages"][0]["matches"]), found


def test_a_document_named_by_the_source_id_a_search_returned_is_searched(answer_pg):
    s = session(answer_pg, "What is the service level of the pilot?")
    next(x for x in s.ws["sources"] if x["id"] == "open-memo")["title"] = "Pilot memo"     # a title unlike the id
    found = s.call("search_passages", words="service level", document="open-memo")
    assert {p["source"] for p in found.get("passages") or ()} == {"open-memo"}, found


def test_compare_takes_values_shown_in_a_search_result_and_reads_the_number_of_a_quantity(answer_pg):
    s = session(answer_pg, "By how much does the service level differ?")
    s.call("search_passages", words="service level pilot")
    out = s.call("compare", a="48 hours", b="12 hours", op="difference")
    assert out.get("value") == 36, out


def test_a_document_answer_after_a_withheld_source_matched_better_is_refused(answer_pg):
    docs = {"open-memo": "Synthetic memo. The escalation desk answers within 48 hours.",
            "closed-memo": "Synthetic memo. Amendment: the escalation desk answers every escalation within 12 hours."}
    s = session(answer_pg, "How fast does the escalation desk answer?", withheld=["closed-memo"], docs=docs)
    answer = ("answer", {"value_from": "P1", "value": "48 hours", "sentence": "Within 48 hours.", "facts": [],
                         "citations": [], "assumed": []})
    model = FunctionModel(Script(understood(kind="document", concepts=["escalation desk"]),
                                 ("tool", "search_passages", {"words": "escalation desk answers every escalation amendment"}),
                                 answer, OK))
    out = loop.run(s, "How fast does the escalation desk answer?", [], model=model)
    assert out["kind"] == "refuse" and "withheld" in out["reason"], out


# ---------------------------------------------------------------- S3: a document question is searched before asking

def test_an_unclear_document_question_with_one_candidate_document_goes_on_without_asking(answer_pg):
    docs = {"open-memo": DOCS["open-memo"], "other": "Synthetic memo. The canteen opens at noon."}
    s = session(answer_pg, "What is the service level of the pilot?", docs=docs)
    model = FunctionModel(Script(understood(kind="document", concepts=["service level"], unclear=["which document"]),
                                 ("refuse", {"reason": "loop ran"})))
    out = loop.run(s, "What is the service level of the pilot?", [], model=model)
    assert out["kind"] == "refuse" and out["reason"] == "loop ran", out
    assert [t for t in s.trace if t["tool"] == "search_passages"], s.trace


def test_an_unclear_document_question_found_in_several_documents_asks_which_one(answer_pg):
    s = session(answer_pg, "What is the service level of the pilot?")
    model = FunctionModel(Script(understood(kind="document", concepts=["service level"], unclear=["which document"])))
    out = loop.run(s, "What is the service level of the pilot?", [], model=model)
    assert out["kind"] == "clarify" and {c["value"] for c in out["choices"]} == {"open-memo", "closed-memo"}, out


# ---------------------------------------------------------------- S4: the evaluator

def _answered(pg):
    """A session where the customers in segment Private were counted for a date the person stated: (session, plan, value)."""
    s = session(pg, "How many customers in segment Private on the latest date?")
    s.heard.append("Private")
    latest = s.query({"measure": CUSTOMERS})["latest"]
    s.heard.append(latest)
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    value = s.query(plan_)["value"]
    return s, plan_, value


def test_a_gap_the_evaluator_names_goes_back_to_the_loop_and_the_fixed_answer_passes(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(), answer, verdict("the segment condition is not shown", covered=False), answer, OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value, out
    assert "the segment condition is not shown" in json.dumps([str(m) for m in script.seen[3]]), script.seen[3]
    assert len(s.checks) == 2 and not script.steps, s.checks


def test_a_gap_still_open_after_two_send_backs_ends_in_a_clarification_with_real_choices(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    vague = verdict("two measures match", chose=["which measure"])
    script = Script(understood(), answer, vague, answer, vague, answer, vague)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["choices"], out
    assert len(s.checks) == 3 and not script.steps


def test_a_definition_chosen_for_the_user_goes_back_and_the_loop_asks(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    ask = ("clarify", {"question": "Which segment?", "choices": [{"label": "Private", "value": "Private", "reply": "Private?"}]})
    script = Script(understood(), answer, verdict("the answer picked one of two matching measures", chose=["measure"]), ask)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["question"] == "Which segment?", out


def test_an_unreadable_evaluator_reply_never_passes_an_answer(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(), answer)
    judge = Script(("text", "looks fine to me"), ("text", "fine"), ("text", "fine"))
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script),
                   eval_model=FunctionModel(judge))
    assert out["kind"] == "refuse" and "not checked" in out["reason"], out


def test_a_failed_code_check_costs_no_evaluator_call(answer_pg):
    s, plan_, value = _answered(answer_pg)
    invented = ("answer", {"value_from": "F1", "sentence": "There are 4711 private customers.", "facts": ["F1"],
                           "citations": [], "assumed": []})
    judge = Script()
    out = loop.run(s, "How many customers in segment Private on the latest date?", [],
                   model=FunctionModel(Script(understood(), invented, invented, invented)), eval_model=FunctionModel(judge))
    assert out["kind"] == "refuse" and judge.requests == 0, out


# ---------------------------------------------------------------- S6: code-made texts follow the page language

def test_a_refusal_made_by_code_is_written_in_the_page_language(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "3")
    s = session(answer_pg, "How many customers are there?")
    model = FunctionModel(Script(understood(), *[("tool", "find_concepts", {"words": "customers"})] * 10))  # spends it
    token = ui_lang.use(ui_lang.ZH)
    try:
        out = loop.run(s, "How many customers are there?", [], model=model)
        vague = loop.run(session(answer_pg, "How are things?"), "How are things?", [],
                         model=FunctionModel(Script(understood(kind="unclear", concepts=(), unclear=["what"]))))
    finally:
        ui_lang.reset(token)
    assert "3" in out["reason"] and any("\u4e00" <= ch <= "\u9fff" for ch in out["reason"]), out
    assert any("\u4e00" <= ch <= "\u9fff" for ch in vague["question"]), vague


# ---------------------------------------------------------------- the switch

@pytest.fixture
def served(answer_pg, tmp_path, monkeypatch):
    from test_ask_history import Chat
    import test_workspace
    from test_workspace import running_server
    prin = {"id": "p", "role": "admin", "datasets": [MFG], "withheld": []}
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: prin)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: prin)
    slow = test_workspace.HTTPConnection
    monkeypatch.setattr(test_workspace, "HTTPConnection", lambda host, port, timeout=5: slow(host, port, timeout=120))
    chat = Chat(None)
    with running_server(answer_pg, evidence_dir=tmp_path / "evidence", chunk_embedder=None, mapping_embedder=None,
                        interpreter=SimpleNamespace(chat=chat), catalog_chat=None, iceberg=None) as call:
        yield call, chat


def test_with_the_switch_off_the_old_path_answers_and_the_loop_is_never_called(served, monkeypatch):
    call, chat = served
    monkeypatch.delenv("V2_ASK_AGENT", raising=False)
    monkeypatch.setattr(ask_agent, "answer", lambda *a, **k: pytest.fail("the loop ran with the switch off"))
    got, out = call("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    assert got == 200 and chat.calls, out          # the old planner was asked


def test_with_the_switch_on_the_answer_branch_goes_to_the_loop_with_the_typed_text_and_history(served, monkeypatch):
    call, chat = served
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    seen = {}

    def fake(req, principal, writer, dataset, text, history, conversation=None):
        seen.update(text=text, history=history)
        return {"status": "clarify", "reason": "Which one?", "summary": "Which one?", "conclusion": None, "facts": [],
                "citations": [], "definitions": [], "entities": [], "notes": [], "hints": [{"label": "A", "text": "A?"}],
                "hintKind": "choice"}
    monkeypatch.setattr(ask_agent, "answer", fake)
    turn = {"text": "How many orders?", "status": "clarify", "said": "Which year?"}
    got, out = call("POST", "/api/ask", {"dataset": MFG, "text": "2023", "context": {}, "history": [turn]})
    assert got == 200 and out["result"]["status"] == "clarify", out
    assert seen["text"] == "2023" and seen["history"][-1]["text"] == "How many orders?"


# ---------------------------------------------------------------- stage 3, T1: stop rules in code and tool feedback

def _dated(pg, conditions):
    """A session where the person stated segment Private and picked the latest date; the understand step read `conditions`."""
    s = session(pg, "How many customers in segment Private on the latest date?")
    s.heard.append("Private")
    latest = s.query({"measure": CUSTOMERS})["latest"]
    s.heard.append(latest)
    s.understood = {"conditions": [{"text": t, "english": t} for t in conditions(latest)]}
    return s, {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}, latest


def test_a_fact_whose_plan_covers_every_condition_says_answer_next_and_later_exploration_is_cut(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_AFTER_COVERED", "1")
    s, plan_, latest = _dated(answer_pg, lambda d: ["segment Private", d])
    out = s.call("query", plan=plan_)
    assert out["covers"] == ["segment Private", latest] and out["open_conditions"] == [], out
    assert "Answer" in out["next"] and "F1" in out["next"], out
    assert s.call("find_concepts", words="segment").get("concepts")          # one more exploration call is allowed
    cut = s.call("search_passages", words="segment")
    assert "passages" not in cut and "Answer" in cut["error"], cut
    assert s.call("read_passage", passage_id="P9").get("error") != cut["error"]   # reading what was found is never cut

    part, plan_, _ = _dated(answer_pg, lambda d: ["segment Private", "in the north branch"])
    out = part.call("query", plan=plan_)
    assert out["covers"] == ["segment Private"] and out["open_conditions"] == ["in the north branch"] and "next" not in out


def test_after_a_covering_fact_the_loop_answers_instead_of_spending_the_budget(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "3")
    monkeypatch.setenv("V2_ASK_AGENT_AFTER_COVERED", "1")
    other, plan_, _ = _dated(answer_pg, lambda d: [])
    value = other.query(plan_)["value"]          # read once in another session, to script the model's sentence
    s, plan_, latest = _dated(answer_pg, lambda d: ["segment Private", d])
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    conditions = [{"text": "segment Private", "english": "segment Private"}, {"text": latest, "english": latest}]
    script = Script(understood(conditions=conditions), ("tool", "query", {"plan": plan_}),
                    *[("tool", "find_concepts", {"words": w}) for w in ("segment", "private", "date")], answer, OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value, out


def test_a_search_tool_has_a_cap_per_question_and_says_how_many_calls_remain(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_CAPS", "find_concepts=2")
    s = session(answer_pg, "How many customers are there?")
    first, second = s.call("find_concepts", words="customers"), s.call("find_concepts", words="segment")
    assert first["calls_left"] == 1 and second["calls_left"] == 0, (first, second)
    third = s.call("find_concepts", words="accounts")
    assert "concepts" not in third and "2" in third["error"], third


def test_a_field_item_carries_the_meaning_the_semantic_model_holds(answer_pg):
    s = session(answer_pg, "What is the subtotal of the sales order?", dataset=MFG, docs={})
    fields = [c for c in s.find_concepts("sales order subtotal")["concepts"] if c["kind"] == "field"]
    sub = next(c for c in fields if c["id"].endswith("SalesOrderHeader/SubTotal"))
    assert "before tax and freight" in sub["meaning"], sub
    assert all(len(c.get("meaning", "")) <= 164 for c in fields), fields       # bounded: 160 characters and " ..."


def test_a_word_no_field_definition_or_synonym_holds_is_stated_as_a_fact(answer_pg):
    s = session(answer_pg, "What is the nickname of the customer?")
    out = s.call("find_concepts", words="customer nickname")
    assert out["not_held"]["words"] == ["nickname"] and "holds no" in out["not_held"]["fact"], out
    assert "not_held" not in s.call("find_concepts", words="customer segment")
    script = Script(understood(concepts=["customer nickname"]), ("refuse", {"reason": "no such field"}))
    loop.run(session(answer_pg, "What is the nickname of the customer?"), "What is the nickname of the customer?", [],
             model=FunctionModel(script))
    assert "nickname" in json.dumps([str(m) for m in script.seen[1]]) and "holds no" in str(script.seen[1]), script.seen[1]


def test_the_loop_and_the_evaluator_run_at_the_lowest_temperature_with_a_fixed_seed(answer_pg):
    s, plan_, value = _answered(answer_pg)
    settings = []

    def judge(messages, info):
        settings.append(info.model_settings)
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, OK[1])])
    script = Script(understood(), ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"],
                                              "citations": [], "assumed": []}))
    seen = []
    model = FunctionModel(lambda m, info: (seen.append(info.model_settings), script(m, info))[1])
    loop.run(s, "How many customers in segment Private on the latest date?", [], model=model, eval_model=FunctionModel(judge))
    assert seen and all(x and x.get("temperature") == 0 and isinstance(x.get("seed"), int) for x in seen + settings), (seen, settings)


# ---------------------------------------------------------------- T2: a source the question names is cited

def test_an_answer_cites_each_source_the_question_names_or_says_it_was_not_found(answer_pg):
    s, plan_, value = _answered(answer_pg)
    found = s.call("search_passages", words="service level pilot")
    pid = next(p["id"] for p in found["passages"] if p["source"] == "open-memo")
    bare = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    cited = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "assumed": [],
                        "citations": [{"passage_id": pid, "quote": "The service level for the pilot is 48 hours"}]})
    script = Script(understood(sources_named=["the open-memo"]), bare, cited, OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and [c["source"] for c in out["citations"]] == ["open-memo"], out
    assert "open-memo" in str(script.seen[2][-1]), script.seen[2][-1]       # the retry names the source

    s, plan_, value = _answered(answer_pg)
    missing = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [],
                          "assumed": [], "not_found": ["the open-memo"]})
    out = loop.run(s, "How many customers in segment Private on the latest date?", [],
                   model=FunctionModel(Script(understood(sources_named=["the open-memo"]), missing, OK)))
    assert out["kind"] == "answer" and out["not_found"] == ["the open-memo"], out


# ---------------------------------------------------------------- T3: a passage of an amended document is flagged

AMENDED = {"SVC-1001": "Synthetic service plan SVC-1001.\nThe service level is 48 hours for every request.",
           "SVC-1002": "Synthetic memo.\nThis amendment to SVC-1001 changes the service level from 48 hours to 24 hours."}


def test_a_passage_of_an_amended_document_names_the_amendment_and_an_answer_cites_both(answer_pg):
    s = session(answer_pg, "What is the service level in SVC-1001?", docs=AMENDED)
    next(x for x in s.ws["sources"] if x["id"] == "SVC-1002")["title"] = "Amendment to SVC-1001"    # its title names the original
    found = s.call("search_passages", words="service level", document="SVC-1001")
    p = found["passages"][0]
    assert p["source"] == "SVC-1001" and p["amended_by"] == [{"source": "SVC-1002", "title": "Amendment to SVC-1001"}], found
    assert "SVC-1002" in found["amended"], found
    amend = s.call("search_passages", words="service level", document="SVC-1002")["passages"][0]
    assert amend["amends"] == [{"source": "SVC-1001", "title": "SVC-1001"}] and "amended_by" not in amend, amend
    one = ("answer", {"value_from": p["id"], "value": "48 hours", "sentence": "48 hours.", "facts": [], "citations": [],
                      "assumed": []})
    both = ("answer", {"value_from": p["id"], "value": "48 hours", "sentence": "48 hours, amended to 24 hours.", "facts": [],
                       "assumed": [], "citations": [{"passage_id": amend["id"], "quote": "from 48 hours to 24 hours"}]})
    script = Script(understood(kind="document", concepts=["service level"]), one, both, OK)
    out = loop.run(s, "What is the service level in SVC-1001?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and {c["source"] for c in out["citations"]} == {"SVC-1001", "SVC-1002"}, out
    assert "SVC-1002" in str(script.seen[2][-1]), script.seen[2][-1]


# ---------------------------------------------------------------- T4: a clarification carries the definitions

def test_a_clarification_about_the_measure_offers_the_definitions_find_concepts_returned(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    ask = ("clarify", {"question": "Which measure?", "about": "measure",
                       "choices": [{"label": "one", "value": None, "reply": "one?"}]})
    out = loop.run(s, "How many customers are there?", [], model=FunctionModel(Script(understood(), ask)))
    reply = ask_agent._reply(out, "How many customers are there?", FIN)
    assert reply["status"] == "clarify" and any(h.get("definition", "").endswith(CUSTOMERS) for h in reply["hints"]), reply
    assert any(d.endswith(CUSTOMERS) for d in reply["definitions"]), reply


def test_a_clarification_about_a_date_names_the_measure_it_is_about(answer_pg):
    s = session(answer_pg, "How many customers are there?")
    latest = s.query({"measure": "metric/customers_on_business_date"})["latest"]
    s.trace.clear()
    ask = ("clarify", {"question": "Which date?", "choices": [{"label": latest, "value": latest, "reply": f"On {latest}?"}]})
    out = loop.run(s, "How many customers are there?", [], model=FunctionModel(Script(understood(), ask)))
    reply = ask_agent._reply(out, "How many customers are there?", FIN)
    assert [h["text"] for h in reply["hints"]] == [f"On {latest}?"] and any(d.endswith(CUSTOMERS) for d in reply["definitions"]), reply


# ---------------------------------------------------------------- T5 (plan A6): a paused run is stored on the server

def _restarted(pg):
    """A new database object over the same server: what a restarted process reads."""
    from semantic_pipeline_v2._pilot_postgres import PilotPostgres
    return PilotPostgres(pg._bin, pg._root)


def test_a_clarification_is_stored_and_its_reply_continues_the_run_after_a_restart(answer_pg):
    from semantic_pipeline_v2.ask_agent import runs
    question = "How many customers in segment Private?"
    s = session(answer_pg, question)
    script = Script(understood(), ("tool", "values_of", {"field": SEGMENT}),
                    ("tool", "query", {"plan": {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}]}}),
                    ("clarify", {"question": "Which date?", "choices": [{"label": "latest", "value": None, "reply": "latest"}]}))
    s.call("query", plan={"measure": CUSTOMERS})            # the latest date, so that a choice can be copied from it
    latest = json.loads(s.trace[-1]["result"])["latest"]
    script.steps[-1][1]["choices"][0]["value"] = latest
    first = loop.run(s, question, [], model=FunctionModel(script))
    assert first["kind"] == "clarify" and first["paused"]["messages"], first
    runs.save(answer_pg, "conv-1", "p", FIN, first["paused"])

    stored = runs.take(_restarted(answer_pg), "conv-1", "p", FIN)
    assert stored["turns"][-1]["text"] == question
    s2 = session(answer_pg, latest, history=stored["turns"])
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    other = session(answer_pg, question)
    other.heard += ["Private", latest]
    value = other.query(plan_)["value"]
    reply = Script(understood(kind="reply"), ("tool", "query", {"plan": plan_}),
                   ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [],
                               "assumed": []}), OK)
    out = loop.run(s2, latest, stored["turns"], model=FunctionModel(reply), resume=stored)
    assert out["kind"] == "answer" and out["conclusion"] == value, out
    assert "Which date?" in str(reply.seen[1]) and "values_of" in str(reply.seen[1]), reply.seen[1]   # the stored run went on
    assert runs.take(answer_pg, "conv-1", "p", FIN) is None          # a stored run is continued once


def test_a_stored_run_is_never_read_by_another_principal_and_expires(answer_pg):
    from semantic_pipeline_v2.ask_agent import runs
    runs.save(answer_pg, "conv-2", "p", FIN, {"turns": [{"text": "secret question"}], "messages": None})
    assert runs.take(answer_pg, "conv-2", "someone-else", FIN) is None
    assert runs.take(answer_pg, "conv-2", "p", FIN)["turns"][0]["text"] == "secret question"
    runs.save(answer_pg, "conv-3", "p", FIN, {"turns": [], "messages": None}, ttl=0)
    assert runs.take(answer_pg, "conv-3", "p", FIN) is None


def test_the_reply_names_a_conversation_and_a_reply_with_it_continues_without_browser_history(answer_pg, monkeypatch):
    from semantic_pipeline_v2.ask_agent import runs
    calls = []

    def fake_run(s, text, history, resume=None):
        calls.append((text, history, resume))
        if resume is None:
            return {"kind": "clarify", "question": "Which date?", "choices": [], "usage": {},
                    "paused": {"turns": [{"text": text, "status": "clarify", "said": "Which date?"}], "messages": "[]"}}
        return {"kind": "refuse", "reason": "done", "usage": {}}
    monkeypatch.setattr(loop, "run", fake_run)
    ws = load_workspace(FIN)
    server = SimpleNamespace(review_store=answer_pg, chunk_index=Index({}), evidence_links=None, chunk_embedder=None,
                             releases=None, answer_details=SimpleNamespace(register=lambda r, d, p: r))
    req = SimpleNamespace(server=server, workspace_payload=lambda *a, **k: {"datasets": [ws]}, masked=lambda v: v)
    who = {"id": "p", "role": "admin", "datasets": [FIN], "withheld": []}
    monkeypatch.setattr(workspace_server, "entity_keys_of", lambda *_: EntityKeys(ws))
    first = ask_agent.answer(req, who, None, FIN, "How many customers?", [])
    assert first["status"] == "clarify" and first["conversation"], first
    ask_agent.answer(req, who, None, FIN, "the latest", [{"text": "edited in the browser"}], first["conversation"])
    assert calls[1][1] == [{"text": "How many customers?", "status": "clarify", "said": "Which date?"}], calls[1]
    assert calls[1][2] is not None


def test_a_yes_or_no_question_answers_with_the_comparison_not_one_of_its_operands(answer_pg):
    s, plan_, value = _answered(answer_pg)
    s.call("compare", a="F1", b="F1", op="==")
    operand = ("answer", {"value_from": "F1", "sentence": f"Yes, {value} both.", "facts": ["F1"], "citations": [], "assumed": []})
    compared = ("answer", {"value_from": "K1", "sentence": f"Yes, {value} both.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(asks_whether=True), operand, compared, OK)
    out = loop.run(s, "Is the count the same in both?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] is True, out
    assert "K1" in str(script.seen[2][-1]), script.seen[2][-1]


def test_a_comparison_id_listed_among_the_facts_is_no_reason_to_send_the_answer_back(answer_pg):
    s, plan_, value = _answered(answer_pg)
    s.call("compare", a="F1", b="F1", op="difference")
    answer = ("answer", {"value_from": "K1", "sentence": "No difference.", "facts": ["F1", "K1"], "citations": [], "assumed": []})
    out = loop.run(s, "By how much do the counts differ?", [], model=FunctionModel(Script(understood(), answer, OK)))
    assert out["kind"] == "answer" and [f["definition"] for f in out["facts"]] == [out["facts"][0]["definition"]], out


def test_a_gap_the_evaluator_names_reopens_exploration_after_a_covering_fact(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_AFTER_COVERED", "0")
    other, plan_, _ = _dated(answer_pg, lambda d: [])
    value = other.query(plan_)["value"]
    s, plan_, latest = _dated(answer_pg, lambda d: ["segment Private", d])
    conditions = [{"text": "segment Private", "english": "segment Private"}, {"text": latest, "english": latest}]
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(conditions=conditions), ("tool", "query", {"plan": plan_}), answer,
                    verdict("the segment is not shown", covered=False), ("tool", "values_of", {"field": SEGMENT}), answer, OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "answer", out
    assert "values" in s.trace[-1]["result"], s.trace[-1]          # the call after the send-back ran


def test_a_continued_run_keeps_the_values_values_of_returned(answer_pg):
    s = session(answer_pg, "How many customers in the private segment?")
    script = Script(understood(), ("tool", "values_of", {"field": SEGMENT}),
                    ("clarify", {"question": "Which date?", "choices": [{"label": "Private", "value": "Private", "reply": "x"}]}))
    first = loop.run(s, "How many customers in the private segment?", [], model=FunctionModel(script))
    assert "Private" in first["paused"]["offered"], first["paused"]


# ---------------------------------------------------------------- stage 4, T1: find_concepts on the descriptor search

WORKBOOK = "financial-services:source:workbook"


def _concept(cid, label, source):
    return {"id": cid, "label": label, "synonyms": [], "definition": f"Synthetic concept about the {label}.",
            "status": "corrected", "links": [], "evidence": {"refs": [{"sourceId": source, "chunkId": f"c-{source}"}],
                                                             "chunks": [f"c-{source}"]}}


CATALOG = {"release": None, "concepts": [_concept("pilot_service_level", "pilot service level", "open-memo"),
                                         _concept("escalation_promise", "escalation promise", "closed-memo")]}


class Hashed:
    """A mechanical 1024-dimensional test embedder: each word sets one axis. Texts with no word in common are orthogonal."""

    def embed(self, texts):
        import zlib
        out = []
        for text in texts:
            v = [0.0] * 1024
            for w in str(text).lower().split():
                v[zlib.crc32(w.encode()) % 1024] += 1.0
            out.append(v)
        return out


def searched(pg, root, withheld=(), live=None):
    """A session whose find_concepts searches the descriptor table built at `root` (keyword leg only: no embedder). The
    session holds the whole catalog, so only the descriptor search keeps a withheld concept out."""
    from copy import deepcopy
    from semantic_pipeline_v2.ask_agent import descriptors
    from semantic_pipeline_v2.core import EmbeddingSpace
    ws = deepcopy(load_workspace(FIN))
    ws["sources"] += [{"id": s, "title": s, "kind": "synthetic-document"} for s in DOCS]
    for src in ws["sources"]:
        if src["id"] in withheld:
            src["access"] = "withheld"          # as access.project_workspace marks it
    who = {"id": "p", "role": "admin", "datasets": [FIN], "withheld": list(withheld)}
    found = descriptors.load(root, load_workspace(FIN), CATALOG["concepts"], EntityKeys(ws),
                             space=EmbeddingSpace("mistral-embed", "provider-alias", 1024, "chunk-retrieval"), live=live)
    return Session("q", ws, who, database=pg, chunks=Index(DOCS), links=lambda: [], entity_keys=EntityKeys(ws),
                   catalog=CATALOG, descriptors=found)


def test_with_concept_search_a_listed_value_finds_its_field_and_a_metric_brings_its_declared_date_field(answer_pg, tmp_path):
    s = searched(answer_pg, tmp_path / "descriptors")
    seg = [c for c in s.find_concepts("Private")["concepts"] if c["id"] == SEGMENT]
    assert seg and seg[0]["kind"] == "field" and seg[0]["table"] == "Customers" and seg[0].get("value") == "Private", seg
    casa = s.find_concepts("CASA transaction value")["concepts"]
    assert casa[0]["id"] == "metric/casa_transaction_value", casa
    assert {"label", "meaning", "table", "dated_by", "needs", "can_filter_by", "unit", "synonyms"} <= set(casa[0]), casa[0]
    assert any(c["id"] == "field/CASA_Txn/BusinessDate" and c.get("needed_for") == "metric/casa_transaction_value"
               for c in casa), casa
    assert s.find_concepts("pilot service level")["concepts"][0]["id"] == "pilot_service_level"


def test_with_concept_search_a_restricted_account_gets_no_descriptor_or_value_of_a_withheld_source(answer_pg, tmp_path):
    root = tmp_path / "descriptors"
    full = searched(answer_pg, root)
    assert any(c["id"] == "escalation_promise" for c in full.find_concepts("escalation promise")["concepts"])
    assert any(c["id"] == SEGMENT for c in full.find_concepts("Private")["concepts"])
    s = searched(answer_pg, root, withheld=["closed-memo", WORKBOOK])
    found = [c for w in ("escalation promise", "Private", "customer segment", "CASA transaction value")
             for c in s.find_concepts(w)["concepts"]]
    assert not [c for c in found if c["id"] == "escalation_promise" or c["kind"] in ("metric", "field")], found
    assert any(c["id"] == "pilot_service_level" for c in s.find_concepts("pilot service level")["concepts"])


def test_the_switch_gives_the_loop_a_descriptor_table_beside_the_chunk_index_and_off_it_gives_none(served, monkeypatch):
    call, _ = served
    seen = []

    def fake(s, text, history, resume=None):
        seen.append(s.descriptors)
        return {"kind": "refuse", "reason": "stop", "usage": {}}
    monkeypatch.setattr(loop, "run", fake)
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    monkeypatch.delenv("V2_CONCEPT_SEARCH", raising=False)
    call("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    monkeypatch.setenv("V2_CONCEPT_SEARCH", "1")
    call("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    assert len(seen) == 2 and seen[0] is None and seen[1] is not None, seen
    folder = seen[1]["index"].root
    assert folder.parent.name == "descriptor-index" and (folder.parent.parent / "chunk-index").is_dir(), folder


# ---------------------------------------------------------------- stage 4, T2a: a clarification offers real choices

def test_a_gap_still_open_with_fewer_than_two_real_choices_ends_in_a_refusal_that_names_it(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    open_ = verdict("the answer picked a currency", chose=["the currency"])
    script = Script(understood(kind="reply", concepts=()), answer, open_, answer, open_, answer, open_)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and "the currency" in out["reason"], out


def test_a_clarification_after_the_send_backs_names_what_is_open(answer_pg):
    s, plan_, value = _answered(answer_pg)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    vague = verdict("two measures match", chose=["which measure"])
    script = Script(understood(), answer, vague, answer, vague, answer, vague)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and len(out["choices"]) >= 2 and "which measure" in out["question"], out


# ---------------------------------------------------------------- stage 4, T2b: the fewest filters

def test_a_filter_on_a_declared_key_that_identifies_the_record_is_the_only_filter(answer_pg):
    s = session(answer_pg, "What was the amount of loan posting X of customer Y?")
    row = s.ctx.rows("Loan_Txn")[0]
    s.heard += [row["TransactionID"], row["CustomerID"], row["BusinessDate"]]
    out = s.query({"measure": "field/Loan_Txn/Amount", "aggregate": "value", "time": row["BusinessDate"],
                   "time_field": "field/Loan_Txn/BusinessDate", "filters": [
                       {"field": "field/Loan_Txn/TransactionID", "value": row["TransactionID"]},
                       {"field": "field/Loan_Txn/CustomerID", "value": row["CustomerID"]}]})
    assert "error" not in out, out
    assert "TransactionID" in json.dumps(out["filters"]) and "CustomerID" not in json.dumps(out["filters"]), out
    assert any("CustomerID" in n for n in out["notes"]), out


def test_a_filter_that_restates_what_the_measure_already_restricts_is_not_added(answer_pg):
    s = session(answer_pg, "What was the CASA transaction value in SGD?")
    currency = {"field": "field/CASA_Txn/Currency", "value": "SGD"}
    latest = max(s.ctx.ek.values("CASA_Txn", "BusinessDate"))
    s.heard += [latest]
    s.understood = {"conditions": [{"text": "CASA", "english": "CASA"}, {"text": "SGD", "english": "SGD"}]}
    out = s.query({"measure": "metric/casa_transaction_value", "time": latest,
                   "filters": [currency, {"field": "field/Accounts/ProductType", "value": "CASA"}]})
    assert "error" not in out, out
    assert "Currency" in json.dumps(out["filters"]) and "ProductType" not in json.dumps(out["filters"]), out
    assert out["open_conditions"] == [], out


# ---------------------------------------------------------------- stage 4, T2c: a provider error on the first call

def test_a_provider_error_on_the_first_model_call_is_tried_once_more_before_refusing(answer_pg):
    from pydantic_ai.exceptions import ModelHTTPError

    def flaky(fails):
        script = Script(understood(), ("refuse", {"reason": "stop"}))

        def call(messages, info):
            if fails:
                fails.pop()
                raise ModelHTTPError(503, "mistral-large-latest")
            return script(messages, info)
        return FunctionModel(call)
    once = loop.run(session(answer_pg, "How many customers?"), "How many customers?", [], model=flaky([1]))
    assert once["kind"] == "refuse" and once["reason"] == "stop", once
    twice = loop.run(session(answer_pg, "How many customers?"), "How many customers?", [], model=flaky([1, 1]))
    assert twice["kind"] == "refuse" and twice.get("error"), twice


def test_a_filter_on_another_column_of_the_same_key_is_kept(answer_pg):
    s = session(answer_pg, "What was the amount of loan posting X on day D?")
    row = s.ctx.rows("Loan_Txn")[0]
    s.heard += [row["TransactionID"], row["BusinessDate"]]
    out = s.query({"measure": "field/Loan_Txn/Amount", "aggregate": "value", "filters": [
        {"field": "field/Loan_Txn/TransactionID", "value": row["TransactionID"]},
        {"field": "field/Loan_Txn/BusinessDate", "value": row["BusinessDate"]}]})
    # never left out by the key rule: the plan as written goes on (here plan validation sends the date filter back)
    assert "left out" not in json.dumps(out) and "BusinessDate" in json.dumps(out.get("filters") or out.get("error")) or \
        "date condition" in out.get("error", ""), out


def test_with_concept_search_a_word_nothing_means_finds_nothing_and_the_gate_asks(answer_pg, tmp_path):
    s = searched(answer_pg, tmp_path / "descriptors", live=Hashed())
    assert s.find_concepts("zzqx")["concepts"] == [], s.trace[-1]          # the meaning leg's nearest rows are not hits
    assert s.find_concepts("CASA transaction value")["concepts"][0]["id"] == "metric/casa_transaction_value"
    out = loop.run(s, "How many zzqx are there?", [], model=FunctionModel(Script(understood(concepts=["zzqx"]))))
    assert out["kind"] == "clarify" and out["choices"], out


# ---------------------------------------------------------------- stage 5 (plan section 13)

def test_calls_that_bring_nothing_new_stop_the_search_after_a_fixed_number(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_STALL", "2")
    s = session(answer_pg, "What is the service level of the pilot?")
    assert s.call("find_concepts", words="customers")["concepts"]           # new candidates: the count starts at zero
    assert s.call("find_concepts", words="customers").get("note")            # a repeat brings nothing new (1)
    # A11 (2 December 2026): a call its checks refuse ran nothing and no longer counts (was: "an error brings nothing new")
    assert s.call("values_of", field="field/Customers/Nickname").get("error") and s._stale == 1
    assert s.call("find_concepts", words="customer").get("note")             # another repeat brings nothing new (2)
    cut = s.call("search_passages", words="service level pilot")
    assert "passages" not in cut and "nothing new" in cut["error"] and "Refuse" in cut["error"], cut
    assert "nothing new" not in json.dumps(s.call("read_passage", passage_id="P1"))   # reading is never cut
    fresh = session(answer_pg, "What is the service level of the pilot?")
    fresh.call("find_concepts", words="customers")
    fresh.call("find_concepts", words="customers")
    assert fresh.call("search_passages", words="service level pilot")["passages"]   # a new passage: the count starts again
    fresh.call("find_concepts", words="customers")
    assert "error" not in fresh.call("values_of", field=SEGMENT)


class Chunked:
    """A chunk index with several chunks per document. A search returns the chunks that share a word with the query;
    a search kept to one document also returns its other chunks (as the meaning leg retrieves a clause in another
    language)."""

    def __init__(self, chunks):
        self.rows = [{"chunk_id": c, "source_id": s, "text": t, "content_hash": "h"} for s, c, t in chunks]

    def search(self, datasets, query, vector, exclude_sources=(), limit=20):
        rows = [r for r in self.rows if r["source_id"] not in exclude_sources]
        words = set(query.lower().replace(",", " ").split())
        hit = [r for r in rows if words & set(r["text"].lower().replace(",", " ").split())]
        if len({r["source_id"] for r in rows}) == 1:
            hit += [r for r in rows if r not in hit]
        return {"rows": hit[:limit], "mode": "hybrid"}

    def read(self, dataset, source_id):
        return [r for r in self.rows if r["source_id"] == source_id]


def test_a_document_that_states_the_record_the_question_names_is_searched_for_the_other_words(answer_pg):
    chunks = [("deal-7", "d7-items", "Item 1: Gadget-77 Green, 12 | GG-77-12"),
              ("deal-7", "d7-terms", "质量保证期为18个月。"),
              ("other-9", "o9-items", "Item 1: Gadget-55 Red, 10. The warranty of this item is 6 months.")]
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in ("deal-7", "other-9"))]}
    who = {"id": "p", "role": "admin", "datasets": [MFG], "withheld": []}
    q = "What is the warranty period of the Gadget-77 Green, 12?"
    s = Session(q, ws, who, database=answer_pg, chunks=Chunked(chunks), links=lambda: [], entity_keys=EntityKeys(ws))
    s.understood = {"conditions": [{"text": "Gadget-77 Green, 12", "english": "Gadget-77 Green, 12"}]}
    found = s.call("search_passages", words="warranty period Gadget-77 Green, 12")
    texts = [p["text"] for p in found["passages"]]
    assert any("18个月" in t for t in texts), found
    assert next(p for p in found["passages"] if "18个月" in p["text"])["source"] == "deal-7"
    s.understood = {"conditions": []}           # no record named: the search stays as it was
    plain = Session(q, ws, who, database=answer_pg, chunks=Chunked(chunks), links=lambda: [], entity_keys=EntityKeys(ws))
    plain.understood = {"conditions": []}
    assert not any("18个月" in p["text"] for p in plain.call("search_passages", words="warranty period Gadget-77 Green, 12")["passages"])


def _private_banking(pg):
    s = session(pg, "How many private banking customers?")
    latest = s.query({"measure": CUSTOMERS})["latest"]
    return s, latest


def test_a_value_the_person_typed_or_code_matched_to_their_condition_is_no_choice_made_for_them(answer_pg):
    s, latest = _private_banking(answer_pg)
    q = f"How many private banking customers on {latest}?"
    s.heard[0] = q
    s.values_of(SEGMENT)
    conditions = [{"text": "private banking", "english": "private banking"}, {"text": latest, "english": latest}]
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    other = session(answer_pg, q)
    other.heard.append("Private")
    value = other.query(plan_)["value"]
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    picked = verdict("", chose=[f"the business date {latest} was chosen", "segment Private for private banking"])
    script = Script(understood(conditions=conditions), ("tool", "query", {"plan": plan_}), answer, picked, answer, OK)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value, out
    assert len(s.checks) == 1, s.checks          # nothing went back: both items name what the person or code fixed
    open_ = Script(understood(conditions=conditions), ("tool", "query", {"plan": plan_}), answer,
                   verdict("", chose=["the currency"]), answer, OK)
    s2, _ = _private_banking(answer_pg)
    s2.heard[0] = q
    s2.values_of(SEGMENT)
    assert loop.run(s2, q, [], model=FunctionModel(open_))["kind"] == "answer" and len(s2.checks) == 2   # a real choice goes back


def test_a_value_fixed_in_an_earlier_turn_is_carried_by_the_stored_run_and_is_not_asked_again(answer_pg):
    s, latest = _private_banking(answer_pg)
    q = "How many private banking customers?"
    conditions = [{"text": "private banking", "english": "private banking"}]
    first = Script(understood(conditions=conditions), ("tool", "values_of", {"field": SEGMENT}),
                   ("tool", "query", {"plan": {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}]}}),
                   ("clarify", {"question": "Which date?", "choices": [{"label": latest, "value": latest, "reply": latest}]}))
    paused = loop.run(s, q, [], model=FunctionModel(first))["paused"]
    assert "Private" in paused["fixed"], paused
    s2 = session(answer_pg, latest, history=paused["turns"])
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    other = session(answer_pg, q)
    other.heard += ["Private", latest]
    value = other.query(plan_)["value"]
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    reply = Script(understood(kind="reply", conditions=[{"text": latest, "english": latest}]), ("tool", "query", {"plan": plan_}),
                   answer, verdict("", chose=["segment Private"]), answer, OK)
    out = loop.run(s2, latest, paused["turns"], model=FunctionModel(reply), resume=paused)
    assert out["kind"] == "answer" and len(s2.checks) == 1, (out, s2.checks)


def test_an_answer_whose_cited_passage_changes_the_value_states_the_earlier_and_the_value_in_force(answer_pg):
    s = session(answer_pg, "What is the service level in SVC-1001?", docs=AMENDED)
    next(x for x in s.ws["sources"] if x["id"] == "SVC-1002")["title"] = "Amendment to SVC-1001"
    p = s.call("search_passages", words="service level", document="SVC-1001")["passages"][0]
    amend = s.call("search_passages", words="service level", document="SVC-1002")["passages"][0]
    both = ("answer", {"value_from": amend["id"], "value": "24 hours", "sentence": "24 hours, amended from 48 hours.",
                       "facts": [], "assumed": [], "citations": [{"passage_id": p["id"], "quote": "48 hours"}]})
    out = loop.run(s, "What is the service level in SVC-1001?", [],
                   model=FunctionModel(Script(understood(kind="document", concepts=["service level"]), both, OK)))
    assert out["kind"] == "answer" and out["amendment"]["earlier"] == "48" and out["amendment"]["in_force"] == "24", out
    reply = ask_agent._reply(out, "What is the service level in SVC-1001?", FIN)
    assert any("24" in c and "48" in c and "in force" in c for c in reply["caveats"]), reply


def test_an_earlier_link_role_on_a_cited_passage_states_the_earlier_and_the_value_in_force(answer_pg):
    docs = {"memo-a": "Synthetic memo. The fee is now 30 units for every request."}
    s = session(answer_pg, "What is the fee?", docs=docs)
    roles = [{"source_id": "memo-a", "chunk_id": "c-memo-a", "definition_id": "d1", "stated_value": "20", "record_role": "earlier"},
             {"source_id": "memo-a", "chunk_id": "c-memo-a", "definition_id": "d1", "stated_value": "30", "record_role": "subject"}]
    s.ctx.links = lambda: roles
    pid = s.call("search_passages", words="fee request")["passages"][0]["id"]
    ans = ("answer", {"value_from": pid, "value": "30 units", "sentence": "30 units.", "facts": [], "assumed": [], "citations": []})
    out = loop.run(s, "What is the fee?", [], model=FunctionModel(Script(understood(kind="document", concepts=["fee for every request"]), ans, OK)))
    assert out["kind"] == "answer" and out["amendment"]["earlier"] == "20" and out["amendment"]["in_force"] == "30", out


def test_a_change_of_another_value_in_a_cited_passage_is_not_stated(answer_pg):
    s = session(answer_pg, "What is the service level in SVC-1001?", docs=AMENDED)
    p = s.call("search_passages", words="service level", document="SVC-1001")["passages"][0]
    s.call("search_passages", words="service level", document="SVC-1002")
    plain = ("answer", {"value_from": p["id"], "value": "every request", "sentence": "For every request.", "facts": [],
                        "assumed": [], "citations": [{"passage_id": "P2", "quote": "from 48 hours to 24 hours"}]})
    out = loop.run(s, "Which requests does SVC-1001 cover?", [],
                   model=FunctionModel(Script(understood(kind="document", concepts=["service level requests"]), plain, OK)))
    assert out["kind"] == "answer" and not out.get("amendment"), out


def test_a_word_nothing_holds_is_named_by_the_gate_never_a_generic_question(answer_pg):
    s = session(answer_pg, "How many zzqx are there?")
    out = loop.run(s, "How many zzqx are there?", [], model=FunctionModel(Script(understood(concepts=["zzqx"]))))
    assert "zzqx" in (out.get("question") or out.get("reason") or ""), out
    assert out["kind"] == "refuse" or len(out["choices"]) >= 2, out
    assert not [t for t in s.trace if t["tool"] == "query"]


def test_an_unclear_question_only_document_concepts_ground_is_searched_before_it_is_asked(answer_pg):
    ws = load_workspace(FIN)
    ws = {**ws, "sources": [*ws["sources"], *({"id": x, "title": x, "kind": "synthetic-document"} for x in DOCS)]}
    who = {"id": "p", "role": "admin", "datasets": [FIN], "withheld": []}
    q = "How long is the pilot service?"
    s = Session(q, ws, who, database=answer_pg, chunks=Index(DOCS), links=lambda: [], entity_keys=EntityKeys(ws),
                catalog={"release": None, "concepts": [_concept("pilot_service", "pilot service", "open-memo")]})
    out = loop.run(s, q, [], model=FunctionModel(Script(understood(concepts=["pilot service"], unclear=["which memo"]))))
    assert out["kind"] == "clarify" and {c["label"] for c in out["choices"]} == set(DOCS), out
    assert [t["tool"] for t in s.trace] == ["find_concepts", "search_passages"], s.trace


def test_a_yes_or_no_answer_resting_on_two_values_without_a_comparison_is_sent_back_to_compare(answer_pg):
    s, plan_, value = _answered(answer_pg)
    pid = next(p["id"] for p in s.call("search_passages", words="service level pilot")["passages"] if p["source"] == "closed-memo")
    operand = ("answer", {"value_from": "F1", "sentence": f"Yes, {value}.", "facts": ["F1"], "assumed": [],
                          "citations": [{"passage_id": pid, "quote": "12 hours"}]})
    compared = ("answer", {"value_from": "K1", "sentence": f"Yes, {value}.", "facts": ["F1"], "assumed": [],
                           "citations": [{"passage_id": pid, "quote": "12 hours"}]})
    script = Script(understood(asks_whether=True), operand, ("tool", "compare", {"a": "F1", "b": "12 hours", "op": "=="}),
                    compared, OK)
    out = loop.run(s, "Does the record show the same number as the memo?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["comparison"] is not None, out
    assert "compare" in str(script.seen[2][-1]), script.seen[2][-1]


def test_a_filter_whose_value_names_exactly_one_row_identifies_the_record(answer_pg):
    s = session(answer_pg, "How many days does it take to build product P?", dataset=MFG)
    rows = s.ctx.rows("Production_Product")
    names = {}
    for r in rows:
        names[r["Name"]] = names.get(r["Name"], 0) + 1
    row = next(r for r in rows if names[r["Name"]] == 1 and r.get("Color") and r.get("Size"))
    s.heard += [row["Name"], row["Color"], row["Size"]]
    out = s.query({"measure": "field/Production_Product/DaysToManufacture", "aggregate": "value", "filters": [
        {"field": "field/Production_Product/Name", "value": row["Name"]},
        {"field": "field/Production_Product/Color", "value": row["Color"]},
        {"field": "field/Production_Product/Size", "value": row["Size"]}]})
    assert "error" not in out and "Color" not in json.dumps(out["filters"]) and "Size" not in json.dumps(out["filters"]), out
    assert any("Color" in n for n in out["notes"]), out


# ---------------------------------------------------------------- stage 5, S5-7: the ontology released with the catalog

ONTOLOGY = {"ontology": {"version": "0.2.0.dev0", "name": "first", "ai_context": {"concept_synonyms": {"Agreement": ["contract"]}},
                         "ontology": [{"concept": "Agreement", "type": "EntityType", "description": "A signed sales agreement.",
                                       "identify_by": ["number"], "relationships": [
                                           {"name": "warranty_period", "description": "How long the goods are guaranteed."}]}]},
            "model_mapping": {"concept_mappings": []},
            "evidence_mapping": {"evidence_mappings": [{"relationship": "Agreement.warranty_period", "concept": "doc:w",
                                                        "stated": "12 months"}], "not_modelled": []}}


def test_find_concepts_reads_the_ontology_the_session_was_given_and_none_without_it(answer_pg):
    s = session(answer_pg, "How long is the warranty of the contract?")
    assert "ontology" not in s.find_concepts("contract warranty")
    s.ontology = {**ONTOLOGY, "release": 3}
    found = s.find_concepts("contract warranty")["ontology"]
    assert found[0]["concept"] == "Agreement" and found[0]["release"] == 3, found
    assert found[0]["relationships"][0]["name"] == "warranty_period" and found[0]["evidence"][0]["stated"] == "12 months", found
    assert "ontology" not in s.find_concepts("customer segment")


def _release(database, dataset, name):
    from semantic_pipeline_v2.publish import Releases, build_release
    from pathlib import Path
    base = (Path(__file__).resolve().parents[1] / "demo_data/finance/finance.ossie.yaml").read_text()
    onto = json.loads(json.dumps(ONTOLOGY))
    onto["ontology"]["name"] = name
    release = build_release(dataset, base, f"cat-{name}", [], {}, {name: {
        "sourceId": "s", "observationId": "o", "action": "remove", "actor": "x", "correctionRevision": 1}}, ontology=onto)
    return Releases(database).add(dataset, release, "p")[0]


def test_ask_reads_the_ontology_of_the_release_it_answers_from_and_an_earlier_release_its_own(tmp_path, monkeypatch):
    from semantic_pipeline_v2.publish import Releases
    from semantic_pipeline_v2.workspace import review_database
    from test_catalog_graph import pg_bin
    with review_database(tmp_path / "state", pg_bin()) as database:
        assert (_release(database, FIN, "first"), _release(database, FIN, "second")) == (1, 2)
        releases = Releases(database)
        assert ask_agent.ontology_of(releases, FIN, 1)["ontology"]["name"] == "first"
        assert ask_agent.ontology_of(releases, FIN, 2)["ontology"]["name"] == "second"
        seen = []
        monkeypatch.setattr(loop, "run", lambda s, text, history, resume=None: seen.append(s.ontology) or
                            {"kind": "refuse", "reason": "stop", "usage": {}})
        ws = load_workspace(FIN)
        server = SimpleNamespace(review_store=None, chunk_index=Index({}), evidence_links=None, chunk_embedder=None,
                                 releases=releases, answer_details=SimpleNamespace(register=lambda r, d, p: r))
        req = SimpleNamespace(server=server, workspace_payload=lambda *a, **k: {"datasets": [ws]}, masked=lambda v: v)
        who = {"id": "p", "role": "admin", "datasets": [FIN], "withheld": []}
        monkeypatch.setattr(workspace_server, "entity_keys_of", lambda *_: EntityKeys(ws))
        monkeypatch.delenv("V2_ONTOLOGY", raising=False)
        off = ask_agent.answer(req, who, None, FIN, "How many customers?", [])
        monkeypatch.setenv("V2_ONTOLOGY", "1")
        monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")     # 28 Nov 2026: Ask reads a released ontology only with its own switch too
        on = ask_agent.answer(req, who, None, FIN, "How many customers?", [])
        assert seen[0] is None and "ontology" not in off["agent"], off["agent"]
        assert seen[1]["ontology"]["name"] == "second" and seen[1]["release"] == 2, seen[1]
        assert on["agent"]["ontology"]["release"] == 2 and len(on["agent"]["ontology"]["sha256"]) == 64, on["agent"]


def test_a_clarification_between_an_earlier_value_and_the_value_in_force_is_sent_back_to_answer(answer_pg):
    s = session(answer_pg, "What is the service level in SVC-1001?", docs=AMENDED)
    p = s.call("search_passages", words="service level", document="SVC-1001")["passages"][0]
    amend = s.call("search_passages", words="service level", document="SVC-1002")["passages"][0]
    ask = ("clarify", {"question": "Which one?", "choices": [{"label": "48 hours", "value": "48 hours", "reply": "the original"},
                                                            {"label": "24 hours", "value": "24 hours", "reply": "the amended"}]})
    both = ("answer", {"value_from": amend["id"], "value": "24 hours", "sentence": "24 hours, amended from 48 hours.",
                       "facts": [], "assumed": [], "citations": [{"passage_id": p["id"], "quote": "48 hours"}]})
    script = Script(understood(kind="document", concepts=["service level"]), ask, both, OK)
    out = loop.run(s, "What is the service level in SVC-1001?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["amendment"]["in_force"] == "24", out
    assert "in force" in str(script.seen[2][-1]), script.seen[2][-1]


def test_an_amending_document_the_answer_uses_for_the_value_in_force_is_no_choice_made_for_the_person(answer_pg):
    s = session(answer_pg, "What is the service level in SVC-1001?", docs=AMENDED)
    p = s.call("search_passages", words="service level", document="SVC-1001")["passages"][0]
    amend = s.call("search_passages", words="service level", document="SVC-1002")["passages"][0]
    both = ("answer", {"value_from": amend["id"], "value": "24 hours", "sentence": "24 hours, amended from 48 hours.",
                       "facts": [], "assumed": [], "citations": [{"passage_id": p["id"], "quote": "48 hours"}]})
    picked = verdict("", chose=["SVC-1002 (the amendment of SVC-1001)", "SVC-1002.pdf"])
    script = Script(understood(kind="document", concepts=["service level"]), both, picked, both, OK)
    out = loop.run(s, "What is the service level in SVC-1001?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and len(s.checks) == 1, (out, s.checks)


# ---------------------------------------------------------------- T1 (AR-A7, AR-A9): repeated headers, registered sources

def _paged(pg, chunks, registered):
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in registered)]}
    who = {"id": "p", "role": "admin", "datasets": [MFG], "withheld": []}
    return Session("q", ws, who, database=pg, chunks=Chunked(chunks), links=lambda: [], entity_keys=EntityKeys(ws))


BODIES = ["Observation 1 finding: the cleaning log of line 4 was not signed.", "Observation 2 finding: the batch record omits a weight check.",
          "The firm's quality unit reviewed the deviation in March.", "Training files for two operators were incomplete.",
          "Observation 3 finding: the stability study skipped a time point.", "The water system alarm was disabled for a week.",
          "Complaint files were closed without an investigation.", "The firm committed to respond within 15 business days."]


def test_a_page_header_repeated_on_every_chunk_counts_once_and_content_passages_fill_the_slots(answer_pg):
    chunks = [("fda-483", f"p{n}", f"FORM FDA-483 FEI-3004567890 PAGE {n} OF 8\n{body}") for n, body in enumerate(BODIES, 1)]
    s = _paged(answer_pg, chunks, ["fda-483"])
    found = s.search_passages("FEI-3004567890 observation finding")["passages"]
    header_only = [p for p in found if all("finding" not in m for m in p["matches"])]
    assert len(header_only) <= 1, found
    bodies = {p["text"].splitlines()[1] for p in found}
    assert {BODIES[0], BODIES[1], BODIES[4]} <= bodies, found


def test_two_records_that_share_a_header_but_differ_in_content_are_both_returned(answer_pg):
    chunks = [("fda-483", f"p{n}", f"FORM FDA-483 FEI-3004567890 PAGE {n} OF 8\n{body}") for n, body in enumerate(BODIES, 1)]
    s = _paged(answer_pg, chunks, ["fda-483"])
    found = s.search_passages("FEI-3004567890 Observation 1 Observation 2")["passages"]
    bodies = {p["text"].splitlines()[1] for p in found}
    assert {BODIES[0], BODIES[1]} <= bodies, found


def test_a_source_that_repeats_no_line_is_searched_as_before(answer_pg):
    chunks = [("memo-9", f"m{n}", f"Memo MEMO-90210 part {n}. {body}") for n, body in enumerate(BODIES[:4], 1)]
    s = _paged(answer_pg, chunks, ["memo-9"])
    found = s.search_passages("MEMO-90210")["passages"]
    assert len(found) == 4, found


def test_a_chunk_of_a_source_not_registered_in_the_workspace_is_never_searched_or_read(answer_pg):
    chunks = [("known", "k1", "Synthetic memo REF-77123. The service level is 48 hours."),
              ("orphan", "o1", "Synthetic memo REF-77123. The service level is 12 hours.")]
    s = _paged(answer_pg, chunks, ["known"])
    found = s.search_passages("REF-77123 service level")
    assert {p["source"] for p in found["passages"]} == {"known"}, found
    assert "12 hours" not in json.dumps(found)
    s.passages["P9"] = ("orphan", "o1")         # even an id handed out reads nothing of an unregistered source
    assert "error" in s.read_passage("P9") and s.passage_text("P9") is None


@pytest.mark.parametrize("admin_first", [True, False])
def test_entity_keys_shared_by_dataset_show_a_restricted_account_no_value_of_a_withheld_table(answer_pg, admin_first):
    """Decision 7: one EntityKeys per dataset, built from whichever view asked first."""
    from copy import deepcopy
    server = SimpleNamespace(entity_keys={})
    whole = load_workspace(FIN)
    view = deepcopy(whole)
    for src in view["sources"]:
        if src["id"] == WORKBOOK:
            src.clear()
            src.update(id=WORKBOOK, title="workbook", kind="workbook", access="withheld")   # as access.project_workspace does
    admin = {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}
    restricted = {"id": "r", "role": "viewer", "datasets": [FIN], "withheld": [WORKBOOK]}

    def ask(ws, who):
        s = Session("How many customers on 6 November 2026?", ws, who, database=answer_pg, chunks=Index(DOCS),
                    links=lambda: [], entity_keys=workspace_server.entity_keys_of(server, ws))
        return s, [s.find_concepts(w) for w in ("Private", "customer segment")] + [s.values_of(SEGMENT)]
    order = [(whole, admin), (view, restricted)] if admin_first else [(view, restricted), (whole, admin)]
    got = {who["id"]: ask(ws, who) for ws, who in order}
    assert len(server.entity_keys) == 1
    s, shown = got["r"]
    assert "Private" not in json.dumps(shown), shown
    out = s.query({"measure": CUSTOMERS, "time": "2026-11-06"})
    assert "error" in out and "withheld" in out["error"], out
    assert "Private" in json.dumps(got["a"][1])     # the admin still sees it


# ---------------------------------------------------------------- AR2 T2 (AR-A2, AR-A3, AR-A9): the plan step before the loop

def _latest(pg):
    return session(pg, "How many customers?").query({"measure": CUSTOMERS})["latest"]


def _value(pg, plan_, *said):
    """The value of a plan, read once in another session to script the expected result."""
    other = session(pg, "q")
    other.heard += list(said)
    return other.query(plan_)["value"]


def cond(text, english=None):
    return {"text": text, "english": english or text}


def _planning(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "1")


def test_plan_a_governed_metric_with_a_condition_and_a_period_is_answered_from_one_checked_plan_without_the_loop(answer_pg, monkeypatch):
    from semantic_pipeline_v2 import ask_trace
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers in segment Private on {latest}?"
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    value = _value(answer_pg, plan_, "Private", latest)
    s = session(answer_pg, q)
    script = Script(understood(conditions=[cond("segment Private"), cond(latest)]), ("plan", {"plan": plan_}), OK)
    trace = ask_trace.Trace(ask_trace.ANSWER)
    with ask_trace.active(trace):
        out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value and str(value) in out["sentence"], out
    assert out["usage"]["modelCalls"] == 3 and out["usage"]["path"] == "plan" and out["usage"]["planCalls"] == 1, out["usage"]
    assert "handover" not in out["usage"], out["usage"]
    assert not script.steps                                   # understand, plan, evaluator: no loop turn
    assert [t["tool"] for t in s.trace] == ["find_concepts", "find_concepts", "query"], s.trace
    assert out["facts"][0]["definition"].endswith(CUSTOMERS), out
    states = {x["key"]: x["state"] for x in trace.view()}
    assert states["plan"] == states["query"] == states["decide"] == "done", states   # the run is not shown under understand


def test_plan_naming_a_definition_the_model_does_not_hold_is_repaired_once_then_the_loop_runs(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers on {latest}?"
    bad = {"measure": "metric/deposit_balance", "time": latest}
    script = Script(understood(conditions=[cond(latest)]), ("plan", {"plan": bad}), ("plan", {"plan": bad}),
                    ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and out["reason"] == "loop ran", out
    assert out["usage"]["modelCalls"] == 4 and out["usage"]["planCalls"] == 2 and out["usage"]["path"] == "loop", out["usage"]
    assert not [t for t in s.trace if t["tool"] == "query"], s.trace          # no invented id reached SQL
    assert out["usage"]["handover"] == "invalid_plan", out["usage"]
    assert "deposit_balance" in str(script.seen[3][-1]), script.seen[3]      # the loop starts from the failed plan

    good = {"measure": CUSTOMERS, "time": latest}
    value = _value(answer_pg, good, latest)
    repaired = Script(understood(conditions=[cond(latest)]), ("plan", {"plan": bad}), ("plan", {"plan": good}), OK)
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(repaired))
    assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["modelCalls"] == 4, out
    assert "deposit_balance" in str(repaired.seen[2]), repaired.seen[2]       # the repair names what failed


def test_plan_filter_value_nobody_stated_never_reaches_sql(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers in the segment I care about on {latest}?"
    invented = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    script = Script(understood(conditions=[cond("the segment I care about"), cond(latest)]),
                    ("plan", {"plan": invented}), ("plan", {"plan": invented}), ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and out["usage"]["planCalls"] == 2, out
    assert not [t for t in s.trace if t["tool"] == "query"], s.trace
    assert "was not stated" in str(script.seen[2]), script.seen[2]


def test_plan_that_drops_a_stated_condition_is_not_run_and_the_loop_gets_the_open_condition(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers in segment Private on {latest}?"
    dropped = {"measure": CUSTOMERS, "time": latest}
    script = Script(understood(conditions=[cond("segment Private"), cond(latest)]), ("plan", {"plan": dropped}),
                    ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and out["usage"]["modelCalls"] == 3, out
    assert not [t for t in s.trace if t["tool"] == "query"], s.trace          # the plan was never run
    assert out["usage"]["handover"] == "open_condition", out["usage"]
    first = str(script.seen[2][-1])
    assert "open_conditions" in first and "segment Private" in first, first


def test_plan_a_document_yes_or_no_named_source_or_resumed_question_makes_no_plan_call(answer_pg, monkeypatch):
    _planning(monkeypatch)
    for u, resume, rule in [(understood(kind="document", concepts=["service level"]), None, "kind"),
                            (understood(asks_whether=True), None, "asks_whether"),
                            (understood(sources_named=["the open-memo"]), None, "sources_named"),
                            (understood(kind="reply"), {"messages": None}, "resume")]:
        s = session(answer_pg, "What is the service level of the pilot?")
        script = Script(u, ("refuse", {"reason": "loop ran"}))
        out = loop.run(s, "What is the service level of the pilot?", [], model=FunctionModel(script), resume=resume)
        assert out["reason"] == "loop ran" and out["usage"]["modelCalls"] == 2, (u, out)
        assert out["usage"]["planCalls"] == 0 and out["usage"]["path"] == "loop", out["usage"]
        assert out["usage"]["handover"] == "not_eligible" and out["usage"]["rule"] == rule, (rule, out["usage"])


def test_plan_for_a_measure_that_needs_a_business_date_the_question_does_not_give_goes_to_the_loop(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = "How many customers in segment Private?"
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}]}
    ask = ("clarify", {"question": "Which date?", "choices": [{"label": latest, "value": latest, "reply": f"On {latest}?"}]})
    script = Script(understood(conditions=[cond("segment Private")]), ("plan", {"plan": plan_}), ask)
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["usage"]["path"] == "loop" and out["usage"]["modelCalls"] == 3, out
    assert "business date" in str(script.seen[2][-1]) and latest in str(script.seen[2][-1]), script.seen[2]
    assert out["usage"]["handover"] == "business_date", out["usage"]


def test_plan_answer_the_evaluator_sends_back_starts_the_loop_with_the_plan_steps_fact(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers in segment Private on {latest}?"
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    value = _value(answer_pg, plan_, "Private", latest)
    answer = ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"], "citations": [], "assumed": []})
    script = Script(understood(conditions=[cond("segment Private"), cond(latest)]), ("plan", {"plan": plan_}),
                    verdict("a count of accounts is asked, not of customers", covered=False), answer, OK)
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["path"] == "loop", out
    first = str(script.seen[3][-1])
    assert "a count of accounts is asked" in first and "F1" in first, first
    assert len(s.checks) == 2 and out["usage"]["modelCalls"] == 5 and not script.steps, s.checks
    assert out["usage"]["handover"] == "evaluator_gap", out["usage"]


def test_plan_for_a_restricted_account_refuses_a_withheld_measure_and_its_prompt_holds_no_withheld_value(answer_pg, monkeypatch):
    from copy import deepcopy
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    server = SimpleNamespace(entity_keys={})
    whole = load_workspace(FIN)
    workspace_server.entity_keys_of(server, whole)          # an admin asked first: the shared keys hold every value
    view = deepcopy(whole)
    for src in view["sources"]:
        if src["id"] == WORKBOOK:
            src.clear()
            src.update(id=WORKBOOK, title="workbook", kind="workbook", access="withheld")
    who = {"id": "r", "role": "viewer", "datasets": [FIN], "withheld": [WORKBOOK]}
    q = f"How many customers on {latest}?"
    plan_ = {"measure": CUSTOMERS, "time": latest}
    u = understood(concepts=("customers", "customer segment"), conditions=[cond(latest)])
    admin = Script(u, ("plan", {"plan": plan_}), OK)
    loop.run(session(answer_pg, q), q, [], model=FunctionModel(admin))
    assert "Private" in admin.seen[1][-1].parts[-1].content          # the admin's candidates list the segment values
    s = Session(q, view, who, database=answer_pg, chunks=Index(DOCS), links=lambda: [],
                entity_keys=workspace_server.entity_keys_of(server, view))
    script = Script(u, ("plan", {"plan": plan_}))
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and "withheld" in out["reason"] and out["usage"]["modelCalls"] == 2, out
    assert not script.steps                                   # no loop request
    shown = json.loads(script.seen[1][-1].parts[-1].content)          # the plan prompt: the account's view only
    assert shown["candidates"] and not [c for c in shown["candidates"] if c.get("values") or c.get("value_meanings")], shown
    assert "Private" not in json.dumps(shown), shown                   # a value of the withheld table


def test_plan_call_runs_at_the_lowest_temperature_with_a_fixed_seed(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers on {latest}?"
    script = Script(understood(conditions=[cond(latest)]), ("plan", {"plan": {"measure": CUSTOMERS, "time": latest}}), OK)
    seen = []
    model = FunctionModel(lambda m, info: (seen.append(info.model_settings), script(m, info))[1])
    out = loop.run(session(answer_pg, q), q, [], model=model)
    assert out["kind"] == "answer" and len(seen) == 3, out
    assert all(x and x.get("temperature") == 0 and isinstance(x.get("seed"), int) for x in seen), seen


def test_plan_switch_off_runs_the_loop_as_before(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    latest = _latest(answer_pg)
    q = f"How many customers in segment Private on {latest}?"
    script = Script(understood(conditions=[cond("segment Private"), cond(latest)]), ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and out["usage"]["modelCalls"] == 2, out
    assert "path" not in out["usage"] and "planCalls" not in out["usage"], out["usage"]
    assert [t["tool"] for t in s.trace] == ["find_concepts"], s.trace


def test_plan_a_chinese_condition_whose_english_states_the_listed_value_is_planned(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"{latest} 私人客户有多少？"
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    value = _value(answer_pg, plan_, "Private", latest)
    script = Script(understood(language="zh-CN", conditions=[cond("私人", "Private"), cond(latest)]), ("plan", {"plan": plan_}), OK)
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["modelCalls"] == 3, out


# ---------------------------------------------------------------- T2 review fixes (C1, I1, I2, M1, M2, M4, M7)

def test_plan_a_period_only_the_models_english_states_is_rejected_and_the_loop_asks(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = "How many customers in segment Private as of the latest date?"
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    script = Script(understood(conditions=[cond("segment Private"), cond("as of the latest date", latest)]),
                    ("plan", {"plan": plan_}), ("plan", {"plan": plan_}), ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and out["usage"]["path"] == "loop", out
    assert not [t for t in s.trace if t["tool"] == "query"] and "was not stated" in str(script.seen[2]), s.trace


def test_plan_a_value_only_the_models_english_states_is_rejected_and_the_loop_validates_as_before(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    for text, english, value in [("my usual segment", "segment Corporate", "Corporate"),     # not a translation
                                 ("金卡", "Gold", "Gold")]:                                   # not a listed value
        q = f"How many customers in {text} on {latest}?"
        plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": value}], "time": latest}
        script = Script(understood(conditions=[cond(text, english), cond(latest)]),
                        ("plan", {"plan": plan_}), ("plan", {"plan": plan_}), ("tool", "query", {"plan": plan_}),
                        ("refuse", {"reason": "loop ran"}))
        s = session(answer_pg, q)
        out = loop.run(s, q, [], model=FunctionModel(script))
        assert out["reason"] == "loop ran" and s.said == [], (text, out)
        queries = [t for t in s.trace if t["tool"] == "query"]
        assert len(queries) == 1 and "was not stated" in queries[0]["result"], queries   # the loop's query: as before T2


def test_plan_for_a_ranking_question_without_order_or_limit_is_not_answered_at_once(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"Which 5 segments have the most customers on {latest}?"
    script = Script(understood(conditions=[cond(latest)], limit=5, order="highest"),
                    ("plan", {"plan": {"measure": CUSTOMERS, "time": latest}}), ("refuse", {"reason": "loop ran"}))
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and not [t for t in s.trace if t["tool"] == "query"], s.trace
    assert out["usage"]["handover"] == "ranking", out["usage"]


def test_plan_condition_covered_only_through_a_values_declared_meaning_hands_over_without_fixing_the_value(answer_pg, monkeypatch):
    from copy import deepcopy
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers in segment Private with a relationship banker on {latest}?"
    s = session(answer_pg, q)
    d = s.ctx.by_short[SEGMENT] = deepcopy(s.ctx.by_short[SEGMENT])
    ext = next(e for e in d["source_metadata"]["custom_extensions"] if e.get("vendor_name") == "HELIOS")
    data = json.loads(ext["data"]) if isinstance(ext["data"], str) else dict(ext["data"])
    ext["data"] = {**data, "values": {"Private": "Customers served by a dedicated relationship banker."}}
    plan_ = {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}
    script = Script(understood(conditions=[cond("with a relationship banker"), cond(latest)]),
                    ("plan", {"plan": plan_}), ("refuse", {"reason": "loop ran"}))
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and not [t for t in s.trace if t["tool"] == "query"], s.trace
    assert "with a relationship banker" in str(script.seen[2][-1]), script.seen[2]
    assert s.fixed == set(), s.fixed            # a plan that never ran fixes no value for the loop (M1)
    assert out["usage"]["handover"] == "meaning_only", out["usage"]


def test_plan_step_failure_of_any_kind_hands_over_and_never_raises(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers on {latest}?"
    monkeypatch.setattr(loop, "_planned", lambda *a, **k: (_ for _ in ()).throw(TypeError("boom")))
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(Script(understood(conditions=[cond(latest)]),
                                                                            ("refuse", {"reason": "loop ran"}))))
    assert out["reason"] == "loop ran" and out["usage"]["handover"] == "exception", out


def test_plan_validator_failure_that_is_no_retry_hands_over(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers on {latest}?"
    s = session(answer_pg, q)
    real = Session.checked
    monkeypatch.setattr(Session, "checked", lambda self, plan: (_ for _ in ()).throw(TypeError("boom")))
    script = Script(understood(conditions=[cond(latest)]), ("plan", {"plan": {"measure": CUSTOMERS, "time": latest}}),
                    ("refuse", {"reason": "loop ran"}))
    out = loop.run(s, q, [], model=FunctionModel(script))
    monkeypatch.setattr(Session, "checked", real)
    assert out["reason"] == "loop ran" and out["usage"]["planCalls"] == 1 and out["usage"]["handover"] == "exception", out


def test_plan_call_that_hangs_hands_over_with_time_left_for_the_loop(answer_pg, monkeypatch):
    import time as clock
    _planning(monkeypatch)
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "12")         # the plan step's bound: a quarter, 3 seconds
    latest = _latest(answer_pg)
    q = f"How many customers on {latest}?"
    loop_turn = Script(("refuse", {"reason": "loop ran"}))
    first = Script(understood(conditions=[cond(latest)]))
    n = []

    def model(messages, info):
        n.append(1)
        if len(n) == 1:
            return first(messages, info)
        if len(n) == 2:              # the plan call never answers within its bound
            clock.sleep(5)
            return ModelResponse(parts=[TextPart("late")])
        return loop_turn(messages, info)
    started = clock.monotonic()
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(model))
    assert out["reason"] == "loop ran" and clock.monotonic() - started < 9, out
    assert out["usage"]["handover"] == "timeout", out["usage"]


def test_plan_with_a_key_filter_that_identifies_the_record_is_answered(answer_pg, monkeypatch):
    _planning(monkeypatch)
    probe = session(answer_pg, "q")
    row = probe.ctx.rows("Loan_Txn")[0]
    tid, cid, day = row["TransactionID"], row["CustomerID"], row["BusinessDate"]
    q = f"What was the amount of loan posting {tid} of customer {cid} on {day}?"
    plan_ = {"measure": "field/Loan_Txn/Amount", "aggregate": "value", "time": day, "time_field": "field/Loan_Txn/BusinessDate",
             "filters": [{"field": "field/Loan_Txn/TransactionID", "value": tid}, {"field": "field/Loan_Txn/CustomerID", "value": cid}]}
    value = _value(answer_pg, plan_, tid, cid, day)
    script = Script(understood(concepts=("loan posting amount",), conditions=[cond(tid), cond(cid), cond(day)]),
                    ("plan", {"plan": plan_}), OK)
    s = session(answer_pg, q)
    out = loop.run(s, q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["path"] == "plan", out
    assert "CustomerID" not in json.dumps(out["facts"][0]["filters"]), out["facts"]   # _fewest on the plan path


# ---------------------------------------------------------------- the handover code of each exit of the plan step

def _handover(pg, monkeypatch, step, *loop_steps):
    _planning(monkeypatch)
    latest = LATEST.get("d") or LATEST.setdefault("d", _latest(pg))
    q = f"How many customers in segment Private on {latest}?"
    script = Script(understood(conditions=[cond("segment Private"), cond(latest)]), step(latest), *loop_steps,
                    ("refuse", {"reason": "loop ran"}))
    out = loop.run(session(pg, q), q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran", out
    return out["usage"]["handover"]


LATEST = {}


def _good(latest):
    return ("plan", {"plan": {"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": "Private"}], "time": latest}})


def test_plan_handover_codes_for_no_plan_documents_query_error_no_fact_and_answer_check(answer_pg, monkeypatch):
    from pydantic_ai import ModelRetry
    LATEST["d"] = _latest(answer_pg)
    assert _handover(answer_pg, monkeypatch, lambda d: ("plan", {"plan": None, "reason": "two steps"})) == "no_plan"
    assert _handover(answer_pg, monkeypatch, lambda d: ("plan", {"plan": None, "documents_needed": True})) == "needs_documents"
    real = Session.query
    monkeypatch.setattr(Session, "query", lambda self, plan: {"error": "The data could not be queried with this plan."})
    assert _handover(answer_pg, monkeypatch, _good) == "query_error"
    monkeypatch.setattr(Session, "query", lambda self, plan: {"facts": [], "notes": []})
    assert _handover(answer_pg, monkeypatch, _good) == "no_fact"
    monkeypatch.setattr(Session, "query", real)
    monkeypatch.setattr(loop, "check_answer", lambda s, a: (_ for _ in ()).throw(ModelRetry("a number no tool returned")))
    assert _handover(answer_pg, monkeypatch, _good) == "answer_check"


def test_plan_handover_names_the_rule_when_the_gate_found_no_metric_or_field(answer_pg, monkeypatch):
    _planning(monkeypatch)
    q = "How long is the pilot service?"
    s = session(answer_pg, q)
    s.ctx.catalog = {"release": None, "concepts": [_concept("pilot_service", "pilot service", "open-memo")]}
    out = loop.run(s, q, [], model=FunctionModel(Script(understood(concepts=["pilot service"]), ("refuse", {"reason": "loop ran"}))))
    assert out["reason"] == "loop ran" and out["usage"]["rule"] == "no_measure" and out["usage"]["planCalls"] == 0, out


# ---------------------------------------------------------------- live diagnosis fixes (guards stricter than their rule)

AMOUNT = "field/Loan_Txn/Amount"


def test_plan_highest_or_lowest_answered_by_a_max_or_min_aggregate_honours_the_order_without_a_date(answer_pg, monkeypatch):
    _planning(monkeypatch)
    for order, aggregate in (("highest", "max"), ("lowest", "min")):
        q = f"What is the {order} loan posting amount?"
        plan_ = {"measure": AMOUNT, "aggregate": aggregate}
        value = _value(answer_pg, plan_)
        script = Script(understood(concepts=("loan posting amount",), order=order), ("plan", {"plan": plan_}), OK)
        s = session(answer_pg, q)
        out = loop.run(s, q, [], model=FunctionModel(script))
        assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["path"] == "plan", (order, out)
    wrong = Script(understood(concepts=("loan posting amount",), order="highest"),
                   ("plan", {"plan": {"measure": AMOUNT, "aggregate": "min"}}), ("refuse", {"reason": "loop ran"}))
    out = loop.run(session(answer_pg, "q"), "What is the highest loan posting amount?", [], model=FunctionModel(wrong))
    assert out["reason"] == "loop ran" and out["usage"]["handover"] == "ranking", out    # min does not answer highest


def test_plan_condition_that_only_repeats_what_is_counted_is_left_to_the_evaluator(answer_pg, monkeypatch):
    _planning(monkeypatch)
    latest = _latest(answer_pg)
    q = f"How many customers are on the books on {latest}?"
    plan_ = {"measure": CUSTOMERS, "time": latest}
    value = _value(answer_pg, plan_, latest)
    script = Script(understood(concepts=("customers on the books",), conditions=[cond("on the books"), cond(latest)]),
                    ("plan", {"plan": plan_}), OK)
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == value and out["usage"]["path"] == "plan", out
    assert "on the books" in str(script.seen[2]), script.seen[2]           # the evaluator judged that condition

    # a condition that names a listed value of the data is a restriction, even when the concepts repeat it
    q = f"How many private customers on {latest}?"
    script = Script(understood(concepts=("private customers",), conditions=[cond("private"), cond(latest)]),
                    ("plan", {"plan": plan_}), ("refuse", {"reason": "loop ran"}))
    out = loop.run(session(answer_pg, q), q, [], model=FunctionModel(script))
    assert out["reason"] == "loop ran" and out["usage"]["handover"] == "open_condition", out


def test_the_default_ask_agent_model_is_pinned_and_the_env_overrides_it(monkeypatch):
    from semantic_pipeline_v2.ask_agent import loop
    monkeypatch.delenv("V2_ASK_AGENT_MODEL", raising=False)
    assert loop.DEFAULT_MODEL == "mistral-large-2512" and loop.model_name().endswith("mistral-large-2512")
    monkeypatch.setenv("V2_ASK_AGENT_MODEL", "mistral-medium-latest")
    assert loop.model_name().endswith("mistral-medium-latest")
