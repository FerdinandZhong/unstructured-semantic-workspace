"""N1 (plan docs/plans/2026-12-01-v2-ask-stability-and-first-seconds.md): Ask gives the same outcome on every run of
the same question. Where code can see two readings (two records share a name the plan uses, a record and a cited
passage disagree), the clarification is built by code and is final; the loop never picks one with a model. Fake
models, real SQL. Every name below is synthetic data or invented for the test."""
import json
import threading
import time

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import ask_actions
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import ADMIN, MFG, Index, Script, plan, run
from test_ask_agent_loop import OK, Script as LoopScript, understood
from test_ask_first import ANSWERED, BASE, CLARIFY, ask, engines, served, who  # noqa: F401  (fixtures)

SHARED = "How many orders did Friendly Bike Shop place?"        # two stores of the synthetic data share this name
ORDERS = "metric/sales_order_count"
STORE_NAME = "field/Sales_Store/Name"


def _shared(pg):
    ws = load_workspace(MFG)
    ctx = ap._Ctx(SHARED, ws, ADMIN(MFG), pg, None, None, EntityKeys(ws), None, None, None)
    found, _ = ap._entities(ctx)
    return found, next(e for e in found if e.get("ambiguous"))


# ---------------------------------------------------------------- S1: a clarification built by code is final

CODE_CLARIFY = {**CLARIFY, "clarifiedBy": "code",
                "hints": [{"label": "Shop · 1", "text": "a?"}, {"label": "Shop · 2", "text": "b?"}]}


def test_n1_u1_a_clarification_built_by_code_is_returned_and_the_loop_never_runs(served, engines):  # noqa: F811
    engines.older = CODE_CLARIFY
    out = ask(served[0])
    assert who(engines) == ["older"] and out["status"] == "clarify" and out["clarifiedBy"] == "code", out
    assert out["agent"]["usage"] == {"first": "planner", "plannerCalls": 2, "modelCalls": 2}, out
    assert ask_actions._fallback(CODE_CLARIFY) is None


def test_n1_u2_a_clarification_from_a_model_guess_still_runs_the_loop(served, engines):  # noqa: F811
    engines.older = CLARIFY
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7, out
    assert ask_actions._fallback(CLARIFY) == "clarify"


def test_n1_u3_two_records_that_share_a_name_the_plan_uses_are_a_clarification_built_by_code(answer_pg):
    found, named = _shared(answer_pg)
    result = run(answer_pg, MFG, SHARED, Script([plan(measure=ORDERS, entities=[f"E{found.index(named) + 1}"])]))
    assert result["status"] == "clarify" and result["clarifiedBy"] == "code", result
    assert len(result["hints"]) == len(named["ambiguous"]) >= 2
    keys = [next(k for k in named["ambiguous"] if k in h["text"]) for h in result["hints"]]
    assert len(set(keys)) == len(keys), result["hints"]           # each choice names its own record


def test_n1_u4_a_shared_name_the_plan_does_not_use_forces_no_clarification(answer_pg):
    result = run(answer_pg, MFG, SHARED, Script([plan(measure=ORDERS)]))
    assert "clarifiedBy" not in result and result["status"] == "answered", result


# ---------------------------------------------------------------- S2: a linked record and the cited passage disagree

ASKED = "Which store does the supply agreement name as the buyer?"
AGREEMENT = {"supply-agreement": "Synthetic supply agreement. The buyer under this supply agreement is the store Contoso Cycles."}
STORE, STORE_ID, STORE_RECORDED = "Sales_Store", "292", "Next-Door Bike Store"     # a store of the synthetic data
STATED = "Contoso Cycles"                                                         # invented


def _link(table=STORE, key="BusinessEntityID", ident=STORE_ID, status="corrected", source="supply-agreement"):
    return {"source_id": source, "chunk_id": f"c-{source}", "definition_id": f"{MFG}:definition:manufacturing/field/{table}/Name",
            "relation": "states_value_of", "stated_value": STATED, "status": status,
            "entity_keys": [{"key": f"{table}.{key}={ident}", "how": "stated"}]}


def _need():
    return plan(answer="text", evidence=[{"need": "the store the supply agreement names as the buyer", "type": "text",
                                          "party": None, "required": True}])


def _read(value=STATED):
    return {"found": [{"need": 1, "clause": 1, "value": value}], "supporting": [], "summary": ""}


def _older(pg, links, question=ASKED, principal=None, ws=None):
    ws = ws or load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
    chat = Script([_need()], [_read()])
    out = ap.answer(question, ws, principal or ADMIN(MFG), database=pg, chunks=Index(AGREEMENT), links=lambda: links,
                    entity_keys=EntityKeys(load_workspace(MFG)), chat=chat)
    return out, chat


def test_n1_u5_a_record_of_the_asked_kind_that_differs_from_the_cited_passage_is_a_clarification_built_by_code(answer_pg):
    out, chat = _older(answer_pg, [_link()])
    assert out["status"] == "clarify" and out["clarifiedBy"] == "code", out
    assert STORE_RECORDED in out["reason"] and STATED in out["reason"], out["reason"]
    assert [h["label"] for h in out["hints"]] == [ap.RECORDED_VALUE.format(value=STORE_RECORDED),
                                                  ap.STATED_VALUE.format(value=STATED)], out["hints"]
    assert STORE_ID in out["hints"][0]["text"] and ap.DOCUMENT_ASK in out["hints"][1]["text"], out["hints"]
    # the document's choice is answered from the document: it never asks the same thing again
    again, _ = _older(answer_pg, [_link()], question=out["hints"][1]["text"])
    assert again["status"] == "answered" and again["conclusion"] == STATED, again


def test_n1_u6_a_linked_record_of_another_kind_or_a_link_nobody_approved_changes_nothing(answer_pg):
    plain, _ = _older(answer_pg, [])
    assert plain["status"] == "answered" and plain["conclusion"] == STATED, plain
    for links in ([_link(table="Purchasing_Vendor", ident="1492")], [_link(status="proposed")]):
        out, _ = _older(answer_pg, links)
        assert out["status"] == "answered" and out["conclusion"] == STATED and "clarifiedBy" not in out, out


