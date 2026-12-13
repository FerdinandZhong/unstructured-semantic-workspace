"""Ask as one loop, batch 1 (docs/plans/2026-12-11-v2-ask-one-loop.md, acceptance A-1 to A-8). Fake models only.
Batch 1 builds the switch V2_ASK_LOOP=1, the L5 code checks and the skills. A-6 and A-7 test tools that batch 2 builds:
they are marked xfail(strict) so they must fail until then."""
import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from semantic_pipeline_v2 import ask_actions, ask_agent, doc_db_route
from semantic_pipeline_v2.ask_agent import loop
# fixtures and helpers of the loop tests: `served` runs a workspace server, `session` a Session over the demo data
from test_ask_agent_loop import (CUSTOMERS, FIN, MFG, OK, SEGMENT, Script, _answered, _loop_only, served,  # noqa: F401
                                 session, understood)

Q = "How many customers in segment Private on the latest date?"
SKILLS = ("answer-from-data", "compare-document-with-record", "ask-back-with-choices", "cite-or-refuse")


@pytest.fixture
def one_loop(monkeypatch):
    monkeypatch.setenv("V2_ASK_LOOP", "1")


def answer_of(value, sentence=None, **more):
    return ("answer", {"value_from": "F1", "value": "ok", "sentence": sentence or f"{value} customers.", "facts": ["F1"], "citations": [],
                       "assumed": [], **more})


# ---------------------------------------------------------------- A-1: switch off, nothing changes

def test_a1_with_the_switch_off_a_number_in_not_found_is_not_checked_and_no_skill_tool_exists(answer_pg, monkeypatch):
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    s, plan_, value = _answered(answer_pg)
    tools = []
    steps = Script(understood(), answer_of(value, not_found=["no passage states 99 hours"]), OK)

    def model(messages, info):
        tools.append({t.name for t in info.function_tools})
        return steps(messages, info)
    out = loop.run(s, Q, [], model=FunctionModel(model))
    assert out["kind"] == "answer", out         # today's behaviour: only the sentence is checked
    assert not any("read_skill" in t for t in tools), tools


# ---------------------------------------------------------------- A-2: with the switch on only the loop runs

