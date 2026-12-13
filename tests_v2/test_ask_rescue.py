"""The loop as a guarded rescue of the router (task V2-ASK-CHAMP, T1 to T4; plan docs/plans/2026-12-12-v2-ask-champion.md,
"Transplant design", TC-1 to TC-7). Written before the code. Fakes only: the older path at `answer_path.answer`, the loop at
`ask_agent.answer`, behind the real `/api/ask` route. A process give-up is told by a code the answer path sets in the
`flags` dict (`flags["giveUp"]`), never by the words of a reply."""
import copy
import datetime
import json
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from semantic_pipeline_v2 import answer_path as ap, ask_actions, ask_agent, ui_lang
from semantic_pipeline_v2.ask_agent import loop
from test_ask_first import BASE, CLARIFY, LOOP_ANSWER, NOT_STATED, Q, WITHHELD
from test_ask_one_router import served  # noqa: F401  (the server with a router chat; sets V2_ASK_AGENT=1 and V2_ASK_ROUTE=one)
from test_answer_plan import FIN, MFG, Index, Script, plan
from test_answer_verify import Chat, ask as verify_ask, on  # noqa: F401
from test_ask_agent_loop import CUSTOMERS, _answered
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace

REAL_ANSWER = ap.answer          # the answer path itself, before a test replaces it with a fake
NOT_PLANNED = {**BASE, "status": "refused", "reason": "The question could not be planned as a query this time.",
               "refusalReason": "not planned"}
LOOP_REFUSAL = {**BASE, "status": "refused", "reason": "No checked answer.", "refusalReason": "agent", "conversation": "c2",
                "agent": {"model": "mistral:x", "usage": {"modelCalls": 5, "toolCalls": 9}, "refusal": "timeout"}}
ONE_HINT = {**LOOP_ANSWER, "status": "clarify", "conclusion": None, "hints": [{"label": "A", "text": "A?"}], "hintKind": "choice"}
TWO_HINTS = {**ONE_HINT, "hints": [{"label": "A", "text": "A?"}, {"label": "B", "text": "B?"}]}
CHINESE = "目标值是多少？"


@pytest.fixture
def eng(monkeypatch):
    """Who ran, in order. `older` is a reply dict or an exception; `give_up` is the code the fake answer path sets in
    `flags` (None: a grounded reply); `loop` is a reply or an exception; `one_loop` records the loop's mode at each call."""
    got = SimpleNamespace(older=NOT_PLANNED, give_up="not_planned", loop=LOOP_ANSWER, calls=[], one_loop=[])

    def older(text, workspace, principal, **k):
        got.calls.append(("direct", text))
        if got.give_up and k.get("flags") is not None:
            k["flags"]["giveUp"] = got.give_up
        if isinstance(got.older, Exception):
            raise got.older
        return dict(got.older)

    def agent(req, principal, writer, dataset, text, history, conversation=None):
        got.calls.append(("loop", text))
        got.one_loop.append(ask_agent.one_loop())
        if isinstance(got.loop, Exception):
            raise got.loop
        return {**got.loop, "agent": {**got.loop["agent"], "usage": dict(got.loop["agent"]["usage"])}}
    monkeypatch.setattr(ap, "answer", older)
    monkeypatch.setattr(ask_agent, "answer", agent)
    return got


def who(got):
    return [c[0] for c in got.calls]


@pytest.fixture
def rescue(monkeypatch):
    monkeypatch.setenv("V2_ASK_RESCUE", "1")


# ---------------------------------------------------------------- TC-1: a process give-up is rescued by the loop

def test_tc1_a_process_give_up_of_direct_is_replaced_by_the_loops_checked_answer(served, eng, rescue):
    ask, _, _ = served
    out = ask()
    assert who(eng) == ["direct", "loop"] and out["result"]["conclusion"] == 7 and out["result"]["status"] == "answered", out
    assert eng.calls[1][1] == Q and eng.one_loop == [True]       # the question as typed; the loop runs with its one-loop checks
    usage = out["result"]["agent"]["usage"]
    assert usage["rescue"] == "loop" and usage["route"]["path"] == "direct", usage
    assert "rescue" in json.dumps(out["trace"]), out["trace"]