def _loop_session(pg, links, question=ASKED, principal=None, ws=None):
    ws = ws or load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
    return Session(question, ws, principal or ADMIN(MFG), database=pg, chunks=Index(AGREEMENT), links=lambda: links,
                   entity_keys=EntityKeys(load_workspace(MFG)))


def test_n1_u8_the_loop_gives_the_same_two_choices_before_its_evaluator(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    older, _ = _older(answer_pg, [_link()])
    s = _loop_session(answer_pg, [_link()])
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}))
    out = loop.run(s, ASKED, [], model=FunctionModel(script))       # an evaluator call would run the script out
    assert out["kind"] == "clarify" and out["clarifiedBy"] == "code" and not s.checks, out
    assert out["question"] == older["reason"], out
    assert [(c["label"], c["reply"]) for c in out["choices"]] == [(h["label"], h["text"]) for h in older["hints"]], out
    assert script.requests == 3, script.requests


# ---------------------------------------------------------------- S3: the loop's query on a name two records share

def _query_shared():
    return ("tool", "query", {"plan": {"measure": ORDERS, "filters": [{"field": STORE_NAME, "value": "Friendly Bike Shop"}]}})


def test_n1_u7_a_loop_query_on_a_shared_name_ends_in_the_older_paths_clarification(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    found, named = _shared(answer_pg)
    older = run(answer_pg, MFG, SHARED, Script([plan(measure=ORDERS, entities=[f"E{found.index(named) + 1}"])]))
    s = Session(SHARED, load_workspace(MFG), ADMIN(MFG), database=answer_pg, chunks=Index({}), links=lambda: [],
                entity_keys=EntityKeys(load_workspace(MFG)))
    script = LoopScript(understood(concepts=("orders",)), _query_shared())       # any later model turn runs the script out
    out = loop.run(s, SHARED, [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["clarifiedBy"] == "code" and not s.checks and not s.facts, out
    assert out["question"] == older["reason"], out
    assert [(c["label"], c["reply"]) for c in out["choices"]] == [(h["label"], h["text"]) for h in older["hints"]], out
    assert script.requests == 2, script.requests


# ---------------------------------------------------------------- N1-U9: a restricted account

WB = f"{MFG}:source:test-workbook"
RESTRICTED = {"id": "r", "role": "viewer", "datasets": [MFG], "withheld": [WB]}


def _restricted_view():
    """The manufacturing view of an account for which the source behind Sales_Store is withheld."""
    ws = load_workspace(MFG)
    tables = [t for t in EntityKeys(ws).fields if t != STORE]
    return {**ws, "sources": [*ws["sources"], {"id": WB, "title": "workbook", "kind": "workbook", "access": "withheld"},
                              {"id": f"{MFG}:source:test-readable", "title": "readable tables", "kind": "workbook",
                               "structuredImport": {"tables": [{"name": t} for t in tables]}}]}


def test_n1_u9_a_withheld_record_never_appears_in_a_clarification_on_either_path(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    _, named = _shared(answer_pg)
    view = _restricted_view()
    keys = [*named["ambiguous"], STORE_RECORDED]
    shown = lambda out: [k for k in keys if k in json.dumps(out, default=str)]  # noqa: E731
    # older path: the shared name of the withheld table is no record, so no choice names one
    ctx = ap._Ctx(SHARED, view, RESTRICTED, answer_pg, None, None, EntityKeys(view), None, None, None)
    assert not any(e["table"] == STORE for e in ap._entities(ctx)[0])
    older = ap.answer(SHARED, view, RESTRICTED, database=answer_pg, chunks=Index({}), entity_keys=EntityKeys(view),
                      chat=Script([plan(measure=ORDERS)] * 2))
    assert "clarifiedBy" not in older and not shown(older), older
    # loop: a query on the withheld name is refused as withheld; no clarification is built
    s = Session(SHARED, view, RESTRICTED, database=answer_pg, chunks=Index({}), links=lambda: [], entity_keys=EntityKeys(view))
    got = s.query(_query_shared()[2]["plan"])
    assert "error" in got and s.clarified is None and not shown(got), got
    # the conflict rule: a linked record of a withheld table is never read, on either path
    out, _ = _older(answer_pg, [_link()], principal=RESTRICTED, ws=view)
    assert out["status"] == "answered" and "clarifiedBy" not in out and not shown(out), out
    s = _loop_session(answer_pg, [_link()], principal=RESTRICTED, ws=view)
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}), OK)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and not shown(out), out


# ---------------------------------------------------------------- S4: ids, search order and the query embedding

FIN = "financial-services"
CUSTOMERS, SEGMENT = "metric/customers_on_business_date", "field/Customers/CustomerSegment"


def test_n1_u10_two_tool_calls_of_one_turn_get_unique_ids_in_call_order(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    from test_ask_agent_loop import session
    asked = "How many customers in segment Private and in segment Retail?"
    s = session(answer_pg, asked)
    first = threading.Event()

    def facts(ctx, checked, offers):        # the first call finishes last: the ids must still follow the call order
        segment = checked["filters"][0]["value"]
        if segment == "Private":
            first.wait(0.5)
            time.sleep(0.2)
        else:
            first.set()
        return [{"definition": CUSTOMERS, "label": "Customers", "value": len(segment), "filters": {"segment": segment}}]
    monkeypatch.setattr(ap, "_all_facts", facts)
    calls = [{"measure": CUSTOMERS, "filters": [{"field": SEGMENT, "value": v}]} for v in ("Private", "Retail")]
    seen = {"n": 0}

    def model(messages, info):
        seen["n"] += 1
        if seen["n"] == 1:
            return LoopScript(understood())(messages, info)
        if seen["n"] == 2:
            return ModelResponse(parts=[ToolCallPart("query", {"plan": c}) for c in calls])
        return LoopScript(("refuse", {"reason": "Stop here."}))(messages, info)
    loop.run(s, asked, [], model=FunctionModel(model))
    assert sorted(s.facts) == ["F1", "F2"], s.facts
    assert [s.facts[f]["filters"]["segment"] for f in ("F1", "F2")] == ["Private", "Retail"], s.facts


def test_n1_u11_fused_rows_with_equal_scores_are_ordered_by_source_then_chunk(tmp_path, monkeypatch):
    import random
    from lancedb.rerankers import RRFReranker
    from test_chunk_index import KeywordEmbedder
    from test_chunk_index_search import chinese_index
    index = chinese_index(tmp_path)
    real = RRFReranker.rerank_hybrid
    shuffle = random.Random(7)

    def tied(self, query, by_vector, by_text):
        table = real(self, query, by_vector, by_text)
        rows = table.to_pylist()
        shuffle.shuffle(rows)
        for r in rows:
            r["_relevance_score"] = 0.5
        return table.from_pylist(rows, schema=table.schema)
    monkeypatch.setattr(RRFReranker, "rerank_hybrid", tied)
    vector = KeywordEmbedder().embed(["kiln"])[0]
    runs = [[(r["source_id"], r["chunk_id"]) for r in index.search(["ds"], "kiln 交货", vector, limit=10)["rows"]] for _ in range(4)]
    assert len(runs[0]) >= 2 and runs[0] == sorted(runs[0]), runs[0]
    assert all(r == runs[0] for r in runs), runs


def test_n1_u12_the_same_query_text_is_embedded_once(answer_pg):
    class Counting:
        calls = 0

        def embed(self, texts):
            Counting.calls += 1
            return [[0.1, 0.2] for _ in texts]
    ws = load_workspace(MFG)
    ctx = ap._Ctx("q", ws, ADMIN(MFG), answer_pg, Index({"memo": "Synthetic memo."}), None, EntityKeys(ws), None,
                  Counting(), None)
    for _ in range(3):
        ap._search(ctx, "service level of the pilot")
    assert Counting.calls == 1
    ap._search(ctx, "another question")
    assert Counting.calls == 2


# ---------------------------------------------------------------- N1-U13: a question with no second reading is unchanged

DATA_Q = "How many sales orders were placed in 2024?"


def _pinned(reply):
    keep = ("status", "conclusion", "summary", "reason", "definitions", "citations", "hints", "clarifiedBy")
    return json.loads(json.dumps({k: reply.get(k) for k in keep}, default=str))


def test_n1_u13_answers_with_no_second_reading_keep_their_reply_and_model_requests(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    got = {}
    chat = Script([plan(measure=ORDERS, time=["D1"])])
    got["older data"] = (_pinned(run(answer_pg, MFG, DATA_Q, chat)), len(chat.calls))
    out, chat = _older(answer_pg, [])
    got["older document"] = (_pinned(out), len(chat.calls))
    from test_ask_agent_loop import _answered
    s, _, value = _answered(answer_pg)
    script = LoopScript(understood(), ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"],
                                                  "citations": [], "assumed": []}), OK)
    out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
    got["loop data"] = ({k: out.get(k) for k in ("kind", "conclusion", "sentence")}, script.requests)
    s = _loop_session(answer_pg, [])
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}), OK)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    got["loop document"] = ({k: out.get(k) for k in ("kind", "conclusion", "sentence")}, script.requests)
    assert got == PINNED, json.dumps(got, default=str)


