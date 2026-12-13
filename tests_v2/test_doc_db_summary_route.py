"""DS-1, DS-12 to DS-16 and one end-to-end DS-B1 run (B3): the summary route behind the real `/api/ask`. Every model is
scripted; the database is the temporary PostgreSQL of the answer-path tests (V2_PG_BIN). Links are served through the real
`visible_links` (the stored read is replaced); terms are stored in the temporary database; passages come from a replaced
chunk read."""
import json
import logging
from types import SimpleNamespace

import pytest

from semantic_pipeline_v2 import ask_actions, ask_agent, answer_path, doc_db_summary as ds, stated_terms as st, workspace_server
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.chunk_index import ChunkIndex
from semantic_pipeline_v2.evidence_links import EvidenceLinks
import test_workspace
from test_answer_plan import MFG
from test_doc_db_summary import BENCH, CUST, QTY, Chat as PlanChat, link
from test_workspace import running_server

Q = "Which customers did not meet the minimum take in their framework agreements for 2024, and by how much?"
A, B = f"{MFG}:source:MFG-101", f"{MFG}:source:MFG-102"       # real sources of the manufacturing workspace
TITLE_A, TITLE_B = "Customer supply agreement", "Amendment to customer supply agreement MFG-101"
TEXT = {A: "第二条 2024年度最低采购量: 8", B: "第二条 2024年度最低采购量: 10"}
CHUNKS = {A: [{"chunk_id": "ca", "source_id": A, "text": TEXT[A], "order": 0}],
          B: [{"chunk_id": "cb", "source_id": B, "text": TEXT[B], "order": 0}]}
PLAN = {"kind": "doc_data_summary", "document_definitions": [QTY], "measures": {}, "period": "2024", "documents": None}
SUMMARY = {"sentences": [{"text": "Customer 29683 ordered 5 of product 782 against a minimum of 8, short by 3.", "cites": ["R1"]},
                         {"text": "Customer 29683 ordered 10 of product 867 against a minimum of 10, so the minimum was met.", "cites": ["R2"]}]}
SIX = ("route", "understand", "read", "query", "decide", "summary")


class Chat:
    """Plan and summary replies in order; `on_call(kind)` runs first (a clock can move there). A reply that is an exception is raised."""

    def __init__(self, plans=(), summaries=(), on_call=None):
        self.plans, self.summaries, self.on_call, self.calls = list(plans), list(summaries), on_call, []

    def complete(self, system, user):
        kind = "plan" if system == ds.SYSTEM else "summary" if system == ds.SUMMARY_SYSTEM else "other"
        self.calls.append((kind, user))
        if self.on_call:
            self.on_call(kind)
        if kind == "other":
            raise RuntimeError("an unexpected model call")
        reply = (self.plans if kind == "plan" else self.summaries).pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)

    def kinds(self):
        return [k for k, _ in self.calls]


class FakeRun:
    """The database as scripted numbers per product key; no SQL."""
    needs_period = staticmethod(lambda measure, aggregate, keys: True)
    exists = staticmethod(lambda keys: True)

    def __init__(self, by_product):
        self.by_product = by_product

    def __call__(self, measure, aggregate, keys, period, currency=None):
        product = next(k for k in keys if k.startswith("Production_Product"))
        value = self.by_product.get(product)
        return None if value is None else {"value": value, "sql": f"SELECT SUM(q) FROM d WHERE {product}", "unit": "units",
                                           "currency": None, "currency_column": None}


LINKS = [link(1, "8", "782", source_id=A, chunk_id="ca"), link(2, "10", "867", source_id=B, chunk_id="cb")]