def test_tc1_a_loop_clarification_with_two_choices_replaces_the_first_reply(served, eng, rescue):
    ask, _, _ = served
    eng.loop = TWO_HINTS
    out = ask()["result"]
    assert who(eng) == ["direct", "loop"] and out["status"] == "clarify" and len(out["hints"]) == 2, out
    assert out["agent"]["usage"]["rescue"] == "loop"


@pytest.mark.parametrize("give_up", ["not_planned", "not_read", "not_checked", "other_document", "condition_gap", "not_grouped"])
def test_tc1_each_process_give_up_code_is_rescued(served, eng, rescue, give_up):
    ask, _, _ = served
    eng.give_up = give_up
    assert ask()["result"]["conclusion"] == 7 and who(eng) == ["direct", "loop"]


def test_tc1_an_exception_of_direct_is_a_process_give_up_and_a_403_is_not(served, eng, rescue):
    ask, _, _ = served
    eng.older, eng.give_up = RuntimeError("direct broke"), None
    out = ask()["result"]
    assert who(eng) == ["direct", "loop"] and out["conclusion"] == 7 and out["agent"]["usage"]["rescue"] == "loop", out
    eng.calls, eng.older = [], ask_actions._Refusal(403, "withheld")
    ask(status=403)
    assert who(eng) == ["direct"]


def test_tc1_a_flag_on_an_answered_reply_rescues_nothing(served, eng, rescue):
    ask, _, _ = served
    eng.older = {**BASE, "status": "answered", "reason": None, "summary": "42.", "conclusion": 42}
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["conclusion"] == 42 and "rescue" not in out["agent"]["usage"], out


# ---------------------------------------------------------------- TC-2: a grounded refusal is never rescued

@pytest.mark.parametrize("reply", [WITHHELD, NOT_STATED, {**CLARIFY, "hints": TWO_HINTS["hints"], "clarifiedBy": "code"},
                                   {**NOT_PLANNED, "reason": ap.NOT_PLANNED}])       # the words alone are no signal
def test_tc2_a_grounded_reply_runs_no_loop_and_is_returned_unchanged(served, eng, rescue, reply):
    ask, _, _ = served
    eng.older, eng.give_up = reply, None
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["status"] == reply["status"] and out["reason"] == reply["reason"], out
    assert "rescue" not in out["agent"]["usage"], out["agent"]["usage"]


# ---------------------------------------------------------------- TC-3: the rescue never makes a reply worse

@pytest.mark.parametrize("loop_reply", [LOOP_REFUSAL, ONE_HINT, RuntimeError("the loop broke")])
def test_tc3_a_loop_that_refuses_breaks_or_asks_without_two_choices_keeps_the_first_reply(served, eng, rescue, loop_reply):
    ask, _, _ = served
    eng.loop = loop_reply
    out = ask()["result"]
    assert who(eng) == ["direct", "loop"] and out["status"] == "refused" and out["reason"] == NOT_PLANNED["reason"], out
    assert out["agent"]["usage"]["rescue"] == "kept", out["agent"]["usage"]