# the replies and model requests of these questions before N1, read on the code without this change (report)
PINNED = {
    'older data': ({'status': 'answered', 'conclusion': 14244, 'summary': 'Sales order count: 14244', 'reason': None, 'definitions': ['manufacturing:definition:adventureworks_manufacturing_demo/metric/sales_order_count', 'manufacturing:definition:adventureworks_manufacturing_demo/field/Sales_SalesOrderHeader/OrderDate'], 'citations': [], 'hints': None, 'clarifiedBy': None}, 1),
    'older document': ({'status': 'answered', 'conclusion': 'Contoso Cycles', 'summary': 'the store the supply agreement names as the buyer: Contoso Cycles', 'reason': None, 'definitions': [], 'citations': [{'source': 'supply-agreement', 'title': 'supply-agreement', 'path': None, 'chunkId': 'c-supply-agreement', 'span': 'The buyer under this supply agreement is the store Contoso Cycles.', 'role': 'primary'}], 'hints': None, 'clarifiedBy': None}, 2),
    'loop data': ({'kind': 'answer', 'conclusion': 9, 'sentence': '9 customers.'}, 3),
    'loop document': ({'kind': 'answer', 'conclusion': 'Contoso Cycles', 'sentence': 'The buyer is Contoso Cycles.'}, 4),
}


# ---------------------------------------------------------------- fix round 1 (independent review, 2 December 2026)

def _masking(monkeypatch, secret):
    """The reader's masking of identifiers: every `secret` value is replaced, as `identifier_mask` would."""
    from semantic_pipeline_v2 import workspace_server
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "masked",
                        lambda self, value: json.loads(json.dumps(value).replace(secret, "•••")))


ENTITY_CODE = {**CLARIFY, "clarifiedBy": "code", "hints": [{"label": "Shop · 292", "text": "How many orders did Store 292 place?"},
                                                          {"label": "Shop · 294", "text": "How many orders did Store 294 place?"}]}
CONFLICT_CODE = {**CLARIFY, "clarifiedBy": "code", "hints": [
    {"label": "The recorded value: Next-Door Bike Store", "text": "What is the Name of Store 292?"},
    {"label": "The value the document states: Contoso Cycles", "text": "Which store? Give the value the document states."}]}


@pytest.mark.parametrize("older", [ENTITY_CODE, CONFLICT_CODE], ids=["entity", "recorded-value"])
def test_fix1_i1_a_code_clarification_with_fewer_than_two_unmasked_choices_still_runs_the_loop(served, engines, monkeypatch, older):  # noqa: F811
    _masking(monkeypatch, "29")
    engines.older = older
    out = ask(served[0])
    assert who(engines) == ["older", "loop"] and out["conclusion"] == 7, out
    assert out["agent"]["usage"]["fallback"] == "clarify", out