def test_a2_with_the_switch_on_the_loop_alone_answers_and_no_other_path_runs(served, monkeypatch):
    call, chat = served
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    monkeypatch.delenv("V2_ASK_AGENT", raising=False)          # the loop switch does not need the older agent switch
    monkeypatch.setenv("V2_ASK_ROUTE", "one")                  # the router and the summary route are on ...
    monkeypatch.setenv("V2_DOC_DB_SUMMARY", "1")

    def never(*a, **k):
        pytest.fail("a path other than the loop ran")
    monkeypatch.setattr(ask_actions, "_answer", never)
    monkeypatch.setattr(ask_actions, "_one_path", never)
    monkeypatch.setattr(doc_db_route, "route", never)
    seen = {}

    def fake(req, principal, writer, dataset, text, history, conversation=None):
        seen["text"] = text
        return {"status": "clarify", "reason": "Which one?", "summary": "Which one?", "conclusion": None, "facts": [],
                "citations": [], "definitions": [], "entities": [], "notes": [], "hints": [{"label": "A", "text": "A?"}],
                "hintKind": "choice"}
    monkeypatch.setattr(ask_agent, "answer", fake)
    got, out = call("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {}})
    assert got == 200 and seen["text"] == "How many orders were placed in 2023?", out
    assert not chat.calls, "the older interpreter was called"


# ---------------------------------------------------------------- A-3: numbers come from tool results

def test_a3_a_number_in_the_sentence_no_tool_returned_is_sent_back_and_never_shown(answer_pg, one_loop):
    s, plan_, value = _answered(answer_pg)
    bad = answer_of(value, sentence=f"{value} customers, up from 4711 last year.")
    script = Script(bad, answer_of(value))
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and "4711" not in json.dumps(out), out
    assert "4711" in str(script.seen[1][-1]), script.seen[1][-1]          # the retry names the number
    assert any("4711" in r for r in s.rejected), s.rejected


@pytest.mark.parametrize("field", ["not_found", "assumed"])
def test_a3_a_number_in_any_other_text_of_the_answer_is_checked_too(answer_pg, one_loop, field):
    s, plan_, value = _answered(answer_pg)
    bad = answer_of(value, **{field: ["a figure of 99 hours"]})
    out = loop.run(s, Q, [], model=FunctionModel(Script(bad, bad, bad)))
    assert out["kind"] != "answer" and "99" not in json.dumps(out), out
    assert any("99" in r for r in s.rejected), s.rejected


def test_a3_a_number_the_person_typed_is_allowed_and_a_derived_one_is_not(answer_pg, one_loop):
    s = session(answer_pg, "How many customers were there in 2023?")
    s.facts["F1"] = {"value": 7, "id": "F1"}
    s.outputs.append(json.dumps({"id": "F1", "value": 7}))
    ok = loop.Answer(value_from="F1", value="ok", sentence="In 2023 there were 7 customers.", facts=["F1"])
    assert loop.check_answer(s, ok) == 7
    derived = loop.Answer(value_from="F1", value="ok", sentence="In 2023 there were 7 customers, 14 in two years.", facts=["F1"])
    with pytest.raises(loop.ModelRetry, match="14"):
        loop.check_answer(s, derived)


# ---------------------------------------------------------------- A-4: citations come from this run, word for word

def test_a4_a_citation_of_a_passage_never_retrieved_or_a_quote_not_in_it_is_sent_back(answer_pg, one_loop):
    s, plan_, value = _answered(answer_pg)
    found = s.call("search_passages", words="service level pilot")
    pid = next(p["id"] for p in found["passages"] if p["source"] == "open-memo")
    unknown = answer_of(value, citations=[{"passage_id": "P9", "quote": "The service level for the pilot is 48 hours"}])
    altered = answer_of(value, citations=[{"passage_id": pid, "quote": "The service level for the pilot is 72 hours"}])
    good = answer_of(value, citations=[{"passage_id": pid, "quote": "The service level for the pilot is 48 hours"}])
    script = Script(unknown, altered, good)
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and [c["source"] for c in out["citations"]] == ["open-memo"], out
    assert len(s.rejected) == 2 and all("word for word" in r for r in s.rejected), s.rejected
    assert "72 hours" not in json.dumps(out) and "P9" not in json.dumps(out), out


def test_a4_a_quote_that_is_not_in_the_passage_never_stands_alone(answer_pg, one_loop):
    s, plan_, value = _answered(answer_pg)
    found = s.call("search_passages", words="service level pilot")
    pid = next(p["id"] for p in found["passages"] if p["source"] == "open-memo")
    bad = answer_of(value, citations=[{"passage_id": pid, "quote": "a quote nobody wrote"}])
    out = loop.run(s, Q, [], model=FunctionModel(Script(bad, bad, bad)))
    assert out["kind"] != "answer" and "nobody wrote" not in json.dumps(out), out


# ---------------------------------------------------------------- A-5: a clarification carries real choices

GOLD = "Gold"
SILVER = "Silver"
QC = "Report on Gold or Silver customers"


def clarify(*choices):
    return ("clarify", {"question": "Which one?", "about": "other",
                        "choices": [{"label": c, "value": c, "reply": f"Report on {c} customers"} for c in choices]})


def test_a5_one_choice_is_no_choice_and_two_real_choices_stand(answer_pg, one_loop):
    s = session(answer_pg, QC)
    script = Script(clarify(GOLD), clarify(GOLD, SILVER))
    out = loop.run(s, QC, [], model=FunctionModel(script))
    assert out["kind"] == "clarify" and [c["label"] for c in out["choices"]] == [GOLD, SILVER], out
    assert len(s.rejected) == 1 and "two" in s.rejected[0].lower(), s.rejected


def test_a5_one_choice_every_time_ends_without_a_clarification(answer_pg, one_loop):
    s = session(answer_pg, QC)
    out = loop.run(s, QC, [], model=FunctionModel(Script(clarify(GOLD), clarify(GOLD), clarify(GOLD))))
    assert out["kind"] != "clarify", out


def test_a5_two_choices_where_masking_leaves_one_are_sent_back(answer_pg, one_loop):
    s = session(answer_pg, QC)
    s.masked = lambda text: text.replace(SILVER, "[masked]")
    script = Script(clarify(GOLD, SILVER), clarify(GOLD, "Platinum"))
    out = loop.run(s, QC, [], model=FunctionModel(script))
    assert s.rejected, "the masked choice was not sent back"
    assert out["kind"] == "clarify" and SILVER not in json.dumps(out["choices"]), out
    assert [c["label"] for c in out["choices"]] == [GOLD, "Platinum"], out


def test_a5_a_clarification_with_one_choice_stands_with_the_switch_off(answer_pg, monkeypatch):
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    s = session(answer_pg, QC)
    out = loop.run(s, QC, [], model=FunctionModel(Script(understood(), clarify(GOLD))))
    assert out["kind"] == "clarify", out


# ---------------------------------------------------------------- A-5b (L5): a refusal names no withheld source

def refuse(reason):
    return ("refuse", {"reason": reason})


def test_a5b_a_refusal_that_names_a_withheld_source_is_sent_back(answer_pg, one_loop):
    s = session(answer_pg, "What is the service level of the pilot?", withheld=["closed-memo"])
    script = Script(refuse("The closed-memo holds the answer but you may not read it."),
                    refuse("The source that answers this question is withheld for this account."))
    out = loop.run(s, "What is the service level of the pilot?", [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and "closed-memo" not in json.dumps(out), out
    assert any("withheld" in r for r in s.rejected), s.rejected


# ---------------------------------------------------------------- A-6 (batch 2): access inside each tool

import test_ask_access as acc                                                    # noqa: E402
from semantic_pipeline_v2.ask_agent.tools import Session                         # noqa: E402
from semantic_pipeline_v2.evidence_links import EntityKeys                      # noqa: E402

LOAN = "Loan_Txn.Amount"
KEY = "Customers.CustomerID=C1"


def with_links(pg, who, links=(), terms=None, runner=None, question="Is the stated price the recorded price?", memo="Memo."):
    """A session over the finance model with the given visible links, stored terms and a scripted database runner."""
    whole, view = acc.views(["closed-memo", "open-memo"])
    s = Session(question, view if who is acc.RESTRICTED else whole, who, database=pg, chunks=acc.Index({"closed-memo": memo, "open-memo": memo}),
                links=lambda: list(links), entity_keys=EntityKeys(whole))
    s.stated_terms, s.runner = list(terms or []), runner
    return s


def link(i, value, text=None, **kw):
    base = {"link_id": i, "source_id": "closed-memo", "chunk_id": f"c{i}", "relation": "states_value_of", "definition_id": LOAN,
            "stated_value": value, "unit": "USD per kg", "period": "2025", "status": "proposed", "record_role": None, "notes": {},
            "entity_keys": [{"key": KEY, "how": "stated"}], "span": {"text": text or f"The unit price is {value} USD per kg"}}
    return {**base, **kw}


class Runner:
    """A scripted database: the recorded value, its unit and currency; records every call."""

    def __init__(self, value="44.6", unit="USD per kg", currency="USD", exists=True):
        self.value, self.unit, self.currency, self.calls, self.known = value, unit, currency, [], exists

    def needs_period(self, measure, aggregate, keys):
        return True

    def exists(self, keys):
        return self.known

    def __call__(self, measure, aggregate, keys, period, currency=None):
        self.calls.append((measure, aggregate, tuple(keys), period))
        return {"value": self.value, "sql": "SELECT 1", "unit": self.unit, "currency": self.currency, "currency_column": None,
                "mismatch": None, "currencies": None}


def test_a6_the_model_tools_of_one_loop_exist_only_with_the_switch(answer_pg, monkeypatch):
    names = {"search_model", "query_metrics", "run_sql", "search_passages", "compare_stated_to_record", "list_choices",
             "values_of", "compare", "lookup", "read_skill"}
    for on in (True, False):
        (monkeypatch.setenv("V2_ASK_LOOP", "1") if on else monkeypatch.delenv("V2_ASK_LOOP", raising=False))
        seen = {}
        loop.run(session(answer_pg, Q), Q, [], model=FunctionModel(_Probe(seen, on)))
        have = seen["tools"]
        assert (names - {"lookup"} <= have) is on, have
        assert on or not have & {"search_model", "query_metrics", "run_sql", "compare_stated_to_record", "list_choices"}, have


def test_a6_each_tool_returns_no_withheld_value_name_or_count_to_a_restricted_reader(answer_pg):
    s = with_links(answer_pg, acc.RESTRICTED, [link(1, "47.35")], runner=Runner())
    calls = [("find_concepts", {"words": "customer segment"}),
             ("values_of", {"field": acc.SEGMENT}),
             ("query", {"plan": {"measure": acc.CUSTOMERS, "time": "2026-11-06"}}),
             ("search_passages", {"words": "memo"}),
             ("list_choices", {"kind": "value", "field": acc.SEGMENT}),
             ("list_choices", {"kind": "measure", "words": "customer segment"}),
             ("list_choices", {"kind": "document", "words": "memo"}),
             ("compare_stated_to_record", {"definition": LOAN})]
    for tool, args in calls:
        out = s.call(tool, **args)
        assert "failed (" not in json.dumps(out), (tool, out)                      # the tool exists
        assert not acc.shown(out), (tool, out)
        assert "47.35" not in json.dumps(out) and "closed-memo" not in json.dumps(out), (tool, out)
        assert "financial-services:source:workbook" not in json.dumps(out), (tool, out)


def test_a6_compare_stated_to_record_drops_a_withheld_document_when_the_table_is_readable(answer_pg):
    reader = {**acc.ADMIN, "id": "d", "role": "viewer", "withheld": ["closed-memo"]}
    s = with_links(answer_pg, reader, [link(1, "47.35"), link(2, "45.10", source_id="open-memo")], runner=Runner())
    text = json.dumps(s.call("compare_stated_to_record", definition=LOAN))
    assert "45.10" in text, text                                                   # the readable document still answers
    assert "47.35" not in text and "closed-memo" not in text, text


# ---------------------------------------------------------------- A-7 (batch 2): stated value against the record

def compare(pg, links, runner=None, terms=None, **args):
    s = with_links(pg, acc.ADMIN, links, terms, runner or Runner())
    return s, s.call("compare_stated_to_record", definition=LOAN, **args)


def test_a7_a_stated_value_that_differs_from_the_record_gives_both_values_period_unit_and_currency(answer_pg):
    s, out = compare(answer_pg, [link(1, "47.35")])
    r = out["comparisons"][0]
    assert r["result"] == "differs" and r["stated"] == "47.35" and Decimal(r["recorded"]) == Decimal("44.6"), out
    assert r["period"] == "2025-01-01 to 2025-12-31" and r["unit"] == "USD per kg" and r["currency"] == "USD", out
    assert r["id"] in s.comparisons and r["passage"] in s.passages, out        # the answer may take value_from K1 and cite P1


def test_a7_equal_values_agree_and_a_stated_value_is_never_changed(answer_pg):
    _, out = compare(answer_pg, [link(1, "44.60")], Runner("44.6"))
    assert out["comparisons"][0]["result"] == "agrees", out


def test_a7_a_currency_mismatch_is_refused_not_converted(answer_pg):
    _, out = compare(answer_pg, [link(1, "47.35")], Runner(currency="EUR", unit="EUR per kg"))
    r = out["comparisons"][0]
    assert r["result"] == "not comparable" and "USD" in r["reason"] and "EUR" in r["reason"], out
    assert r.get("gap") is None, out


def test_a7_an_amendment_gives_the_value_in_force_and_names_the_earlier_one(answer_pg):
    earlier = link(1, "40", record_role="earlier", chunk_id="c1")
    amended = link(2, "47.35", notes={"amendment": {"old": "40", "new": "47.35"}})
    _, out = compare(answer_pg, [earlier, amended])
    assert len(out["comparisons"]) == 1, out
    r = out["comparisons"][0]
    assert r["stated"] == "47.35" and r["amended_from"] == ["40"], out


def test_a7_two_documents_that_state_different_values_for_one_record_are_both_reported(answer_pg):
    a, b = link(1, "47.35"), link(2, "52", source_id="open-memo", chunk_id="c2")
    _, out = compare(answer_pg, [a, b])
    r = out["comparisons"][0]
    assert r["status"] == "conflict" and set(r["conflicting"]) == {"47.35", "52"} and r["result"] is None, out
    assert {c["document"] for c in r["citations"]} == {"closed-memo", "open-memo"}, out


def test_a7_a_stated_condition_is_named_and_the_value_is_not_computed(answer_pg):
    cond = {"term_id": 1, "source_id": "closed-memo", "chunk_id": "c1", "about": LOAN, "bound": "equals", "aggregate": "none",
            "value": "47.35", "unit": "USD per kg", "period": "2025", "period_parsed": {"from": "2025-01-01", "to": "2025-12-31"},
            "entity": "", "entity_keys": {"Customers": {"key": KEY}}, "entity_status": "resolved", "record_role": "in_force",
            "status": "proposed", "replaces": None, "condition": "orders above 1000 kg"}
    _, out = compare(answer_pg, [], terms=[cond])
    r = out["comparisons"][0]
    assert r["result"] == "not computed" and "orders above 1000 kg" in r["reason"], out


def test_a7_a_missing_record_key_or_no_matching_record_refuses_with_the_reason(answer_pg):
    _, bare = compare(answer_pg, [link(1, "47.35", entity_keys=[])])
    assert bare["comparisons"][0]["result"] is None and bare["comparisons"][0]["status"] == "not matched", bare
    _, none = compare(answer_pg, [link(1, "47.35")], Runner(exists=False))
    assert none["comparisons"][0]["status"] == "not matched" and none["comparisons"][0]["reason"], none
    _, other = compare(answer_pg, [link(1, "47.35")], record="Customers.CustomerID=Z9")
    assert "error" in other and "Customers.CustomerID=Z9" in other["error"], other
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35")], runner=Runner())
    assert "error" in s.call("compare_stated_to_record", definition="Customers.NoSuchField"), "unknown definition"


# ---------------------------------------------------------------- list_choices

def test_a7_list_choices_gives_real_choices_from_the_model_and_none_when_masking_leaves_fewer_than_two(answer_pg):
    s = with_links(answer_pg, acc.ADMIN, runner=Runner(), question="Customers by segment")
    out = s.call("list_choices", kind="value", field=acc.SEGMENT)
    labels = [c["label"] for c in out["choices"]]
    assert len(labels) >= 2 and {"Premier", "Priority"} <= set(labels), out
    assert all(c["reply"] and c["value"] == c["label"] for c in out["choices"]), out
    keep = labels[0]
    s = with_links(answer_pg, acc.ADMIN, runner=Runner(), question="Customers by segment")
    s.masked = lambda text: text if keep in str(text) and not any(o in str(text) for o in labels[1:]) else "[masked]"
    few = s.call("list_choices", kind="value", field=acc.SEGMENT)
    assert few["choices"] == [] and "fewer than two" in few["note"], few
    unknown = s.call("list_choices", kind="measure", words="customers")
    assert unknown["choices"] == [] or len(unknown["choices"]) >= 2, unknown


# ---------------------------------------------------------------- A-8: skills

def test_a8_read_skill_returns_each_skill_and_the_list_for_an_unknown_name(answer_pg, one_loop):
    s = session(answer_pg, Q)
    names = list(SKILLS) + ["no-such-skill"]
    script = Script(*[("tool", "read_skill", {"name": n}) for n in names], refuse("No answer."))
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "refuse", out
    returned = [p for m in script.seen[-1] for p in getattr(m, "parts", ()) if type(p).__name__ == "ToolReturnPart"
                and p.tool_name == "read_skill"]
    assert len(returned) == len(names), returned
    text = "\n".join(str(p.content) for p in returned)
    for name in SKILLS:
        assert name in text, name
    assert "reference path" in text.lower()
    assert all(n in str(returned[-1].content) for n in SKILLS), returned[-1].content        # the list of names


def test_a8_the_instructions_list_the_four_skills_and_the_tool_exists_only_with_the_switch(answer_pg, monkeypatch):
    for on in (True, False):
        if on:
            monkeypatch.setenv("V2_ASK_LOOP", "1")
        else:
            monkeypatch.delenv("V2_ASK_LOOP", raising=False)
        seen = {}
        loop.run(session(answer_pg, Q), Q, [], model=FunctionModel(_Probe(seen, on)))
        assert ("read_skill" in seen["tools"]) is on, seen["tools"]
        assert all(n in seen["text"] for n in SKILLS) is on, seen["text"][:300]


class _Probe(Script):
    """A script that records the tools and the instructions of the loop agent's first request (the one with function tools)."""

    def __init__(self, seen, on=True):
        super().__init__(*([] if on else [understood()]), refuse("No answer."))
        self.probe = seen

    def __call__(self, messages, info):
        if "tools" not in self.probe and info.function_tools:
            self.probe["tools"] = {t.name for t in info.function_tools}
            self.probe["text"] = " ".join(str(getattr(m, "instructions", "")) for m in messages)
        return super().__call__(messages, info)


# ---------------------------------------------------------------- batch 3: the loop alone (L1, L6, L9)

class Spy(Script):
    """A script that records the output tools every request offers (an understand or judge request offers its own)."""

    def __init__(self, *steps):
        super().__init__(*steps)
        self.offered = []

    def __call__(self, messages, info):
        self.offered.append({t.name for t in info.output_tools})
        return super().__call__(messages, info)


def test_a2b_with_the_switch_on_no_understand_plan_judge_gate_or_repair_runs(answer_pg, one_loop, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "1")                     # even with the plan step switched on
    for name in ("_gate", "_planned", "_judge", "_evaluate", "_conflict", "_unpicked"):
        monkeypatch.setattr(loop, name, lambda *a, _n=name, **k: pytest.fail(f"loop.{_n} ran under V2_ASK_LOOP=1"))
    s, plan_, value = _answered(answer_pg)
    script = Spy(("tool", "search_model", {"words": "customers"}), answer_of(value))
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and script.requests == 2, (out, script.requests)
    assert not any(n.lower().endswith(("understood", "verdict", "planstep")) for o in script.offered for n in o), script.offered
    assert out["usage"]["modelCalls"] == 2 and s.checks == [], out["usage"]


def test_a2b_the_judge_comes_back_only_with_its_own_switch(answer_pg, one_loop, monkeypatch):
    s, plan_, value = _answered(answer_pg)
    script = Spy(answer_of(value), OK)
    monkeypatch.setenv("V2_ASK_LOOP_JUDGE", "1")
    for name in ("_conflict", "_unpicked", "_gate", "_planned"):      # only the judge returns; the repairs stay off
        monkeypatch.setattr(loop, name, lambda *a, _n=name, **k: pytest.fail(f"loop.{_n} ran under V2_ASK_LOOP_JUDGE=1"))
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and len(s.checks) == 1 and script.requests == 2, (out, s.checks)
    monkeypatch.delenv("V2_ASK_LOOP_JUDGE")
    s, plan_, value = _answered(answer_pg)
    out = loop.run(s, Q, [], model=FunctionModel(Spy(answer_of(value))))
    assert out["kind"] == "answer" and s.checks == [], out


def test_a2b_the_trace_and_the_instructions_use_the_new_tool_names_only_under_the_switch(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    s = session(answer_pg, Q)
    plan_ = {"measure": CUSTOMERS, "filters": []}
    seen = {}
    script = Script(("tool", "search_model", {"words": "customers"}), ("tool", "query_metrics", {"plan": plan_}),
                    ("tool", "search_passages", {"words": "service level pilot"}),
                    ("tool", "search_passages", {"passage_id": "P1"}), refuse("No answer."))

    def model(messages, info):
        seen.setdefault("text", " ".join(str(getattr(m, "instructions", "")) for m in messages))
        return script(messages, info)
    loop.run(s, Q, [], model=FunctionModel(model))
    names = [t["tool"] for t in s.trace]
    assert names[:4] == ["search_model", "query_metrics", "search_passages", "search_passages"], names
    assert not {"find_concepts", "query", "read_passage", "read_form"} & set(names), names
    assert "search_model" in seen["text"] and not any(w in seen["text"] for w in ("find_concepts", "read_passage", "read_form")), seen["text"]
    monkeypatch.delenv("V2_ASK_LOOP")
    s = session(answer_pg, Q)
    old = Script(understood(), ("tool", "find_concepts", {"words": "customers"}), ("tool", "query", {"plan": plan_}),
                 ("tool", "read_passage", {"passage_id": "P9"}), refuse("No answer."))
    loop.run(s, Q, [], model=FunctionModel(old))
    assert {"find_concepts", "query", "read_passage"} <= {t["tool"] for t in s.trace}, s.trace
    assert not {"search_model", "query_metrics"} & {t["tool"] for t in s.trace}, s.trace


# ---------------------------------------------------------------- batch 4: the Opus review of 12 December 2026

import csv                                                                       # noqa: E402
import test_ask_lookup as lk                                                     # noqa: E402
from pydantic_ai import ModelRetry                                               # noqa: E402
from semantic_pipeline_v2 import ask_trace, ui_lang                              # noqa: E402
from semantic_pipeline_v2.ask_agent import tools as tools_mod                    # noqa: E402
from semantic_pipeline_v2.metric_sql import SourceWithheld                       # noqa: E402

SECRET = "Secret Finance Workbook"


def loans_only(pg, links, runner=None):
    """A reader whose workbook is withheld, with one allowed source that covers only Loan_Txn: the join through a record key
    (Customers) reaches a withheld table. The workbook's title is a secret."""
    whole, view = acc.views(["closed-memo"])
    for src in view["sources"]:
        if src["id"] == acc.WORKBOOK:
            src["title"] = SECRET
    view["sources"].append({"id": "loans-only", "kind": "workbook", "title": "Loans", "structuredImport": {"tables": [{"name": "Loan_Txn"}]}})
    s = Session("Is the stated price the recorded price?", view, acc.RESTRICTED, database=pg, chunks=acc.Index({"closed-memo": "Memo."}),
                links=lambda: list(links), entity_keys=EntityKeys(whole))
    s.stated_terms, s.runner = [], runner
    return s


def a_customer_id():
    path = Path(__file__).resolve().parents[1] / "demo_data/finance/local/finance_workbook/Customers.csv"
    with open(path, newline="", encoding="utf-8") as f:
        return next(csv.DictReader(f))["CustomerID"]


def text_of(s, out):
    return json.dumps([out, s.trace], ensure_ascii=False, default=str)


def test_c1_the_real_runner_never_names_a_withheld_table_or_workbook(answer_pg):
    key = f"Customers.CustomerID={a_customer_id()}"
    s = loans_only(answer_pg, [link(1, "47.35", entity_keys=[{"key": key, "how": "stated"}])])
    out = s.call("compare_stated_to_record", definition=LOAN)
    text = text_of(s, out)
    assert "Customers" not in text and SECRET not in text and "withheld for this account" not in text.replace(tools_mod.WITHHELD_DATA, ""), text
    assert out == {"error": tools_mod.WITHHELD_DATA}, out


def test_c1_a_withheld_key_table_says_the_same_whether_or_not_the_record_exists(answer_pg):
    real = f"Customers.CustomerID={a_customer_id()}"
    outs = [loans_only(answer_pg, [link(1, "47.35", entity_keys=[{"key": k, "how": "stated"}])]).call(
        "compare_stated_to_record", definition=LOAN) for k in (real, "Customers.CustomerID=NO-SUCH-ID")]
    assert outs[0] == outs[1] == {"error": tools_mod.WITHHELD_DATA}, outs


def test_c1_a_runner_that_raises_a_withheld_source_gives_the_plain_refusal_without_its_message(answer_pg):
    class Leaky(Runner):
        def __call__(self, *a, **k):
            raise SourceWithheld("source", "Customers", set(), message=f"The source behind Customers is withheld ({SECRET}).")
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35")], runner=Leaky())
    out = s.call("compare_stated_to_record", definition=LOAN)
    assert out == {"error": tools_mod.WITHHELD_DATA}, out
    assert "Customers" not in text_of(s, out) and SECRET not in text_of(s, out), s.trace


# ---- I1: a Clarify about the measure counts the code's choices

def test_i1_a_measure_clarification_with_one_real_choice_is_sent_back_and_two_stand(answer_pg, one_loop):
    s = session(answer_pg, "How many customers?")
    s.find_concepts("customers")
    assert len(s.candidates) >= 2
    ask = loop.Clarify(question="Which one?", about="measure", choices=[
        loop.Choice(label="A", value="A", reply="A?"), loop.Choice(label="B", value="B", reply="B?")])
    loop.check_clarify(s, ask)                                          # two candidates: the code's choices stand
    s.candidates = s.candidates[:1]
    with pytest.raises(ModelRetry, match="two"):
        loop.check_clarify(s, ask)
    s.candidates = [c for c in s.call("find_concepts", words="customers")["concepts"]][:3]
    s.masked = lambda text: "[masked]"                                  # the reader's masking changes every choice
    with pytest.raises(ModelRetry, match="two"):
        loop.check_clarify(s, ask)


def test_i1_with_the_switch_off_a_measure_clarification_is_not_counted(answer_pg, monkeypatch):
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    s = session(answer_pg, "How many customers?")
    s.find_concepts("customers")
    s.candidates = s.candidates[:1]
    loop.check_clarify(s, loop.Clarify(question="Which one?", about="measure", choices=[]))


# ---- I2: search_model(entity=) is filtered, traced and capped

@pytest.fixture
def lookup_defs(monkeypatch):
    monkeypatch.setattr(ap_mod, "_list_metric_defs", lambda db, dataset: lk.DEFS[dataset])
    monkeypatch.setattr(ap_mod, "loaded_tables", lambda db, dataset: None)


import semantic_pipeline_v2.answer_path as ap_mod                               # noqa: E402


def test_i2_entity_paths_leave_out_withheld_tables_and_are_traced_through_call(lookup_defs):
    ws, who = lk.restricted_view()
    admin = lk.session(lk.ORDER, lk.FakeDB())
    open_ = admin.call("lookup_entity", entity="PurchaseOrder")
    assert any(p.startswith("from_vendor") for p in open_["paths"]), open_
    s = lk.session(lk.ORDER, lk.FakeDB(), ws=ws, who=who)
    out = s.call("lookup_entity", entity="PurchaseOrder")
    assert "ship_date" in out["paths"] and not any(p.startswith("from_vendor") for p in out["paths"]), out
    assert "Purchasing_Vendor" not in text_of(s, out)
    assert [t["tool"] for t in s.trace] == ["lookup_entity"] and s.steps_run == 1, s.trace
    gone = s.call("lookup_entity", entity="Vendor")           # the entity type of a withheld table: nothing, no name
    assert "paths" not in gone and "Purchasing_Vendor" not in text_of(s, gone), gone


# ---- I3: Chinese numerals

def numeric_session(answer_pg, outputs=()):
    s = session(answer_pg, "How many customers were there?")
    s.facts["F1"] = {"value": 7, "id": "F1"}
    s.outputs.append(json.dumps({"id": "F1", "value": 7}))
    s.outputs.extend(outputs)
    return s


def test_i3_a_chinese_number_no_tool_returned_is_sent_back_and_one_a_tool_returned_stands(answer_pg, one_loop):
    for words, number in (("一千六百", "1600"), ("百分之四十七点三五", "47.35"), ("三点五", "3.5"), ("二〇二四", "2024"),
                          ("十二", "12"), ("两万三千", "23000")):
        bad = loop.Answer(value_from="F1", value="ok", sentence=f"共有{words}个客户。", facts=["F1"])
        with pytest.raises(ModelRetry, match=number):
            loop.check_answer(numeric_session(answer_pg), bad)
        assert loop.check_answer(numeric_session(answer_pg, [json.dumps({"value": number})]), bad) == 7


def test_i3_a_single_numeral_inside_an_ordinary_word_is_never_blocked(answer_pg, one_loop):
    s = numeric_session(answer_pg)
    for sentence in ("统一的结果是一个客户。", "一些客户，万一有错，十分重要。", "第一名与另一个客户。"):
        loop.check_answer(s, loop.Answer(value_from="F1", value="ok", sentence=sentence, facts=["F1"]))


def test_i3_a_chinese_number_the_person_typed_is_allowed(answer_pg, one_loop):
    s = session(answer_pg, "一千六百个客户是多少")
    s.facts["F1"] = {"value": 7, "id": "F1"}
    loop.check_answer(s, loop.Answer(value_from="F1", value="ok", sentence="问的是一千六百个客户。", facts=["F1"]))


# ---- I4: no rewrite or semantic route before the loop

def test_i4_no_rewrite_follow_up_or_chat_call_runs_before_the_loop_under_the_switch(served, monkeypatch):
    call, chat = served
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    for owner, name in ((ui_lang, "english"), (ui_lang, "standalone"), (ask_actions, "_follow_up")):
        monkeypatch.setattr(owner, name, lambda *a, _n=name, **k: pytest.fail(f"{_n} ran before the loop"))
    seen = []

    def fake(req, principal, writer, dataset, text, history, conversation=None):
        seen.append((text, history))
        return {"status": "clarify", "reason": "Which one?", "summary": "Which one?", "conclusion": None, "facts": [],
                "citations": [], "definitions": [], "entities": [], "notes": [], "hints": [{"label": "A", "text": "A?"}],
                "hintKind": "choice"}
    monkeypatch.setattr(ask_agent, "answer", fake)
    turn = {"text": "2023年下了多少订单?", "status": "clarify", "said": "哪一年?"}
    for text, history in (("2023年下了多少订单?", []), ("那2024年呢?", [turn]), ("What is a customer?", [])):
        got, out = call("POST", "/api/ask", {"dataset": MFG, "text": text, "context": {}, "history": history})
        assert got == 200 and out["result"]["status"] == "clarify", (text, out)
        assert seen[-1][0] == text and [h["text"] for h in seen[-1][1]] == [h["text"] for h in history], seen[-1]
    assert not chat.calls, chat.calls                  # no model call outside the loop (the loop itself is faked here)


def test_i4_the_loop_gets_the_time_left_of_the_180_second_budget(monkeypatch):
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    monkeypatch.delenv("V2_ASK_AGENT_MAX_SECONDS", raising=False)
    got = {}

    def fake(*a, **k):
        got["limits"] = ask_agent.LIMITS.get()
        return {}
    monkeypatch.setattr(ask_agent, "answer", fake)
    ask_actions._loop_alone(None, None, None, "d", {"text": "q"}, [], ask_actions._clock() - 50)
    assert 120 <= got["limits"]["seconds"] <= 130, got
    ask_actions._loop_alone(None, None, None, "d", {"text": "q"}, [], ask_actions._clock() - 500)
    assert got["limits"]["seconds"] >= 1, got                    # never zero or negative
    assert ask_agent.LIMITS.get() is None                        # the limit is for this request only


# ---- I5: only a verdict is a comparison, and a K answer cites its passages

def with_real_passage(pg, links_out):
    s = with_links(pg, acc.ADMIN, links_out, runner=Runner(), question="Is the stated price the recorded price?",
                   memo="Synthetic memo. The unit price is 47.35 USD per kg for every request.")
    found = s.call("search_passages", words="unit price kg")["passages"]
    return s, found[0]["source"], s.passages[found[0]["id"]][1], found[0]["id"]


def test_i5_a_currency_mismatch_gets_no_comparison_id(answer_pg):
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35")], runner=Runner(currency="EUR", unit="EUR per kg"))
    r = s.call("compare_stated_to_record", definition=LOAN)["comparisons"][0]
    assert r["result"] == "not comparable" and "id" not in r and not s.comparisons, r


def test_i5_an_answer_from_a_comparison_must_cite_one_of_its_passages(answer_pg, one_loop):
    links_out = []
    s, source, chunk, pid = with_real_passage(answer_pg, links_out)
    links_out.append(link(1, "47.35", source_id=source, chunk_id=chunk))
    r = s.call("compare_stated_to_record", definition=LOAN)["comparisons"][0]
    assert r["id"] in s.comparisons and s.comparisons[r["id"]]["passages"] == [r["passage"]], r
    bare = loop.Answer(value_from=r["id"], value="differs", sentence="The stated value differs from the record.")
    with pytest.raises(ModelRetry, match=r["passage"]):
        loop.check_answer(s, bare)
    text = s.passage_text(r["passage"])
    cited = loop.Answer(value_from=r["id"], value="differs", sentence="The stated value differs from the record.",
                        citations=[loop.Citation(passage_id=r["passage"], quote=text[:20])])
    assert loop.check_answer(s, cited) == "differs"


# ---- I6: a document the question names is cited, without the understand step

def test_i6_a_question_that_names_two_documents_needs_a_citation_of_each(answer_pg, one_loop):
    docs = {"MFG-ZH-01": "Synthetic. The limit is 48 hours.", "MFG-ZH-02": "Synthetic. The limit is 12 hours."}
    s = session(answer_pg, "Compare the limit in MFG-ZH-01 and MFG-ZH-02", docs=docs)
    p1 = s.call("search_passages", words="limit hours", document="MFG-ZH-01")["passages"][0]["id"]
    p2 = s.call("search_passages", words="limit hours", document="MFG-ZH-02")["passages"][0]["id"]
    one = loop.Answer(value_from=p1, value="48 hours", sentence="48 hours.",
                      citations=[loop.Citation(passage_id=p1, quote="The limit is 48 hours")])
    with pytest.raises(ModelRetry, match="MFG-ZH-02"):
        loop.check_answer(s, one)
    both = loop.Answer(value_from=p1, value="48 hours", sentence="48 hours; the other states 12 hours.",
                       citations=[loop.Citation(passage_id=p1, quote="The limit is 48 hours"),
                                  loop.Citation(passage_id=p2, quote="The limit is 12 hours")])
    assert loop.check_answer(s, both) == "48 hours"
    said = loop.Answer(value_from=p1, value="48 hours", sentence="48 hours.", not_found=["MFG-ZH-02"],
                       citations=[loop.Citation(passage_id=p1, quote="The limit is 48 hours")])
    assert loop.check_answer(s, said) == "48 hours"


# ---- M3, M4

def test_m3_the_rules_of_the_loop_no_longer_promise_the_covers_every_condition_signal(answer_pg, monkeypatch):
    for on in (True, False):
        (monkeypatch.setenv("V2_ASK_LOOP", "1") if on else monkeypatch.delenv("V2_ASK_LOOP", raising=False))
        seen = {}
        loop.run(session(answer_pg, Q), Q, [], model=FunctionModel(_Probe(seen, on)))
        assert ("every condition is covered" in seen["text"]) is not on, seen["text"][:200]


def test_m4_the_inner_calls_of_list_choices_and_compare_count_against_the_budget(answer_pg):
    assert {"list_choices", "compare_stated_to_record"} <= set(tools_mod.EXPLORE)
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35")], runner=Runner(), question="Customers by segment")
    s.call("list_choices", kind="measure", words="customers")
    assert s._used.get("find_concepts") == 1 and s.steps_run == 2 and s.spent == 2, (s._used, s.steps_run, s.spent)
    s.call("list_choices", kind="value", field=acc.SEGMENT)
    assert s._used.get("values_of") == 1 and s.steps_run == 4, s.steps_run
    s.max_steps = 5                                       # the outer call runs (step 5); its inner call is over the cap
    capped = s.call("list_choices", kind="measure", words="segments")
    assert capped["choices"] == [] and "steps" in json.dumps(capped).lower(), capped      # the step cap reaches the inner call
    assert s._alias is None


# ---------------------------------------------------------------- batch 5: the numeral reader reads only what stands as a number

def test_ia_ordinary_chinese_is_read_as_no_number():
    for phrase in ("每千克", "每千克的价格", "百分比", "千万不要这样做", "四五个客户", "七八个人", "老百姓", "百货公司", "十几个客户",
                   "三十多个客户", "几万元", "上百个客户", "统一的一个结果"):
        assert loop._cn_numbers(phrase) == set(), phrase


def test_ia_a_number_that_stands_as_a_number_is_read_with_its_value():
    cases = {"每千克47.35美元": {"47.35"}, "1.6万元": {"16000"}, "2百万美元": {"2000000"}, "3千克": {"3"}, "一万二美元": {"12000"},
             "三千五元": {"3500"}, "一万二千元": {"12000"}, "壹仟陆佰元": {"1600"}, "一千六百元": {"1600"}, "百分之四十七点三五": {"47.35"},
             "三千万元": {"30000000"}, "三千克": set(), "两万三千个": {"23000"}, "二〇二四年": {"2024"}, "5%": {"5"}}
    for text, want in cases.items():
        assert loop._written(text) == want, (text, loop._written(text))


def test_ia_a_price_sentence_in_chinese_is_not_blocked_and_an_invented_number_still_is(answer_pg, one_loop):
    s = numeric_session(answer_pg, [json.dumps({"price": "47.35", "total": 16000})])
    ok = loop.Answer(value_from="F1", value="ok", sentence="每千克47.35美元，合计1.6万元，千万不要漏掉，老百姓都知道，百分比不变。", facts=["F1"])
    assert loop.check_answer(s, ok) == 7
    bad = loop.Answer(value_from="F1", value="ok", sentence="合计1.7万元。", facts=["F1"])
    with pytest.raises(ModelRetry, match="17000"):
        loop.check_answer(s, bad)
    with pytest.raises(ModelRetry, match="12000"):
        loop.check_answer(numeric_session(answer_pg), loop.Answer(value_from="F1", value="ok", sentence="一万二千元。", facts=["F1"]))


# ---- M-a: no compiler message reaches the model or the trace

def test_ma_a_database_error_gives_a_fixed_reason_without_the_compiler_text(answer_pg, one_loop):
    class Broken(Runner):
        def __call__(self, *a, **k):
            raise ValueError("Join through Sales_Customer (Sales_Customer.CustomerID, Person_Person.BusinessEntityID) is not declared")
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35")], runner=Broken())
    out = s.call("compare_stated_to_record", definition=LOAN)
    r = out["comparisons"][0]
    assert r["result"] == "not computed" and r["reason"] == tools_mod.RECORD_UNREADABLE, out
    assert "Sales_Customer" not in text_of(s, out) and "BusinessEntityID" not in text_of(s, out), out


def test_ma_an_error_of_the_period_probe_is_fixed_too(answer_pg, one_loop):
    class Probe(Runner):
        def needs_period(self, *a):
            raise ValueError("Loan_Txn (Loan_Txn.X, Y.z) has no time field")
    s = with_links(answer_pg, acc.ADMIN, [link(1, "47.35", period="")], runner=Probe())      # no period: the probe decides
    out = s.call("compare_stated_to_record", definition=LOAN)
    assert out["comparisons"][0]["reason"] == tools_mod.RECORD_UNREADABLE and "Loan_Txn.X" not in text_of(s, out), out


# ---- M-b: a not_found entry names the document, or the document was searched

def test_mb_a_loose_not_found_entry_does_not_satisfy_a_named_document(answer_pg, one_loop):
    docs = {"MFG-ZH-01": "Synthetic. The limit is 48 hours.", "MFG-ZH-02": "Synthetic. The limit is 12 hours."}
    s = session(answer_pg, "Compare the limit in MFG-ZH-01 and MFG-ZH-02", docs=docs)
    p1 = s.call("search_passages", words="limit hours", document="MFG-ZH-01")["passages"][0]["id"]
    vague = loop.Answer(value_from=p1, value="48 hours", sentence="48 hours.", not_found=["MFG"],
                        citations=[loop.Citation(passage_id=p1, quote="The limit is 48 hours")])
    with pytest.raises(ModelRetry, match="MFG-ZH-02"):
        loop.check_answer(s, vague)
    exact = loop.Answer(value_from=p1, value="48 hours", sentence="48 hours.", not_found=["mfg-zh-02"],
                        citations=[loop.Citation(passage_id=p1, quote="The limit is 48 hours")])
    assert loop.check_answer(s, exact) == "48 hours"
    s.call("search_passages", words="limit hours", document="MFG-ZH-02")        # searched: a loose note is now the model's report
    assert loop.check_answer(s, vague) == "48 hours"


# ---------------------------------------------------------------- batch 6: a rate-limited model call is retried

from pydantic_ai.exceptions import ModelHTTPError, ModelRateLimitError          # noqa: E402


def limited(status=429, retry_after=None):
    return ModelHTTPError.for_category(ModelRateLimitError if status == 429 else None, status_code=status, model_name="m",
                                       retry_after=retry_after)


class Flaky(Script):
    """A script whose first `fail` requests raise an HTTP error before they reach the script."""

    def __init__(self, fail, error, *steps):
        super().__init__(*steps)
        self.fail, self.error, self.tries = fail, error, 0

    def __call__(self, messages, info):
        self.tries += 1
        if self.tries <= self.fail:
            raise self.error
        return super().__call__(messages, info)


def test_r1_a_rate_limited_call_is_retried_and_counted(answer_pg, one_loop, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(loop, "_sleep", sleep, raising=False)
    s, plan_, value = _answered(answer_pg)
    out = loop.run(s, Q, [], model=FunctionModel(Flaky(2, limited(), answer_of(value))))
    assert out["kind"] == "answer" and out["usage"]["retries"] == 2, out
    assert len(waits) == 2 and 2 <= waits[0] <= 3 and 4 <= waits[1] <= 5.5, waits       # 2 s then 4 s, with jitter


def test_r1_a_503_is_retried_and_a_retry_after_header_is_the_wait(answer_pg, one_loop, monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(loop, "_sleep", sleep, raising=False)
    s, plan_, value = _answered(answer_pg)
    out = loop.run(s, Q, [], model=FunctionModel(Flaky(1, limited(503, retry_after=7), answer_of(value))))
    assert out["kind"] == "answer" and out["usage"]["retries"] == 1 and waits == [7], (out["usage"], waits)


def test_r1_another_http_error_is_not_retried(answer_pg, one_loop, monkeypatch):
    s, plan_, value = _answered(answer_pg)
    script = Flaky(5, limited(500), answer_of(value))
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and out["code"] == "failed" and script.tries == 1 and out["usage"]["retries"] == 0, out


def test_r1_a_model_that_is_always_limited_ends_in_a_refusal_within_the_seconds_limit(answer_pg, one_loop, monkeypatch):
    import time
    monkeypatch.setattr(loop, "RETRY_WAITS", (0.2, 0.4, 0.8, 1.6), raising=False)       # the table, scaled down for the test
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "1.0")
    s, plan_, value = _answered(answer_pg)
    started = time.monotonic()
    out = loop.run(s, Q, [], model=FunctionModel(Flaky(99, limited(), answer_of(value))))
    assert out["kind"] == "refuse" and out["code"] in ("timeout", "failed"), out
    assert time.monotonic() - started < 1.0 + 0.5 and 1 <= out["usage"]["retries"] <= 3, (out["usage"], time.monotonic() - started)


def test_r1_with_the_switch_off_a_rate_limited_call_is_not_retried(answer_pg, monkeypatch):
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    s = session(answer_pg, Q)
    script = Flaky(2, limited(), understood(), refuse("No answer."))      # the older code retries the first call once itself
    out = loop.run(s, Q, [], model=FunctionModel(script))
    assert out["kind"] == "refuse" and out["code"] == "failed" and script.tries == 2 and "retries" not in out["usage"], out