def build(monkeypatch, answer_pg, tmp_path, chat, *, principal=None, links=LINKS, dataset=MFG, runner=None, switch="1"):
    prin = principal or {"id": "p", "role": "admin", "datasets": [dataset], "withheld": []}
    got = SimpleNamespace(older=None, calls=[], limits=[], prin=prin)
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: prin)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: prin)
    slow = test_workspace.HTTPConnection
    monkeypatch.setattr(test_workspace, "HTTPConnection", lambda host, port, timeout=5: slow(host, port, timeout=120))
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    for name in ("V2_ASK_FIRST", "V2_ASK_PLAN", "V2_ASK_VERIFY", "V2_ASK_AGENT_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    if switch:
        monkeypatch.setenv("V2_DOC_DB_SUMMARY", switch)
    else:
        monkeypatch.delenv("V2_DOC_DB_SUMMARY", raising=False)
    monkeypatch.setattr(EvidenceLinks, "read", lambda self, d, source_id=None: [k for k in links if source_id in (None, k["source_id"])])
    monkeypatch.setattr(ChunkIndex, "read", lambda self, d, source_id: list(CHUNKS.get(source_id, [])))
    if runner is not None:
        monkeypatch.setattr(ds, "sql_runner", lambda workspace, pg, ek: runner)

    def older(text, workspace, principal, **k):
        got.calls.append("older")
        return dict(got.older)

    def agent(req, principal, writer, dataset, text, history, conversation=None):
        got.calls.append("loop")
        got.limits.append(ask_agent.LIMITS.get())
        return {"status": "refused", "reason": "loop", "refusalReason": "agent", "definitions": [], "facts": [], "citations": [],
                "conclusion": None, "entities": [], "notes": [], "agent": {"usage": {"modelCalls": 1}, "refusal": "timeout"}}
    monkeypatch.setattr(answer_path, "answer", older)
    monkeypatch.setattr(ask_agent, "answer", agent)
    return got


@pytest.fixture
def serve(answer_pg, tmp_path, monkeypatch):
    """serve(chat, **options) -> (call, got): a real server on the temporary database, with the engines recorded."""
    opened = []

    def start(chat, **options):
        got = build(monkeypatch, answer_pg, tmp_path, chat, **options)
        context = running_server(answer_pg, evidence_dir=tmp_path / "evidence", chunk_embedder=None, mapping_embedder=None,
                                 interpreter=SimpleNamespace(chat=chat), catalog_chat=None, iceberg=None)
        opened.append(context)
        return context.__enter__(), got
    yield start
    for context in reversed(opened):
        context.__exit__(None, None, None)


def ask(call, text=Q, dataset=MFG, **extra):
    status, out = call("POST", "/api/ask", {"dataset": dataset, "text": text, "context": {}, **extra})
    assert status == 200, out
    return out


def table(out):
    return out["result"]["docSummary"]["rows"]


# ---------------------------------------------------------------- DS-1: the switch off changes nothing

OLDER = {"status": "answered", "reason": None, "summary": "42 orders.", "conclusion": 42, "definitions": [], "facts": [],
         "citations": [], "entities": [], "notes": []}


def test_ds1_switch_off_the_route_is_never_called_and_the_reply_and_call_count_are_the_older_ones(serve, monkeypatch):
    chat = Chat()
    call, got = serve(chat, switch=None)
    got.older = OLDER
    from semantic_pipeline_v2 import doc_db_route
    monkeypatch.setattr(doc_db_route, "route", lambda *a, **k: pytest.fail("the route ran with the switch off"))
    out = ask(call)
    assert got.calls == ["older"] and chat.calls == [] and out["result"]["conclusion"] == 42
    assert out["result"]["agent"]["usage"] == {"first": "planner", "plannerCalls": 0, "modelCalls": 0}, out["result"]["agent"]
    assert [s["key"] for s in out["trace"]] == ["route", "understand", "plan", "query", "read", "decide"]   # no summary step


def test_ds1_switch_on_a_question_the_gate_does_not_pass_costs_no_call_and_the_reply_is_the_same(serve):
    off_chat, on_chat = Chat(), Chat()
    call, got = serve(off_chat, switch=None)
    got.older = OLDER
    off = ask(call, "How many orders were placed in 2023?")
    call, got = serve(on_chat)
    got.older = OLDER
    on = ask(call, "How many orders were placed in 2023?")
    assert on_chat.calls == [] and got.calls == ["older"]
    assert {k: v for k, v in on["result"].items() if k != "detail"} == {k: v for k, v in off["result"].items() if k != "detail"}
    assert [s["key"] for s in on["trace"]] == [s["key"] for s in off["trace"]]      # M4: no summary step unless the route runs


# ---------------------------------------------------------------- the answer: two rows through the scripted database

def test_two_rows_cited_with_a_summary_and_no_loop(serve):
    chat = Chat([PLAN], [SUMMARY])
    call, got = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    out = ask(call)
    result = out["result"]
    assert got.calls == [] and chat.kinds() == ["plan", "summary"] and result["status"] == "answered", result
    rows = table(out)
    assert [(r["id"], r["stated"], r["recorded"], r["test"], r["result"], r["gap"], r["gapDirection"]) for r in rows] == [
        ("R1", "8", "5", "meets", "not met", "3", "under"), ("R2", "10", "10", "meets", "met", "0", None)]
    assert [r["document"] for r in rows] == [TITLE_A, TITLE_B] and rows[0]["clause"] == TEXT[A] and rows[0]["reviewed"] is False
    assert [c["source"] for c in result["citations"]] == [A, B] and rows[0]["citations"] == [0] and rows[1]["citations"] == [1]
    assert result["docSummary"]["summary"]["sentences"] == SUMMARY["sentences"]
    assert "1 not met" in result["docSummary"]["conclusion"] and result["agent"]["usage"]["modelCalls"] == 2
    assert all(f["label"].startswith("R") and f["detail"]["id"] for f in result["facts"]) or not result["facts"]


# ---------------------------------------------------------------- DS-12: the summary is checked

def test_ds12_a_sentence_with_a_number_its_cites_do_not_hold_is_dropped_and_the_rest_kept(serve):
    bad = {"text": "Customer 29683 ordered 5 of product 782 against 8, a gap of 99.", "cites": ["R1"]}
    chat = Chat([PLAN], [{"sentences": [bad, SUMMARY["sentences"][1]]}])
    call, _ = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    summary = ask(call)["result"]["docSummary"]["summary"]
    assert summary["sentences"] == [SUMMARY["sentences"][1]] and summary["dropped"] == 1


def test_ds12_a_failed_summary_call_keeps_the_table_and_the_code_conclusion_and_says_so(serve):
    chat = Chat([PLAN], [RuntimeError("boom")])
    call, _ = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    result = ask(call)["result"]
    assert result["status"] == "answered" and len(result["docSummary"]["rows"]) == 2
    assert result["docSummary"]["summary"]["available"] is False and "no summary was written" in result["summary"].lower()
    assert result["conclusion"] == result["docSummary"]["conclusion"] and "1 not met" in result["conclusion"]


def test_ds12_rows_that_are_not_ok_reach_the_summary_with_status_and_reason_and_no_figure(serve):
    both = [*LINKS, link(3, "12", "782", source_id=A, chunk_id="ca")]            # a second value for the same row: a conflict
    chat = Chat([PLAN], [{"sentences": [{"text": "The agreements disagree on product 782.", "cites": ["R1"]}]}])
    call, _ = serve(chat, links=both, runner=FakeRun({"Production_Product.ProductID=867": 10}))
    out = ask(call)
    sent = json.loads(chat.calls[1][1])["rows"]
    conflict = next(r for r in sent if "conflict" in r["text"])
    assert "states" not in conflict["text"] and "records" not in conflict["text"] and "status conflict" in conflict["text"]
    assert any(r["status"] == "conflict" and r["recorded"] is None for r in table(out))


# ---------------------------------------------------------------- DS-13: access

def _everything(out, got=None):
    return json.dumps([out["result"], out["trace"]], ensure_ascii=False)


def test_ds13_a_withheld_source_shows_in_no_row_title_value_or_trace_and_the_reply_says_what_it_covers(serve):
    prin = {"id": "p", "role": "restricted", "datasets": [MFG], "withheld": [A]}
    chat = Chat([PLAN], [{"sentences": [{"text": "Customer 29683 ordered 10 of product 867 against a minimum of 10.", "cites": ["R1"]}]}])
    call, got = serve(chat, principal=prin, runner=FakeRun({"Production_Product.ProductID=867": 10}))
    out = ask(call)
    text = _everything(out)
    assert [r["document"] for r in table(out)] == [TITLE_B] and A not in text and TITLE_A not in text and "ca" not in str(out["result"]["citations"])
    assert "782" not in text and "covers only the documents this account may read" in " ".join(out["result"]["notes"])
    assert "ca" not in [c["chunkId"] for c in out["result"]["citations"]] and "最低采购量: 8" not in text


def test_i2_only_withheld_sources_hold_the_definition_the_route_declines_and_todays_path_applies_its_own_rule(serve):
    prin = {"id": "p", "role": "restricted", "datasets": [MFG], "withheld": [A, B]}
    chat = Chat()
    call, got = serve(chat, principal=prin, runner=FakeRun({}))
    got.older = {**OLDER, "status": "refused", "reason": "The source that answers this question is withheld for this account.",
                 "refusalReason": "source withheld"}
    out = ask(call)["result"]
    assert got.calls == ["older"] and chat.calls == [] and out["refusalReason"] == "source withheld"


def test_i2_links_of_sources_the_workspace_does_not_have_trigger_nothing_for_an_admin(serve):
    stray = [link(7, "8", "782", source_id=f"{MFG}:source:not-a-source", chunk_id="cx")]
    chat = Chat()
    call, got = serve(chat, links=stray, runner=FakeRun({}))
    got.older = OLDER
    out = ask(call)
    assert got.calls == ["older"] and chat.calls == [] and out["result"]["conclusion"] == 42


def test_m7_every_document_withheld_but_one_that_holds_another_definition_the_plan_never_sees_a_withheld_title_or_value(serve):
    other = f"{MFG}:source:MFG-103"
    price = link(5, "99", "782", source_id=other, chunk_id="cz", definition_id="Sales_SalesOrderDetail.UnitPrice")
    CHUNKS[other] = [{"chunk_id": "cz", "source_id": other, "text": "Unit price 99", "order": 0}]
    prin = {"id": "p", "role": "restricted", "datasets": [MFG], "withheld": [A, B]}
    chat = Chat([PLAN, PLAN])                                  # names OrderQty, which no readable document states: invalid twice
    call, got = serve(chat, principal=prin, links=[*LINKS, price], runner=FakeRun({}))
    got.older = OLDER
    ask(call)
    CHUNKS.pop(other)
    seen = " ".join(user for _, user in chat.calls)
    assert chat.kinds() == ["plan", "plan"] and got.calls == ["older"]
    for secret in (A, B, TITLE_A, TITLE_B, TEXT[A], TEXT[B], "采购量: 8", "采购量: 10"):
        assert secret not in seen, secret
    assert "UnitPrice" in seen


def test_m7_the_plan_prompt_and_the_summary_input_hold_no_withheld_title_or_value(serve):
    prin = {"id": "p", "role": "restricted", "datasets": [MFG], "withheld": [A]}
    chat = Chat([PLAN], [{"sentences": [{"text": "Customer 29683 ordered 10 of product 867 against a minimum of 10.", "cites": ["R1"]}]}])
    call, _ = serve(chat, principal=prin, runner=FakeRun({"Production_Product.ProductID=867": 10}))
    ask(call)
    seen = " ".join(user for _, user in chat.calls)
    assert chat.kinds() == ["plan", "summary"]
    for secret in (A, TITLE_A, TEXT[A], "采购量: 8"):
        assert secret not in seen, secret


# ---------------------------------------------------------------- DS-14: masking at the response boundary

def test_ds14_a_card_account_number_is_masked_in_rows_summary_and_trace(serve):
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    fin = "financial-services"
    workspace = load_workspace(fin)
    from semantic_pipeline_v2 import identifier_mask
    table, column = next((t, c) for kind, t, c in identifier_mask.columns(workspace) if kind == "account")
    number = next(str(v) for v in EntityKeys(workspace).values(table, column) if len(str(v)) > 8)
    source = next(s["id"] for s in workspace["sources"] if s.get("kind") != "structured-model")
    text = f"Card account {number} shall have at least 2 transactions in 2026"
    CHUNKS[source] = [{"chunk_id": "cf", "source_id": source, "text": text, "order": 0}]
    fdef = f"{table}.{column}"
    links = [{**link(9, "2", "782", source_id=source, chunk_id="cf", definition_id=fdef, span={"text": text}, period="2026"),
              "entity_keys": [{"key": f"{table}.{column}={number}", "how": "stated"}]}]
    plan = {**PLAN, "document_definitions": [fdef], "period": "2026"}
    chat = Chat([plan], [{"sentences": [{"text": f"Card account {number} has the stated minimum of 2.", "cites": ["R1"]}]}])
    prin = {"id": "p", "role": "restricted", "datasets": [fin], "withheld": []}

    class Run(FakeRun):
        def __call__(self, measure, aggregate, keys, period, currency=None):
            return {"value": 1, "sql": f"SELECT 1 FROM t WHERE acc = '{number}'", "unit": "", "currency": None, "currency_column": None}
    call, _ = serve(chat, principal=prin, links=links, dataset=fin, runner=Run({}))
    out = ask(call, "Which card accounts did not meet the minimum in the agreements for 2026?", dataset=fin)
    assert out["result"]["status"] == "answered", out["result"]
    assert number not in _everything(out) and "••••" in _everything(out)
    CHUNKS.pop(source)


# ---------------------------------------------------------------- DS-15: time

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_ds15_a_route_that_declines_leaves_the_older_path_and_the_loop_the_time_left(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = Chat([{"kind": "other"}], on_call=lambda kind: setattr(clock, "now", clock.now + 12))
    call, got = serve(chat, runner=FakeRun({}))
    got.older = {**OLDER, "status": "clarify", "reason": "Which one?", "summary": "Which one?"}
    out = ask(call)
    assert got.calls == ["older", "loop"] and chat.kinds() == ["plan"]
    assert got.limits[0]["seconds"] == pytest.approx(loop.budget()[1] - 12)
    usage = out["result"]["agent"]["usage"]
    assert usage["summaryRouteCalls"] == 1 and usage["plannerCalls"] == 0 and usage["modelCalls"] == 1 + usage["loopCalls"]


def test_ds15_a_plan_that_arrives_after_60_seconds_declines_too(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = Chat([PLAN], on_call=lambda kind: setattr(clock, "now", clock.now + 61))
    call, got = serve(chat, runner=FakeRun({}))
    got.older = {**OLDER, "status": "clarify", "reason": "Which one?", "summary": "Which one?"}
    ask(call)
    assert got.calls == ["older", "loop"] and chat.kinds() == ["plan"]


def test_ds15_a_route_that_answers_runs_neither_the_older_path_nor_the_loop_and_uses_two_calls(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = Chat([PLAN], [SUMMARY], on_call=lambda kind: setattr(clock, "now", clock.now + 12))
    call, got = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    out = ask(call)
    assert got.calls == [] and chat.kinds() == ["plan", "summary"] and out["result"]["docSummary"]["summary"]["available"]


def test_ds15_a_summary_that_would_start_after_the_limit_is_skipped_and_the_table_stands(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = Chat([PLAN], [SUMMARY], on_call=lambda kind: setattr(clock, "now", clock.now + 59.5 if kind == "plan" else 0))
    runner = FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10})

    class Slow(FakeRun):
        def __call__(self, *a, **k):
            clock.now += 0.4
            return runner(*a, **k)
    call, got = serve(chat, runner=Slow({}))
    out = ask(call)
    assert chat.kinds() == ["plan"] and out["result"]["status"] == "answered" and not out["result"]["docSummary"]["summary"]["available"]
    assert "time" in out["result"]["docSummary"]["summary"]["reason"]


# ---------------------------------------------------------------- DS-16: the trace

def test_ds16_the_trace_has_the_six_stages_and_each_rows_links_and_sql(serve):
    chat = Chat([PLAN], [SUMMARY])
    call, _ = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    out = ask(call)
    steps = {s["key"]: s for s in out["trace"]}
    assert all(steps[k]["state"] == "done" for k in SIX), [(s["key"], s["state"]) for s in out["trace"]]
    rows = table(out)
    assert [r["detail"]["links"] for r in rows] == [[1], [2]] and [r["detail"]["terms"] for r in rows] == [[], []]
    assert all(r["detail"]["sql"] and "SELECT" in r["detail"]["sql"][0] for r in rows)
    assert [r["id"] for r in steps["read"]["detail"]["rows"]] == ["R1", "R2"] and steps["read"]["detail"]["rows"][0]["links"] == [1]
    assert steps["query"]["detail"]["rows"][0]["sql"] and steps["understand"]["detail"]["modelCalls"] == 1 and steps["summary"]["detail"]["modelCalls"] == 1


# ---------------------------------------------------------------- DS-B1 end to end on the temporary database

@pytest.fixture
def stored_terms(answer_pg):
    """The two minimum-take terms of MFG-ZH-04 as the stored reader returns them; removed afterwards."""
    st.ensure(answer_pg)
    base = {"source_revision": "r" * 64, "about": QTY, "bound": "at_least", "aggregate": "sum", "unit": "units", "period": "2024",
            "period_parsed": {"from": "2024-01-01", "to": "2024-12-31"}, "entity": "", "entity_status": "inherited",
            "record_role": "in_force", "status": "proposed", "condition": ""}

    def keys(product):
        return {"Sales_Customer": {"key": CUST}, "Production_Product": {"key": f"Production_Product.ProductID={product}"}}
    st.save_document(answer_pg, MFG, A, [{**base, "chunk_id": chunk, "span": {"start": 0, "end": 1}, "value": value,
                                          "passage_sha256": "s" + chunk, "entity_keys": keys(product)}
                                         for chunk, value, product in (("ca", "8", "782"), ("ca2", "10", "867"))])
    yield
    answer_pg.sql("DROP TABLE IF EXISTS v2_stated_terms;")


def test_ds_b1_end_to_end_two_rows_5_vs_8_short_3_and_10_vs_10_met(serve, stored_terms, monkeypatch):
    monkeypatch.setitem(CHUNKS, A, [{"chunk_id": "ca", "source_id": A, "text": TEXT[A], "order": 0},
                                     {"chunk_id": "ca2", "source_id": A, "text": TEXT[B], "order": 1}])
    chat = Chat([PLAN], [SUMMARY])
    call, got = serve(chat, links=[])
    out = ask(call)
    result, expect = out["result"], next(q for q in BENCH["questions"] if q["id"] == "DS-B1")["rows"]
    assert result["status"] == "answered" and got.calls == [] and chat.kinds() == ["plan", "summary"], result
    rows = table(out)
    assert [(r["stated"], r["recorded"], r["result"], r["gap"]) for r in rows] == [(e["stated"], e["recorded"], e["result"], e["gap"]) for e in expect]
    assert all(r["citations"] and r["detail"]["terms"] and r["detail"]["sql"] for r in rows)
    assert result["docSummary"]["summary"]["sentences"] == SUMMARY["sentences"]
    assert "customerid = '29683'" in rows[0]["detail"]["sql"][0] and all(f["detail"]["id"] for f in result["facts"])


# ---------------------------------------------------------------- I1: a withheld data source

def test_i1_a_query_on_a_withheld_data_source_is_a_refusal_with_nothing_from_it(serve):
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    fin = "financial-services"
    workspace = load_workspace(fin)
    customer = EntityKeys(workspace).rows("CASA_Txn")[0]["TransactionID"]
    source = next(s["id"] for s in workspace["sources"] if s["kind"] not in ("structured-model", "workbook"))
    text = "The risk rating is stated in this clause."
    CHUNKS[source] = [{"chunk_id": "cn", "source_id": source, "text": text, "order": 0}]
    definition = "CASA_Txn.Amount"
    links = [{**link(8, "100", "782", source_id=source, chunk_id="cn", definition_id=definition, span={"text": text}, period=""),
              "entity_keys": [{"key": f"CASA_Txn.TransactionID={customer}", "how": "stated"}]}]
    chat = Chat([{**PLAN, "document_definitions": [definition], "period": None}], [])
    prin = {"id": "p", "role": "admin", "datasets": [fin], "withheld": [f"{fin}:source:workbook"]}
    call, got = serve(chat, principal=prin, links=links, dataset=fin)
    out = ask(call, "Which customers in the agreements have a recorded risk rating?", dataset=fin)
    CHUNKS.pop(source)
    result = out["result"]
    assert result["status"] == "refused" and result["refusalReason"] == answer_path.SOURCE_WITHHELD and got.calls == [], [(r["status"], r["result"], r["reason"]) for r in result["docSummary"]["rows"]]
    assert chat.kinds() == ["plan"] and str(customer) not in json.dumps([result, out["trace"]], ensure_ascii=False)


def test_i1_names_of_a_table_in_a_withheld_source_are_never_read():
    from semantic_pipeline_v2 import doc_db_route

    class Keys:
        def row(self, table, column, value):
            return {"Name": "First Department Stores"}
    open_ws = {"sources": [{"id": "w", "kind": "workbook", "access": "allowed", "structuredImport": {"tables": [{"name": "Sales_Store"}]}}]}
    shut_ws = {"sources": [{"id": "w", "kind": "workbook", "access": "withheld"}]}
    key = ["Sales_Store.BusinessEntityID=555"]
    assert "First Department Stores" in doc_db_route._entity(Keys(), key, open_ws)
    assert doc_db_route._entity(Keys(), key, shut_ws) == "Sales_Store.BusinessEntityID=555"


# ---------------------------------------------------------------- I3: the measures list

def test_i3_the_plan_sees_a_bounded_list_of_measures_and_a_ratio_from_it_is_accepted(answer_pg):
    from semantic_pipeline_v2.metric_sql import _list_metric_defs
    from test_doc_db_summary_query import DEN, NUM, RATIO
    defs = _list_metric_defs(answer_pg, "manufacturing")
    listed = ds.measure_list(defs, {NUM})
    assert NUM in listed and DEN in listed and len(listed) <= 80 and all(isinstance(v, str) for v in listed.values())
    offer = [{"id": NUM, "count": 1, "example": "limit"}]
    plan = {**PLAN, "document_definitions": [NUM], "measures": {NUM: RATIO}}
    chat = PlanChat(plan)
    assert ds.plan(chat, "q", offer, listed)["measures"] == {NUM: RATIO}
    prompt = chat.seen[0][1]
    assert NUM in prompt and DEN in prompt and "Measures" in prompt
    typo = {**plan, "measures": {NUM: {"numerator": "Purchasing_PurchaseOrderDetail.RejectQt", "denominator": DEN}}}
    chat = PlanChat(typo, plan)
    assert ds.plan(chat, "q", offer, listed)["measures"] == {NUM: RATIO}
    assert NUM in chat.seen[1][1]                    # the repair names valid ids near the bad one


# ---------------------------------------------------------------- I4: a decline leaves a clean trace and its own count

def test_i4_a_decline_after_the_plan_leaves_no_route_plan_rows_or_sql_and_counts_its_calls_apart(serve, monkeypatch):
    chat = Chat([PLAN])
    call, got = serve(chat, runner=FakeRun({}))
    monkeypatch.setattr(ds, "sql_runner", lambda *a: (_ for _ in ()).throw(KeyError("boom")))      # after plan and read
    got.older = OLDER
    out = ask(call)
    steps = {s["key"]: s for s in out["trace"]}
    assert got.calls == ["older"] and chat.kinds() == ["plan"]
    for step in steps.values():
        assert not {"plan", "rows"} & set(step["detail"]), step
    assert steps["route"]["detail"]["summaryRoute"]["modelCalls"] == 1 and "summary" not in steps       # M4 on a decline
    assert out["result"]["agent"]["usage"] == {"first": "planner", "plannerCalls": 0, "summaryRouteCalls": 1, "modelCalls": 1}


def test_m3_an_unexpected_error_is_logged_and_the_trace_has_the_type_only(serve, monkeypatch, caplog):
    chat = Chat([PLAN])
    call, got = serve(chat, runner=FakeRun({}))
    monkeypatch.setattr(ds, "sql_runner", lambda *a: (_ for _ in ()).throw(KeyError("secret-detail")))
    got.older = OLDER
    with caplog.at_level(logging.ERROR):
        out = ask(call)
    assert any("secret-detail" in r.getMessage() or (r.exc_info and "secret-detail" in str(r.exc_info[1])) for r in caplog.records)
    assert "secret-detail" not in json.dumps(out["trace"]) and "KeyError" in json.dumps(out["trace"])


# ---------------------------------------------------------------- I5: the remaining seconds go to the model call

class TimedChat(Chat):
    def __init__(self, *a, clock=None, **k):
        super().__init__(*a, **k)
        self.clock, self.timeouts = clock, []

    def complete(self, system, user, timeout=None):
        self.timeouts.append(timeout)
        return super().complete(system, user)


def test_i5_each_model_call_gets_the_seconds_left_and_at_least_five(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = TimedChat([PLAN], [SUMMARY], on_call=lambda kind: setattr(clock, "now", clock.now + (20 if kind == "plan" else 0)))
    runner = FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10})

    class Slow(FakeRun):
        def __call__(self, *a, **k):
            clock.now += 19
            return runner(*a, **k)
    call, _ = serve(chat, runner=Slow({}))
    ask(call)
    assert chat.timeouts[0] == pytest.approx(60) and chat.timeouts[1] == 5        # 60-20-38 leaves 2: the minimum of 5


def test_i5_the_provider_client_takes_a_timeout_and_keeps_its_default():
    from semantic_pipeline_v2.interpreter import MistralChat
    from test_answer_plan3 import _Opener
    opener = _Opener('{"a": 1}')
    chat = MistralChat("fixture-token", opener=opener)
    chat.complete("s", "u", timeout=7)
    chat.complete("s", "u")
    assert [t for _, t in opener.sent] == [7, 40]


def test_i5_a_late_summary_call_says_time_not_failure():
    class Late(TimeoutError):
        pass

    class C:
        def complete(self, system, user):
            raise Late
    row = {"id": "R1", "entity": "k", "period": "2024", "document": "d", "status": "ok", "result": "met", "test": "meets", "stated": "8",
           "unit": "", "recorded": "8", "gap": "0", "gapUnit": "", "gapDirection": None, "reviewed": False, "reason": "", "amendedFrom": []}
    out = ds.summarize(C(), "q", [row], [], "en")
    assert not out["available"] and "time" in out["reason"] and "failed" not in out["reason"]


# ---------------------------------------------------------------- I6: the summary cannot flip a verdict

def _verdict_case(serve, sentences, links=LINKS, run=None):
    chat = Chat([PLAN], [{"sentences": sentences}])
    call, _ = serve(chat, links=links, runner=run or FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    return ask(call)["result"]["docSummary"]["summary"]


def test_i6_a_flipped_verdict_a_wrong_gap_and_a_key_used_as_a_quantity_are_dropped_and_a_right_sentence_stays(serve):
    right = {"text": "Customer 29683 ordered 5 of product 782 against a minimum of 8, short by 3.", "cites": ["R1"]}
    flipped = {"text": "Customer 29683 met the minimum of 8 for product 782.", "cites": ["R1"]}
    wrong_gap = {"text": "Customer 29683 ordered 5 of product 782, short by 8.", "cites": ["R1"]}
    zh = {"text": "客户 29683 的产品 782 达标。", "cites": ["R1"]}
    summary = _verdict_case(serve, [right, flipped, wrong_gap, zh])
    assert summary["sentences"] == [right] and summary["dropped"] == 3


def test_i6_a_sentence_citing_a_row_without_figures_may_name_its_keys_only_as_keys(serve):
    both = [*LINKS, link(3, "12", "782", source_id=A, chunk_id="ca")]
    quantity = {"text": "Product 782 shows 29683 units in conflict.", "cites": ["R1"]}
    keys = {"text": "The agreements give conflicting minimums for product 782 of customer 29683.", "cites": ["R1"]}
    summary = _verdict_case(serve, [quantity, keys], links=both, run=FakeRun({"Production_Product.ProductID=867": 10}))
    assert summary["sentences"] == [keys] and summary["dropped"] == 1


# ---------------------------------------------------------------- M2: more than 50 queries, then a narrowed re-ask

def test_m2_over_the_limit_asks_with_titles_and_a_narrowed_question_is_answered(serve):
    many = [link(100 + n, "8", str(1000 + n), source_id=A if n < 30 else B, chunk_id="ca" if n < 30 else "cb") for n in range(51)]
    chat = Chat([PLAN], [PLAN, SUMMARY][:0] + [])
    call, got = serve(chat, links=many, runner=FakeRun({f"Production_Product.ProductID={1000 + n}": 5 for n in range(51)}))
    out = ask(call)["result"]
    assert out["status"] == "clarify" and [h["label"] for h in out["hints"]] == [TITLE_A, TITLE_B] and A not in json.dumps(out), out
    narrow = {**PLAN, "documents": TITLE_B}
    chat.plans.append(narrow)
    chat.summaries.append({"sentences": [{"text": "Customer 29683 ordered 5 of product 1030 against a minimum of 8, short by 3.", "cites": ["R1"]}]})
    out = ask(call, out["hints"][1]["text"])["result"]
    assert out["status"] == "answered" and out["docSummary"]["total"] == 21 and out["docSummary"]["shown"] == 20 and out["docSummary"]["more"] == 1


# ---------------------------------------------------------------- M6: the coverage check stops with the clock

def test_m6_the_coverage_check_stops_when_the_time_is_used_up_and_says_so(serve, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ask_actions, "_clock", clock)
    chat = Chat([PLAN], [SUMMARY])
    call, _ = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    other = f"{MFG}:source:MFG-103"

    def read(self, d, source_id):
        if source_id not in (A, B):
            clock.now += 70
        return list(CHUNKS.get(source_id, []))
    monkeypatch.setattr(ChunkIndex, "read", read)
    out = ask(call)["result"]
    assert out["status"] == "answered" and out["docSummary"]["coverageComplete"] is False and out["docSummary"]["summary"]["available"] is False


def test_i6_a_sentence_citing_only_a_passage_cannot_give_a_verdict(serve):
    """A passage holds the stated term, never the result: a verdict or gap word on a passage-only sentence is dropped."""
    verdict = {"text": "第二条 2024年度最低采购量 8 已达标。", "cites": ["P1"]}
    fact = {"text": "第二条 2024年度最低采购量: 8", "cites": ["P1"]}
    summary = _verdict_case(serve, [verdict, fact])
    assert summary["sentences"] == [fact] and summary["dropped"] == 1, summary


# ---------------------------------------------------------------- F1: the plan's document words must name a title

def test_f1_pick_matches_a_title_by_all_its_long_words_or_by_containing_it_and_otherwise_nothing():
    from semantic_pipeline_v2 import doc_db_route
    titles = ["Customer framework purchase agreement", "Quality and acceptance agreement"]
    pick = lambda text: doc_db_route._pick(titles, text, str)      # noqa: E731
    assert pick("framework agreement") == [titles[0]] and pick("framework purchase agreement") == [titles[0]]
    assert pick("Customer framework purchase agreement") == [titles[0]] and pick("see the quality and acceptance agreement here") == [titles[1]]
    assert pick("Blue Lake Cycle Trading framework agreement") == [] and pick("") == titles and pick(None) == titles
    assert pick("an of framework agreement") == [titles[0]]            # words of fewer than 3 characters are not compared
    assert pick("the framework and the agreement for the purchase") == [titles[0]]      # stop words are not compared
    assert pick("custom framework agreement") == [] and pick("purchas agreement") == []   # a Latin word must be a whole word of the title


def test_f1_a_plan_whose_documents_match_no_title_declines_and_today_path_runs(serve):
    chat = Chat([{**PLAN, "documents": "Blue Lake Cycle Trading framework agreement"}])
    call, got = serve(chat, runner=FakeRun({"Production_Product.ProductID=782": 5, "Production_Product.ProductID=867": 10}))
    got.older = OLDER
    out = ask(call)["result"]
    assert got.calls == ["older"] and "docSummary" not in out and chat.kinds() == ["plan"]