def test_fix1_i1_choices_that_survive_masking_keep_the_clarification_final(served, engines, monkeypatch):  # noqa: F811
    _masking(monkeypatch, "Contoso")          # masks nothing these choices hold
    engines.older = ENTITY_CODE
    out = ask(served[0])
    assert who(engines) == ["older"] and out["clarifiedBy"] == "code" and len(out["hints"]) == 2, out


def test_fix1_i2_recorded_against_cited_figures_is_no_clarification_built_by_code():
    assert not ap._by_code("figures")
    figures = {**CLARIFY, "hints": ap._hints(type("C", (), {"question": "What was the limit?", "offers": None})(), "figures", {})["hints"]}
    assert ask_actions._fallback(figures) == "clarify"


def test_fix1_i3_a_shared_name_with_the_key_of_one_record_asks_nothing(answer_pg):
    _, named = _shared(answer_pg)
    key = named["ambiguous"][0]
    asked = f"How many orders did Friendly Bike Shop {key} place?"
    s = Session(asked, load_workspace(MFG), ADMIN(MFG), database=answer_pg, chunks=Index({}), links=lambda: [],
                entity_keys=EntityKeys(load_workspace(MFG)))
    got = s.query({"measure": ORDERS, "filters": [{"field": STORE_NAME, "value": "Friendly Bike Shop"},
                                                  {"field": "field/Sales_Store/BusinessEntityID", "value": key}]})
    assert s.clarified is None and got.get("error") != ap_tools().SHARED_NAME, got


def ap_tools():
    from semantic_pipeline_v2.ask_agent import tools
    return tools


def test_fix1_i4_an_answer_to_the_conflict_clarification_in_own_words_is_answered(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    asked, _ = _older(answer_pg, [_link()])
    reply = "The one in the contract, please."
    turns = [{"text": ASKED, "status": "clarify", "said": asked["reason"]}]
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
    out = ap.answer(f"{ASKED} {reply}", ws, ADMIN(MFG), database=answer_pg, chunks=Index(AGREEMENT), links=lambda: [_link()],
                    entity_keys=EntityKeys(ws), chat=Script([_need()], [_read()]), settled=[t["said"] for t in turns])
    assert out["status"] == "answered" and out["conclusion"] == STATED, out
    s = Session(reply, ws, ADMIN(MFG), database=answer_pg, chunks=Index(AGREEMENT), links=lambda: [_link()],
                entity_keys=EntityKeys(ws), history=turns)
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}), OK)
    out = loop.run(s, reply, turns, model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] == STATED, out


def test_fix1_m3_values_that_differ_only_by_end_punctuation_are_the_same():
    assert ap._same_value("Contoso Cycles.", "Contoso Cycles") and ap._same_value("Contoso Cycles", "contoso cycles。")
    assert not ap._same_value("Contoso Cycles", "Contoso Cycle")


def test_fix1_m5_the_plan_step_ends_with_the_code_clarification_on_a_shared_name(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "1")
    found, named = _shared(answer_pg)
    older = run(answer_pg, MFG, SHARED, Script([plan(measure=ORDERS, entities=[f"E{found.index(named) + 1}"])]))
    s = Session(SHARED, load_workspace(MFG), ADMIN(MFG), database=answer_pg, chunks=Index({}), links=lambda: [],
                entity_keys=EntityKeys(load_workspace(MFG)))
    step = ("plan", {"plan": _query_shared()[2]["plan"], "documents_needed": False, "reason": ""})
    script = LoopScript(understood(concepts=("orders",)), step)       # no evaluator call and no loop turn follow
    out = loop.run(s, SHARED, [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["clarifiedBy"] == "code" and out["usage"]["path"] == "plan", out
    assert [(c["label"], c["reply"]) for c in out["choices"]] == [(h["label"], h["text"]) for h in older["hints"]], out
    assert script.requests == 2 and not s.checks, script.requests


def test_fix1_m7_a_cached_query_vector_is_never_shared_with_a_caller():
    class Fixed:
        def embed(self, texts):
            return [[0.1, 0.2] for _ in texts]
    e = Fixed()
    first = ap.query_vector(e, "a question")
    first.append(9.9)
    assert ap.query_vector(e, "a question") == [0.1, 0.2]


# ---------------------------------------------------------------- fix round 2 (re-review, 2 December 2026)

def _hiding(secret):
    """A reader's masking as `WorkspaceRequest.masked` applies it: every `secret` value replaced."""
    return lambda value: json.loads(json.dumps(value).replace(secret, "•••"))


def _s3_session(pg, masked=None):
    kw = {"masked": masked} if masked else {}
    return Session(SHARED, load_workspace(MFG), ADMIN(MFG), database=pg, chunks=Index({}), links=lambda: [],
                   entity_keys=EntityKeys(load_workspace(MFG)), **kw)


def test_fix2_r1_s3_does_not_fire_for_a_reader_who_cannot_see_two_choices(answer_pg):
    _, named = _shared(answer_pg)
    s = _s3_session(answer_pg, masked=_hiding(named["ambiguous"][0][:2]))
    got = s.query(_query_shared()[2]["plan"])
    assert s.clarified is None and "error" not in got and s.facts, got          # the loop goes on as before this task


def test_fix2_r1_s2_goes_on_to_the_evaluator_for_a_reader_who_cannot_see_two_choices(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
    s = Session(ASKED, ws, ADMIN(MFG), database=answer_pg, chunks=Index(AGREEMENT), links=lambda: [_link()],
                entity_keys=EntityKeys(ws), masked=_hiding(STORE_ID))
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}), OK)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and len(s.checks) == 1, out