def test_tc3_with_no_time_left_the_first_reply_stands_and_no_loop_runs(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    monkeypatch.setenv("V2_ASK_AGENT_MAX_SECONDS", "5")
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["reason"] == NOT_PLANNED["reason"], out


def test_tc3_the_rescue_loop_gets_the_time_left_of_the_request(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    seen = []
    monkeypatch.setattr(ask_agent, "answer", lambda *a, **k: (seen.append(ask_agent.LIMITS.get()), copy.deepcopy(LOOP_ANSWER))[1])
    ask()
    assert seen and 0 < seen[0]["seconds"] <= 180, seen


# ---------------------------------------------------------------- TC-4: every switch off, nothing changes

def test_tc4_without_the_switch_a_give_up_is_returned_as_today(served, eng):
    ask, _, _ = served
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["reason"] == NOT_PLANNED["reason"] and "rescue" not in out["agent"]["usage"], out


def test_tc4_the_rescue_acts_only_under_the_router(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    monkeypatch.delenv("V2_ASK_ROUTE")
    out = ask()["result"]
    assert "rescue" not in (out.get("agent") or {}).get("usage", {}), out        # the old chain's own fallback is no rescue


def test_tc4_the_rescue_needs_the_agent_switch_and_the_loop_never_runs_without_it(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    monkeypatch.delenv("V2_ASK_AGENT")
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["reason"] == NOT_PLANNED["reason"] and out["status"] == "refused", (eng.calls, out)
    assert "rescue" not in (out.get("agent") or {}).get("usage", {}), out


def test_tc4_without_the_router_and_the_agent_the_loop_never_runs_and_the_reply_is_unchanged(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    monkeypatch.delenv("V2_ASK_ROUTE")
    monkeypatch.delenv("V2_ASK_AGENT")
    out = ask()["result"]
    assert who(eng) == ["direct"] and out["reason"] == NOT_PLANNED["reason"], (eng.calls, out)


def test_tc4_a_clicked_definition_is_never_rescued(served, eng, rescue):
    ask, _, _ = served
    out = ask(hint=True, definition="metric/sales_order_count")["result"]
    assert who(eng) == ["direct"] and "rescue" not in (out.get("agent") or {}).get("usage", {}), (eng.calls, out)


# ---------------------------------------------------------------- TC-5 (T2): a failed Chinese rewrite goes to the loop

@pytest.fixture
def no_rewrite(monkeypatch):
    def fail(chat, text):
        raise ui_lang.NotUnderstood()
    monkeypatch.setattr(ui_lang, "english", fail)


def test_tc5_with_the_rescue_a_failed_rewrite_runs_the_loop_on_the_typed_text(served, eng, rescue, no_rewrite):
    ask, _, _ = served
    out = ask(text=CHINESE)["result"]
    assert who(eng) == ["loop"] and eng.calls[0][1] == CHINESE and eng.one_loop == [True], eng.calls
    assert out["status"] == "answered" and out["agent"]["usage"]["rescue"] == "loop", out


def test_tc5_when_that_loop_gives_nothing_the_chinese_refusal_stands(served, eng, rescue, no_rewrite):
    ask, _, _ = served
    eng.loop = LOOP_REFUSAL
    out = ask(text=CHINESE)["result"]
    assert who(eng) == ["loop"] and out["status"] == "refused", out
    assert out["reason"] == ui_lang.refusal(CHINESE, MFG)["reason"], out


def test_tc5_without_the_rescue_the_refusal_comes_before_any_engine(served, eng, no_rewrite):
    ask, _, _ = served
    out = ask(text=CHINESE)["result"]
    assert who(eng) == [] and out["reason"] == ui_lang.refusal(CHINESE, MFG)["reason"], out


# ---------------------------------------------------------------- TC-6 (T3): the headline value

def test_tc6_a_passage_answer_with_an_empty_value_is_sent_back_under_the_loop_and_in_a_rescue_only(answer_pg, monkeypatch):
    from test_ask_agent_loop import session
    s = session(answer_pg, "What is the service level of the pilot?")
    pid = next(p["id"] for p in s.call("search_passages", words="service level pilot")["passages"] if p["source"] == "open-memo")
    bare = loop.Answer(value_from=pid, sentence="The service level is 48 hours.", citations=[
        loop.Citation(passage_id=pid, quote="The service level for the pilot is 48 hours")])
    short = loop.Answer(value_from=pid, value="48 hours", sentence="The service level is 48 hours.", citations=bare.citations)
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    with pytest.raises(ModelRetry, match="copied word for word"):
        loop.check_answer(s, bare)                               # switches off: the old rule and its old words
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    with pytest.raises(ModelRetry, match="Give the short answer"):
        loop.check_answer(s, bare)
    assert loop.check_answer(s, short) == "48 hours"
    monkeypatch.delenv("V2_ASK_LOOP")
    token = ask_agent.RESCUE.set(True)                           # a rescue run has the same checks
    try:
        with pytest.raises(ModelRetry, match="Give the short answer"):
            loop.check_answer(s, bare)
        loop.check_answer(s, short)
    finally:
        ask_agent.RESCUE.reset(token)


def test_i3_a_fact_answer_takes_its_headline_from_the_fact_and_needs_no_value(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    s, plan_, value = _answered(answer_pg)
    bare = loop.Answer(value_from="F1", sentence=f"{value} customers.", facts=["F1"])
    assert loop.check_answer(s, bare) == s.facts["F1"]["value"]


def test_i3_the_declared_date_answer_still_answers_under_the_one_loop(answer_pg, monkeypatch):
    from test_ask_snapshot_rule import ASKED, DATE_CLARIFY, WHO
    from test_ask_agent_loop import session
    monkeypatch.setenv("V2_ASK_LOOP", "1")
    s = session(answer_pg, ASKED)
    fid = s.query(WHO)["id"]
    s.covered_by = fid
    out = loop._declared_answer(s, loop.Clarify(**DATE_CLARIFY[1]))
    assert out is not None and out["kind"] == "answer" and out["conclusion"] == "RM003", out


# ---------------------------------------------------------------- TC-7 (T4a): a plan part that is a list never crashes

def test_tc7_a_field_whose_values_are_a_list_does_not_crash_the_plan_parts(monkeypatch):
    field = {"source_id": "m/Vehicle_Test/Result", "source_metadata": {}}
    ctx = SimpleNamespace(by_short={"field/Vehicle_Test/Result": field}, before={})
    monkeypatch.setattr(ap, "_helios", lambda meta: {"values": ["PASS", "MARGINAL", "FAIL"]})   # the vehicle model lists its values
    monkeypatch.setattr(ap, "_name", lambda c, x: "Result")
    monkeypatch.setattr(ap, "_table_name", lambda c, t: "Vehicle test")
    monkeypatch.setattr(ap, "_holds", lambda *a, **k: True)
    p = plan(filters=[{"field": "field/Vehicle_Test/Result", "op": "=", "value": "PASS"}], entities=[], time=[], group_by=None)
    p.update(combine=None, compare=None, evidence=[])
    parts = ap._plan_parts(ctx, p, {"entities": [], "dates": {}, "numbers": {}})
    assert [x["id"] for x in parts] == ["F1"] and "PASS" in parts[0]["means"], parts


def test_tc7_a_crash_in_the_gap_check_is_a_planning_failure_the_loop_can_rescue(answer_pg, monkeypatch, on):
    def crash(*a, **k):
        raise AttributeError("'list' object has no attribute 'get'")
    monkeypatch.setattr(ap, "_plan_parts", crash)
    flags = {}
    chat = Chat([plan(measure=CUSTOMERS)], question=[{"asks": "data", "measure": None, "subject": None, "limit": None, "order": None,
                                                      "conditions": []}])
    result = verify_ask(answer_pg, FIN, "how many customers?", chat, flags=flags)
    assert result["status"] == "refused" and result["refusalReason"] == "not planned" and result["reason"] == ap.NOT_PLANNED, result
    assert flags == {"giveUp": "not_planned"} and "_giveUp" not in result, (flags, result)


# ---------------------------------------------------------------- T1: the answer path names its process give-ups by code

def test_the_answer_path_flags_a_plan_that_failed_twice(answer_pg):
    bad = plan(measure="metric/active_accounts", time=["D1"], filters=[{"field": "field/Accounts/CustomerType", "value": "Corporate"}])
    flags = {}
    ws = load_workspace(FIN)
    result = ap.answer("How many accounts of corporate customers were active on 6 November 2026?", ws,
                       {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}, database=answer_pg, chunks=Index({}),
                       entity_keys=EntityKeys(ws), chat=Script([bad, bad]), flags=flags)
    assert result["refusalReason"] == "not planned" and flags == {"giveUp": "not_planned"} and "_giveUp" not in result, (flags, result)


def test_the_answer_path_flags_passages_that_could_not_be_read(answer_pg):
    need = {"need": "warranty length", "type": "text", "party": None, "required": True}
    docs = {"warranty": "The warranty lasts 24 months from acceptance."}
    invented = {"found": [{"need": 1, "clause": 1, "value": "36 months"}], "supporting": [], "summary": ""}
    flags = {}
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], {"id": "warranty", "title": "warranty", "kind": "synthetic-document"}]}
    result = ap.answer("How long does the warranty last from acceptance?", ws, {"id": "a", "role": "admin", "datasets": [MFG], "withheld": []},
                       database=answer_pg, chunks=Index(docs), entity_keys=EntityKeys(ws),
                       chat=Script([plan(evidence=[need], answer="text")], [invented, invented]), flags=flags)
    assert result["reason"] == ap.NOT_READ and flags == {"giveUp": "not_read"} and "_giveUp" not in result, (flags, result)


def test_the_answer_path_flags_a_question_that_could_not_be_checked(answer_pg, on):
    flags = {}
    result = verify_ask(answer_pg, FIN, "how many private customers?", Chat([plan(measure=CUSTOMERS)] * 2, question=["not json", "not json"]),
                        flags=flags)
    assert result["reason"] == ap.NOT_CHECKED and flags == {"giveUp": "not_checked"} and "_giveUp" not in result, (flags, result)


def test_the_answer_path_flags_nothing_for_a_refusal_the_data_grounds(answer_pg):
    flags = {}
    ws = load_workspace(MFG)
    result = ap.answer("What was the margin?", ws, {"id": "a", "role": "admin", "datasets": [MFG], "withheld": []}, database=answer_pg,
                       chunks=Index({}), entity_keys=EntityKeys(ws), chat=Script([plan(unsupported="a profit margin")]), flags=flags)
    assert result["status"] == "refused" and flags == {}, (flags, result)


def test_a_marker_set_on_a_reply_reaches_the_flags_and_never_the_reply(answer_pg, monkeypatch):
    for code in ("other_document", "condition_gap", "not_grouped"):
        monkeypatch.setattr(ap, "_answer", lambda ctx, *a, _c=code, **k: {**ap._refusal(ctx, "clarify", "x"), "_giveUp": _c})
        flags = {}
        ws = load_workspace(MFG)
        result = ap.answer("How many orders?", ws, {"id": "a", "role": "admin", "datasets": [MFG], "withheld": []}, database=answer_pg,
                           chunks=Index({}), entity_keys=EntityKeys(ws), chat=None, flags=flags)
        assert flags == {"giveUp": code} and "_giveUp" not in result, (code, flags, result)


def test_every_give_up_site_of_the_answer_path_carries_its_code():
    source = open(ap.__file__, encoding="utf-8").read().splitlines()
    for constant, code in (("NOT_PLANNED,", "not_planned"), ("NOT_PLANNED_CHOSEN", "not_planned"), ("NOT_READ,", "not_read"),
                           ("NOT_CHECKED", "not_checked"), ("OTHER_DOCUMENT,", "other_document"), ("CONDITION_GAP", "condition_gap"),
                           ("NOT_GROUPED", "not_grouped")):
        sites = [i for i, line in enumerate(source) if constant in line and ("_refusal(" in line or "stop(" in line or '"reason"' in line)]
        assert sites, constant
        for i in sites:
            assert any(f'_giveUp="{code}"' in x or f'"_giveUp": "{code}"' in x for x in source[i:i + 4]), (constant, source[i])


# ---------------------------------------------------------------- T4b: every Ask reply carries a status

def test_t4b_a_meaning_lookup_reply_carries_a_status(served, eng):
    ask, _, _ = served
    out = ask(text="What does lead time mean?")
    assert out["tool"] == "semantic" and out["result"]["status"] == "term", out["result"].keys()


def test_t4b_an_answer_reply_without_a_status_is_given_one(served, eng):
    ask, _, _ = served
    eng.older, eng.give_up = {**BASE, "reason": None}, None
    out = ask()["result"]
    assert out["status"] == "refused" and out["reason"], out


# ---------------------------------------------------------------- batch 8: the review of the rescue

def test_i1_a_give_up_flag_of_an_earlier_call_never_reaches_a_later_grounded_reply(answer_pg, monkeypatch):
    flags = {"giveUp": "condition_gap"}                          # what the first call of a retry left behind
    ws = load_workspace(FIN)
    result = ap.answer("How many accounts were active between 1 July and 30 September 2026?", ws,
                       {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}, database=answer_pg, chunks=Index({}),
                       entity_keys=EntityKeys(ws), chat=Script([plan(measure="metric/active_accounts", time=["D1"])]), flags=flags)
    assert result["refusalReason"] == "period outside the data" and flags == {}, (flags, result)


def test_i1_a_stale_give_up_of_a_first_call_does_not_rescue_the_second_reply(served, eng, rescue, monkeypatch):
    ask, _, _ = served
    monkeypatch.setattr(ap, "answer", REAL_ANSWER)               # the real `answer`, which clears the flag at its start
    seen = {"n": 0}

    def inner(ctx, question, workspace, principal, chat):
        seen["n"] += 1
        eng.calls.append(("direct", question))
        if seen["n"] == 1:                                      # the first call gives up: a clarification that names a condition gap
            return {**ap._refusal(ctx, "clarify", "x"), "_giveUp": "condition_gap"}
        return ap._refusal(ctx, "refused", NOT_STATED["reason"], refusalReason="no supported answer")      # the second is grounded
    monkeypatch.setattr(ap, "_answer", inner)
    monkeypatch.setattr(ask_actions, "_latest_date", lambda *a, **k: datetime.date(2026, 11, 6))
    out = ask(text="How many orders last year?")["result"]
    assert seen["n"] == 2 and who(eng) == ["direct", "direct"] and out["reason"] == NOT_STATED["reason"], (seen, eng.calls, out)


def test_i2_a_model_that_cannot_be_reached_keeps_its_old_reply_with_every_switch_off(answer_pg, on):
    from semantic_pipeline_v2.interpreter import ChatMiss
    from test_answer_verify import PRIVATE, read
    flags = {}
    chat = Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[read(("private", "private"), measure="customers")],
                matches=[ChatMiss("a prompt that was never recorded")])
    result = verify_ask(answer_pg, FIN, "how many private customers?", chat, flags=flags)
    assert result["refusalReason"] == "model unavailable" and "could not be reached" in result["reason"], result
    assert flags == {}, flags


@pytest.mark.parametrize("which", ["unknown_party", "period_outside", "no_document"])
def test_grounded_refusals_of_the_real_answer_path_carry_no_give_up_code(answer_pg, which):
    flags = {}
    if which == "unknown_party":
        ws, who_, q = load_workspace(FIN), {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}, "What is the recorded risk rating of Harbour Bridge Traders?"
        chat = Script([plan(measure="field/Customers/RiskRating", aggregate="value", parties=["Harbour Bridge Traders"], answer="choice")])
        docs = {}
    elif which == "period_outside":
        ws, who_ = load_workspace(FIN), {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}
        q, chat, docs = "How many accounts were active at the end of October 2027?", Script([plan(measure="metric/active_accounts", time=["D1"])]), {}
    else:
        need = {"need": "warranty length", "type": "text", "party": None, "required": True}
        docs = {"warranty": "Unrelated text about shipping."}
        ws = load_workspace(MFG)
        ws = {**ws, "sources": [*ws["sources"], {"id": "warranty", "title": "warranty", "kind": "synthetic-document"}]}
        who_, q = {"id": "a", "role": "admin", "datasets": [MFG], "withheld": []}, "How long does the warranty last from acceptance?"
        chat = Script([plan(evidence=[need], answer="text")], [{"found": [], "supporting": [], "summary": ""}])
    result = ap.answer(q, ws, who_, database=answer_pg, chunks=Index(docs), entity_keys=EntityKeys(ws), chat=chat, flags=flags)
    assert result["status"] in ("refused", "clarify") and flags == {}, (which, flags, result)


def test_grounded_withheld_refusal_of_the_real_answer_path_carries_no_give_up_code(answer_pg):
    import test_ask_access as acc
    whole, view = acc.views()
    flags = {}
    result = ap.answer("How many customers on 6 November 2026?", view, acc.RESTRICTED, database=answer_pg, chunks=Index({}),
                       entity_keys=EntityKeys(whole), chat=Script([plan(measure=acc.CUSTOMERS, time=["D1"])]), flags=flags)
    assert result["refusalReason"] == "source withheld" and flags == {}, (flags, result)


def test_m1_m2_a_failed_rewrite_is_not_rescued_with_a_definition_and_never_routes_to_a_tool(served, eng, rescue, no_rewrite):
    ask, _, _ = served
    out = ask(text="What does lead time mean?")                   # the rules would route this to the meaning lookup
    assert out["tool"] == "answer" and who(eng) == ["loop"] and out["result"]["status"] == "answered", (eng.calls, out)
    eng.calls.clear()
    clicked = ask(text="How many orders?", hint=True, definition="metric/sales_order_count")["result"]
    assert who(eng) == [] and clicked["reason"] == ui_lang.refusal("x", MFG)["reason"], (eng.calls, clicked)


def test_m5_a_crash_of_the_summary_path_is_rescued_and_keeps_its_own_model_calls(served, eng, rescue, monkeypatch):
    from semantic_pipeline_v2 import ask_trace, doc_db_route
    ask, chat, _ = served
    monkeypatch.setenv("V2_DOC_DB_SUMMARY", "1")
    chat.route = {"path": "summary", "why": "because"}

    def crash(req, principal, writer, dataset, body, question, clock):
        eng.calls.append(("summary", question))
        ask_trace.count("modelCalls")
        ask_trace.count("modelCalls")
        raise RuntimeError("the summary route broke")
    monkeypatch.setattr(doc_db_route, "route", crash)
    out = ask()["result"]
    assert who(eng) == ["summary", "loop"] and out["conclusion"] == 7, eng.calls
    usage = out["agent"]["usage"]
    assert usage["rescue"] == "loop" and usage["summaryRouteCalls"] == 2, usage


def test_m5_without_the_rescue_a_summary_crash_is_raised_as_before(served, eng, monkeypatch):
    from semantic_pipeline_v2 import doc_db_route
    ask, chat, _ = served
    monkeypatch.setenv("V2_DOC_DB_SUMMARY", "1")
    chat.route = {"path": "summary", "why": "because"}
    monkeypatch.setattr(doc_db_route, "route", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("broke")))
    with pytest.raises(Exception):          # the server drops the connection on an unhandled crash, as it always did
        ask()
    assert who(eng) == []


# ---------------------------------------------------------------- batch 9: live findings of 13 December

def test_f1_a_500_of_direct_then_a_loop_refusal_is_the_loops_refusal_with_http_200(served, eng, rescue):
    ask, _, _ = served
    eng.older, eng.give_up, eng.loop = ask_actions._Refusal(500, "boom"), None, LOOP_REFUSAL
    out = ask(status=200)["result"]
    assert who(eng) == ["direct", "loop"] and out["status"] == "refused" and out["reason"] == LOOP_REFUSAL["reason"], (eng.calls, out)


def test_f1_a_500_of_direct_then_a_loop_that_broke_is_a_failed_refusal_with_http_200(served, eng, rescue):
    ask, _, _ = served
    eng.older, eng.give_up, eng.loop = ask_actions._Refusal(500, "boom"), None, RuntimeError("the loop broke too")
    out = ask(status=200)["result"]
    assert who(eng) == ["direct", "loop"] and out["status"] == "refused" and out["reason"], (eng.calls, out)
    assert out["agent"]["usage"]["rescue"] == "kept", out["agent"]["usage"]


def test_f1_a_crash_of_direct_then_an_unusable_clarification_is_returned_not_the_crash(served, eng, rescue):
    ask, _, _ = served
    eng.older, eng.give_up, eng.loop = RuntimeError("direct broke"), None, ONE_HINT
    out = ask(status=200)["result"]
    assert out["status"] == "clarify" and out["agent"]["usage"]["rescue"] == "kept", out


def test_f1_with_the_rescue_off_a_500_and_a_loop_that_breaks_is_the_500_as_today(served, eng):
    ask, _, _ = served
    eng.older, eng.give_up, eng.loop = ask_actions._Refusal(500, "boom"), None, RuntimeError("the loop broke too")
    ask(status=500)
    assert who(eng) == ["direct", "loop"]
    eng.calls[:] = []
    eng.loop = LOOP_REFUSAL                                       # R3: the older loop's reply is returned, rescue or not
    assert ask(status=200)["result"]["reason"] == LOOP_REFUSAL["reason"]


@pytest.fixture
def limited_loop(monkeypatch):
    """The older loop path (the understand agent and the main agent) behind the router, with the rescue switch as given by the test."""
    from semantic_pipeline_v2.metric_sql import SourceWithheld  # noqa: F401
    from pydantic_ai.exceptions import ModelHTTPError, ModelRateLimitError
    from pydantic_ai.models.function import FunctionModel
    from test_ask_agent_loop import OK, Script as LoopScript, understood

    waits = []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(loop, "_sleep", sleep)
    monkeypatch.setattr(loop, "RETRY_WAITS", (0.01, 0.01, 0.01, 0.01))
    monkeypatch.setenv("V2_ASK_PLAN", "0")

    class Limited(LoopScript):
        def __init__(self, fail_on, *steps):
            super().__init__(*steps)
            self.fail_on, self.tries = set(fail_on), 0

        def __call__(self, messages, info):
            self.tries += 1
            if self.tries in self.fail_on:
                raise ModelHTTPError.for_category(ModelRateLimitError, status_code=429, model_name="m")
            return super().__call__(messages, info)

    def run(answer_pg, fail_on):
        s, plan_, value = _answered(answer_pg)
        script = Limited(fail_on, understood(), ("answer", {"value_from": "F1", "sentence": f"{value} customers.", "facts": ["F1"],
                                                           "citations": [], "assumed": []}), OK)
        out = loop.run(s, "How many customers in segment Private on the latest date?", [], model=FunctionModel(script))
        return out, script, waits
    return run


def test_f2_with_the_rescue_on_the_router_loop_retries_a_429_of_the_understand_and_of_the_main_agent(answer_pg, limited_loop, monkeypatch):
    for name, value in (("V2_ASK_AGENT", "1"), ("V2_ASK_ROUTE", "one"), ("V2_ASK_RESCUE", "1")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("V2_ASK_LOOP", raising=False)
    out, script, waits = limited_loop(answer_pg, {1, 3})          # the 1st request is the understand agent's, the 3rd the main agent's
    assert out["kind"] == "answer" and out["usage"]["retries"] == 2 and len(waits) == 2, (out, waits)


def test_f2_with_the_rescue_off_nothing_is_retried(answer_pg, limited_loop, monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT", "1")
    for name in ("V2_ASK_RESCUE", "V2_ASK_LOOP"):
        monkeypatch.delenv(name, raising=False)
    out, script, waits = limited_loop(answer_pg, {3})             # the main agent's first request is limited
    assert out["kind"] == "refuse" and "retries" not in out["usage"] and waits == [], (out, waits)