def test_fix2_r1_a_reader_without_masking_still_gets_both_code_clarifications(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    s = _s3_session(answer_pg, masked=lambda value: value)
    s.query(_query_shared()[2]["plan"])
    assert s.clarified is not None
    s = _loop_session(answer_pg, [_link()])
    s.masked = lambda value: value
    script = LoopScript(understood(kind="document", concepts=("store", "supply agreement")),
                        ("tool", "search_passages", {"words": "store supply agreement buyer"}),
                        ("answer", {"value_from": "P1", "value": STATED, "sentence": f"The buyer is {STATED}.",
                                    "citations": [{"passage_id": "P1", "quote": STATED}]}))
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and out["clarifiedBy"] == "code", out


def test_fix2_r2_a_short_prefix_never_settles_the_conflict(answer_pg):
    for said in ("The", "The record"):
        ws = load_workspace(MFG)
        ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
        out = ap.answer(ASKED, ws, ADMIN(MFG), database=answer_pg, chunks=Index(AGREEMENT), links=lambda: [_link()],
                        entity_keys=EntityKeys(ws), chat=Script([_need()], [_read()]), settled=[said])
        assert out["status"] == "clarify" and out["clarifiedBy"] == "code", (said, out)


def test_fix2_r3_the_clarify_turn_of_the_history_reaches_the_answer_path_as_settled(served, engines, monkeypatch):  # noqa: F811
    seen = []
    fake = ap.answer

    def older(*a, **k):
        seen.append(k.get("settled"))
        return fake(*a, **k)
    monkeypatch.setattr(ap, "answer", older)
    said = "The record of this store holds A, and the cited document states B. Which one do you mean?"
    ask(served[0], history=[{"text": "Which store?", "status": "clarify", "said": said}])
    assert seen and seen[0] == [said], seen


# ---------------------------------------------------------------- fix round 3 (2 December 2026)

def test_fix3_m2_a_masking_reader_served_into_the_loop_gets_no_s3_clarification(served, engines, monkeypatch, answer_pg):  # noqa: F811
    """The real route and the real loop (fake model, real SQL): the reader's masking hides the shared store's keys, so
    no two choices are left and the loop goes on as before this task (it is never asked for a record it cannot see)."""
    from test_ask_first import NOT_STATED
    from semantic_pipeline_v2 import ask_agent
    _, named = _shared(answer_pg)
    _masking(monkeypatch, named["ambiguous"][0])
    engines.older = NOT_STATED
    monkeypatch.setattr(ask_agent, "answer", REAL_ANSWER)
    script = LoopScript(understood(concepts=("orders",)), _query_shared(), ("refuse", {"reason": "Stop here."}))
    real = loop.run
    monkeypatch.setattr(loop, "run", lambda s, text, history, resume=None: real(s, text, history, model=FunctionModel(script),
                                                                                  resume=resume))
    status, out = served[0]("POST", "/api/ask", {"dataset": MFG, "text": SHARED, "context": {}})
    assert status == 200 and out["result"]["status"] == "refused" and "clarifiedBy" not in out["result"], out
    assert script.requests == 3, script.requests


from semantic_pipeline_v2.ask_agent import answer as REAL_ANSWER  # noqa: E402  (before the `engines` fixture replaces it)


# ---------------------------------------------------------------- whole-branch fix round (2 December 2026)

PEOPLE = "How many people have the last name Diaz?"     # Person_Person: FirstName, MiddleName, LastName (synthetic data)


def test_wb_i1_a_name_part_shared_by_many_people_asks_nothing_in_the_loop(answer_pg):
    s = Session(PEOPLE, load_workspace(MFG), ADMIN(MFG), database=answer_pg, chunks=Index({}), links=lambda: [],
                entity_keys=EntityKeys(load_workspace(MFG)))
    got = s.query({"measure": "field/Person_Person/BusinessEntityID", "aggregate": "count",
                   "filters": [{"field": "field/Person_Person/LastName", "value": "Diaz"}]})
    assert s.clarified is None and got.get("error") != ap_tools().SHARED_NAME, got


def test_wb_i1_the_older_paths_clarification_for_a_name_part_is_not_built_by_code(answer_pg):
    ws = load_workspace(MFG)
    ctx = ap._Ctx(PEOPLE, ws, ADMIN(MFG), answer_pg, None, None, EntityKeys(ws), None, None, None)
    person = {"id": "E1", "table": "Person_Person", "column": "BusinessEntityID", "value": None, "how": "named",
              "text": "Diaz", "span": "diaz", "ambiguous": ["1", "2"]}
    ctx.offers = {"entities": [person]}
    assert not ap._by_code(ap.shared_name(person), ctx)
    store = {**person, "table": "Sales_Store", "text": "Friendly Bike Shop"}
    ctx.offers = {"entities": [store]}
    assert ap._by_code(ap.shared_name(store), ctx)          # one name column: a record's name, as before


def test_wb_i1_the_message_counts_every_record_that_shares_the_name(answer_pg, monkeypatch):
    s = _s3_session(answer_pg)
    many = [{"BusinessEntityID": str(1000 + i), "Name": "Friendly Bike Shop", "SalesPersonID": str(i)} for i in range(12)]
    monkeypatch.setattr(s.ctx, "rows", lambda table: many if table == "Sales_Store" else [])
    s.query(_query_shared()[2]["plan"])
    assert s.clarified and s.clarified[0].startswith("12 records of Sales_Store"), s.clarified
    ws = load_workspace(MFG)
    ctx = ap._Ctx(SHARED, ws, ADMIN(MFG), answer_pg, None, None, EntityKeys(ws), None, None, None)
    monkeypatch.setattr(ctx, "rows", lambda table: many if table == "Sales_Store" else [])
    found = [e for e in ap._entities(ctx)[0] if e["table"] == "Sales_Store"]
    assert found and str(ap.shared_name(found[0])).startswith("12 records"), found


def test_wb_m2_an_older_clarification_kept_after_the_loop_stops_ends_at_decide(served, engines):  # noqa: F811
    from test_ask_first import LOOP_REFUSAL
    from semantic_pipeline_v2 import ask_trace
    engines.older, engines.loop = CLARIFY, LOOP_REFUSAL
    engines.during = lambda: ask_trace.mark("read")              # the loop was reading when it timed out
    status, out = served[0]("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    stopped = [s["key"] for s in out["trace"] if s["detail"].get("stopped")]
    assert out["result"]["status"] == "clarify" and stopped == ["decide"], out["trace"]


def test_wb_m3_the_evaluator_filter_reads_the_sentence_when_no_value_was_copied():
    from types import SimpleNamespace
    seen = []
    s = SimpleNamespace(facts={}, heard=[ASKED], fixed=set(), passages={"P1": ("doc", "c1")}, conclusion=None,
                        amendment=lambda cites, text: seen.append(text))
    a = loop.Answer(value_from="P1", sentence="Changed from 12 to 18 months.", citations=[])
    loop._unpicked(s, loop.Verdict(conditions=[], answers_the_question=True, chose_for_user=["x"]), a)
    assert seen == ["Changed from 12 to 18 months."], seen


# ---------------------------------------------------------------- A9 (2 December 2026): no required part found

PO_ASKED = "Who is the vendor of purchase order 4004, which ship method does it use, and when did it ship?"


def _po_plan():
    needs = [{"need": n, "type": t, "party": None, "required": True}
             for n, t in (("vendor name", "text"), ("ship method name", "text"), ("ship date", "date"))]
    return plan(measure="field/Purchasing_PurchaseOrderHeader/VendorID", aggregate="value", answer="text", evidence=needs,
                filters=[{"field": "field/Purchasing_PurchaseOrderHeader/PurchaseOrderID", "value": "4004"}])


def test_a9_an_answer_with_none_of_its_required_parts_found_is_marked_internally(answer_pg):
    flags = {}
    ws = load_workspace(MFG)
    out = ap.answer(PO_ASKED, ws, ADMIN(MFG), database=answer_pg, chunks=Index({}), entity_keys=EntityKeys(ws),
                    chat=Script([_po_plan()]), flags=flags)
    assert out["status"] == "answered" and flags == {"unmet": True}, (out, flags)     # the older reply itself is unchanged
    assert not [k for k in out if "unmet" in k], out
    data, doc = {}, {}
    run_flags = lambda f: ap.answer(DATA_Q, ws, ADMIN(MFG), database=answer_pg, chunks=Index({}), entity_keys=EntityKeys(ws),  # noqa: E731
                                    chat=Script([plan(measure=ORDERS, time=["D1"])]), flags=f)
    assert run_flags(data)["status"] == "answered" and not data.get("unmet")         # no evidence need: final as today
    ws2 = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in AGREEMENT)]}
    found = ap.answer(ASKED, ws2, ADMIN(MFG), database=answer_pg, chunks=Index(AGREEMENT), links=lambda: [],
                      entity_keys=EntityKeys(ws), chat=Script([_need()], [_read()]), flags=doc)
    assert found["status"] == "answered" and not doc.get("unmet")                    # a required need found: final




@pytest.fixture
def unmet(engines, monkeypatch):  # noqa: F811
    """The older engine returns an answer with none of its required parts found (flag as answer_path sets it)."""
    def older(text, workspace, principal, **k):
        engines.calls.append(("older", text, k.get("definition")))
        from semantic_pipeline_v2 import ask_trace
        ask_trace.count("modelCalls")
        ask_trace.count("modelCalls")
        if isinstance(k.get("flags"), dict):
            k["flags"]["unmet"] = True
        return dict(ANSWERED)
    monkeypatch.setattr(ap, "answer", older)
    return engines


def test_a9_the_loop_takes_over_an_answer_with_no_required_part_found(served, unmet):  # noqa: F811
    out = ask(served[0])
    assert who(unmet) == ["older", "loop"] and out["conclusion"] == 7, out
    assert out["agent"]["usage"] == {"modelCalls": 6, "plannerCalls": 2, "loopCalls": 4, "toolCalls": 3, "first": "planner",
                                     "fallback": "unmet"}, out


def test_a9_a_loop_that_runs_out_of_time_returns_its_refusal_never_the_partial_answer(served, unmet, monkeypatch):  # noqa: F811
    from test_ask_first import LOOP_REFUSAL
    unmet.loop = LOOP_REFUSAL
    out = ask(served[0])
    assert who(unmet) == ["older", "loop"] and out["status"] == "refused" and out["reason"] == "No checked answer.", out
    unmet.calls = []
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "5")          # too little left to run the loop at all
    out = ask(served[0])
    assert who(unmet) == ["older"] and out["status"] == "refused" and out["conclusion"] is None, out
    assert out["agent"]["usage"]["fallback_skipped"] == "time", out


def test_a9_with_the_agent_off_and_on_the_answer_route_the_older_reply_is_unchanged(served, unmet, monkeypatch):  # noqa: F811
    monkeypatch.delenv("V2_ASK_AGENT")
    out = ask(served[0])
    assert who(unmet) == ["older"] and out["conclusion"] == 42 and "agent" not in out, out
    # the answer route runs the real older path on the observed form: its reply is answered as today, with no marker
    from semantic_pipeline_v2 import workspace_server
    real = REAL_AP_ANSWER
    monkeypatch.setattr(workspace_server, "answer", lambda q, ws, p, **k: real(PO_ASKED, ws, p, **{**k, "chat": Script([_po_plan()])}))
    status, got = served[0]("POST", "/api/answer", {"dataset": MFG, "question": PO_ASKED})
    assert status == 200 and got["status"] == "answered" and got["conclusion"] is not None, got
    assert not [k for k in got if "unmet" in k], got


def test_a9_an_answer_with_a_required_part_found_stays_final(served, engines):  # noqa: F811
    out = ask(served[0])
    assert who(engines) == ["older"] and out["agent"]["usage"] == {"first": "planner", "plannerCalls": 2, "modelCalls": 2}, out


REAL_AP_ANSWER = ap.answer         # before any fixture replaces it


def test_a9_a_loop_that_breaks_never_returns_the_partial_answer(served, unmet):  # noqa: F811
    unmet.loop = RuntimeError("the loop broke")
    out = ask(served[0])
    assert who(unmet) == ["older", "loop"] and out["status"] == "refused" and out["conclusion"] is None, out
    assert out["agent"]["usage"]["fallback"] == "unmet", out


# ---------------------------------------------------------------- A10 (2 December 2026): bounded embedding calls

class _Provider:
    """A double of the provider client: every embeddings.create call times out (or succeeds), recording its keywords."""

    def __init__(self, fail=True):
        self.fail, self.calls = fail, []
        self.embeddings = self

    def create(self, model, inputs, **kw):
        self.calls.append(kw)
        if self.fail:
            raise TimeoutError("read timed out")
        return type("R", (), {"data": [type("D", (), {"index": i, "embedding": [0.5] * 1024})() for i in range(len(inputs))]})()


def test_a10_a_question_embedding_has_a_short_limit_and_one_repeat_and_stores_nothing(monkeypatch):
    from semantic_pipeline_v2 import chunk_index
    slept = []
    monkeypatch.setattr(chunk_index.time, "sleep", slept.append)
    provider = _Provider()
    embedder = chunk_index.MistralEmbedder("", client=provider)
    with pytest.raises(TimeoutError):
        ap.query_vector(embedder, "Which store does the agreement name?")
    assert provider.calls == [{"timeout_ms": 20000}] * 2 and slept == [1], (provider.calls, slept)
    assert 2 * 20 + sum(slept) < 180                              # the worst case stays well under the Ask limit
    assert "Which store does the agreement name?" not in ap._VECTORS.get(embedder, {})


def test_a10_documents_keep_their_retries_with_a_long_limit_per_call(monkeypatch):
    import mistralai.client
    from semantic_pipeline_v2 import chunk_index
    slept, made = [], []
    monkeypatch.setattr(chunk_index.time, "sleep", slept.append)
    provider = _Provider()

    def client(**kw):
        made.append(kw)
        return provider
    monkeypatch.setattr(mistralai.client, "Mistral", client)
    with pytest.raises(TimeoutError):
        chunk_index.MistralEmbedder("a-test-key").embed(["a passage"])
    assert made == [{"api_key": "a-test-key", "timeout_ms": 120000}], made
    assert slept == list(chunk_index.EMBED_BACKOFF) and len(provider.calls) == len(chunk_index.EMBED_BACKOFF) + 1


def test_a10_a_timed_out_question_falls_back_to_keywords_in_both_callers(answer_pg, monkeypatch, tmp_path):
    import threading
    from semantic_pipeline_v2 import chunk_index
    from semantic_pipeline_v2.ask_agent import tools
    from semantic_pipeline_v2.embedding_cache import CachedEmbedder, EmbeddingCache
    monkeypatch.setattr(chunk_index.time, "sleep", lambda s: None)
    seen = []

    class Searched(Index):
        def search(self, datasets, query, vector, exclude_sources=(), limit=20):
            seen.append(vector)
            return super().search(datasets, query, vector, exclude_sources, limit)
    ws = load_workspace(MFG)
    ctx = ap._Ctx("q", ws, ADMIN(MFG), answer_pg, Searched({"memo": "Synthetic memo."}), None, EntityKeys(ws), None,
                  chunk_index.MistralEmbedder("", client=_Provider()), None)
    rows, mode = ap._search(ctx, "service level")
    assert seen == [None] and rows and "Embedding search was unavailable; keyword search was used." in ctx.notes
    cache = EmbeddingCache(tmp_path / "none")
    found = []
    monkeypatch.setattr(tools.cs, "search_descriptors", lambda index, words, datasets, limit, vector, exclude_sources:
                        found.append(vector) or {"candidates": []})
    monkeypatch.setattr(tools.cs, "closure", lambda found_, graph: {"added": []})
    s = _s3_session(answer_pg)
    s.descriptors = {"embedder": CachedEmbedder(cache, chunk_index.MistralEmbedder("", client=_Provider())),
                     "lock": threading.Lock(), "index": None, "graph": {}}
    s._searched("store name")
    assert found == [None] and len(cache) == 0                    # the meaning leg is off; nothing was stored


def test_a10_leftover_a_loop_that_raises_after_an_older_clarification_ends_at_decide(served, engines):  # noqa: F811
    from semantic_pipeline_v2 import ask_trace
    engines.older, engines.loop = CLARIFY, RuntimeError("the loop broke")

    def during():
        ask_trace.mark("read")
    engines.during = during
    status, out = served[0]("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    stopped = [s["key"] for s in out["trace"] if s["detail"].get("stopped")]
    assert out["result"]["status"] == "clarify" and stopped == ["decide"], out["trace"]


# ---------------------------------------------------------------- A11 (2 December 2026): float keys and the stall rule

MATCH = "Do the price and total stated in the contract match purchase order 4004?"
PO_ID = "field/Purchasing_PurchaseOrderHeader/PurchaseOrderID"


def _po_session(pg):
    from semantic_pipeline_v2 import foundation as fd
    ws = load_workspace(MFG)
    return Session(MATCH, ws, ADMIN(MFG), database=pg, chunks=Index({}), links=lambda: [], entity_keys=EntityKeys(ws),
                   foundation=fd.load(MFG, environ={fd.SWITCH: "1"}))


def _po_query(column, key=4004.0):
    return {"measure": f"field/Purchasing_PurchaseOrderHeader/{column}", "aggregate": "value",
            "filters": [{"field": PO_ID, "value": key}]}


def test_a11_the_observed_sequence_with_a_float_key_now_runs_and_answers(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    s = _po_session(answer_pg)
    said = [{"text": t, "english": t} for t in ("purchase order 4004", "stated in the contract")]     # the contract stays open
    script = LoopScript(understood(concepts=("purchase order", "price", "total"), conditions=said),
                        *(("tool", "query", {"plan": _po_query(c)}) for c in ("TotalDue", "SubTotal", "TaxAmt", "Freight")),
                        ("tool", "values_of", {"field": PO_ID, "like": "4004"}),
                        ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": [4004.0], "attributes": ["total_due"]}),
                        ("answer", {"value_from": "F5", "facts": ["F1", "F5"], "citations": [], "assumed": [],
                                    "sentence": "The total of purchase order 4004 is as recorded."}), OK)
    out = loop.run(s, MATCH, [], model=FunctionModel(script))
    assert out["kind"] == "answer", out
    assert [s.facts[f"F{i}"]["filters"] for i in range(1, 5)] == [{"PurchaseOrderID": 4004}] * 4, s.facts     # as for a typed 4004
    assert s.facts["F5"]["lookup"] and s.facts["F5"]["filters"] == {"PurchaseOrderID": "4004"}, s.facts["F5"]


def test_a11_a_whole_float_key_is_its_integer_and_4004_5_or_a_typed_text_are_kept():
    from semantic_pipeline_v2.ask_agent import tools
    assert tools._whole({"plan": {"filters": [{"value": 4004.0}, {"value": [1.0, 2.5]}]}, "key_values": [4004.0, "4004.0"]}) == \
        {"plan": {"filters": [{"value": 4004}, {"value": [1, 2.5]}]}, "key_values": [4004, "4004.0"]}
    assert tools._whole(4004.5) == 4004.5 and tools._whole(True) is True


def test_a11_a_key_with_a_fraction_is_still_not_stated(answer_pg):
    s = _po_session(answer_pg)
    got = s.call("query", plan=_po_query("TotalDue", 4004.5))
    assert "was not stated" in got["error"], got


def test_a11_calls_refused_before_they_ran_never_lock_the_tools(answer_pg):
    s = _po_session(answer_pg)
    for column in ("NoSuchA", "NoSuchB", "NoSuchC", "NoSuchD"):
        assert "error" in s.call("query", plan=_po_query(column, 4004))
    got = s.call("query", plan=_po_query("TotalDue", 4004))
    assert "error" not in got and s.facts, got


def test_a11_the_same_refused_call_ends_on_its_fourth_try_with_the_stop_wording(answer_pg):
    from semantic_pipeline_v2.ask_agent import tools
    s = _po_session(answer_pg)
    errors = [s.call("query", plan=_po_query("NoSuch", 4004))["error"] for _ in range(4)]
    assert errors[0] == errors[2] and "calls in a row found nothing new" not in errors[2], errors
    assert errors[3] == tools.REFUSED_AGAIN.format(n=3), errors        # its own sentence (A10/A11 fix round)


def test_a11_four_calls_that_ran_and_found_nothing_new_still_stall(answer_pg):
    from semantic_pipeline_v2.ask_agent import tools
    s = _po_session(answer_pg)
    for words in ("zzqxa", "zzqxb", "zzqxc", "zzqxd"):
        assert "error" not in s.call("find_concepts", words=words)
    assert s.call("find_concepts", words="purchase order")["error"] == tools.STALLED.format(n=4)


# ---------------------------------------------------------------- A10 and A11 fix round (2 December 2026)

def _fin_descriptors(root, live):
    from semantic_pipeline_v2.ask_agent import descriptors
    from semantic_pipeline_v2.core import EmbeddingSpace
    from test_ask_agent_loop import CATALOG
    ws = load_workspace("financial-services")
    return descriptors.load(root, ws, CATALOG["concepts"], EntityKeys(ws),
                            space=EmbeddingSpace("mistral-embed", "provider-alias", 1024, "chunk-retrieval"), live=live)


def test_fr1_an_ask_time_descriptor_build_with_a_stalled_provider_is_bounded_and_not_recorded(tmp_path, monkeypatch):
    from semantic_pipeline_v2 import chunk_index, concept_search as cs
    monkeypatch.setattr(chunk_index.time, "sleep", lambda s: None)
    stalled = _Provider()
    found = _fin_descriptors(tmp_path, chunk_index.MistralEmbedder("", client=stalled))
    assert stalled.calls == [{"timeout_ms": 20000}] * 2, stalled.calls          # the short limit, one repeat
    assert not (tmp_path / "revision.json").exists()                             # not recorded as built
    hits = cs.search_descriptors(found["index"], "customers", ["financial-services"], limit=5, vector=None)["candidates"]
    assert hits                                                                  # the keyword leg answers this request
    working = _Provider(fail=False)
    _fin_descriptors(tmp_path, chunk_index.MistralEmbedder("", client=working))   # the next request tries again
    assert working.calls and all(c == {"timeout_ms": 20000} for c in working.calls)
    assert (tmp_path / "revision.json").exists()


def test_fr1_a_working_embedder_builds_and_stamps_once_as_before(tmp_path):
    from test_ask_agent_loop import Hashed
    first = _fin_descriptors(tmp_path, Hashed())
    assert (tmp_path / "revision.json").exists() and first["index"].table.count_rows()
    assert _fin_descriptors(tmp_path, Hashed()) is first                         # held: no second build


def test_fr2_queries_that_ran_and_failed_still_stall(answer_pg, monkeypatch):
    from semantic_pipeline_v2.ask_agent import tools
    from semantic_pipeline_v2.metric_sql import MetricQueryError
    s = _po_session(answer_pg)

    def broken(*a, **k):
        raise MetricQueryError("the database refused the statement")
    monkeypatch.setattr(ap, "_all_facts", broken)
    for column in ("TotalDue", "SubTotal", "TaxAmt", "Freight"):
        assert s.call("query", plan=_po_query(column, 4004))["error"] == "The data could not be queried with this plan."
    assert s.call("find_concepts", words="purchase order")["error"] == tools.STALLED.format(n=4)


def test_fr4_the_ask_time_switch_is_off_after_a_question_embedding_returns_or_raises():
    from semantic_pipeline_v2 import chunk_index

    class Fixed:
        def embed(self, texts):
            return [[0.1] for _ in texts]

    class Broken:
        def embed(self, texts):
            raise TimeoutError("read timed out")
    ap.query_vector(Fixed(), "a question")
    assert chunk_index.ASK_TIME.get() is False
    with pytest.raises(TimeoutError):
        ap.query_vector(Broken(), "another question")
    assert chunk_index.ASK_TIME.get() is False
