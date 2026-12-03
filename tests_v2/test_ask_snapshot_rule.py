"""K2 (plan 2026-12-02, weakness W3): a table the model DECLARES as kept per business date (its one date field carries
the concept snapshot_date and is part of its primary key) is read on the latest business date of the workspace's batch
when the person states no date, in every engine: the older path, the loop's query and lookup. The reply says so under
"Assumed" with the one fixed note. A stated date is used as stated; a period or a change across dates is not forced to
one date; a measure's own rule (required_filters single_value) is unchanged. Fake models, real SQL, synthetic data."""
import json

import pytest
from pathlib import Path

from pydantic_ai.models.function import FunctionModel

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.extracted_fields import mask_extracted
from semantic_pipeline_v2.metric_sql import query_field
from test_answer_plan import FIN, MFG, Script as PlanScript, plan, run
from test_ask_agent_loop import CUSTOMERS, OK, Script, session, understood

RM = "field/Customer_RM_Relationship/RMID"
CUST = "field/Customer_RM_Relationship/CustomerID"
ASKED = "Who is the primary relationship manager of customer CUST00040?"      # RM001, RM001, RM003 on the three dates
LATEST, NOTE = "2026-11-06", ap.NOTE_LATEST.format(day=ap._spoken("2026-11-06"))
WHO = {"measure": RM, "aggregate": "value", "filters": [{"field": CUST, "value": "CUST00040"}]}
CONDITION = [{"text": "CUST00040", "english": "CUST00040"}]


# ---------------------------------------------------------------- the declaration, one shared function

def test_k2_the_declaration_decides_and_names_no_dataset_table_or_field():
    import inspect
    from semantic_pipeline_v2.metric_sql import snapshot_field
    defs = [{"kind": "dataset", "source_id": "x/dataset/T_Day", "source_metadata": {"name": "T_Day", "primary_key": ["Day", "Id"]}}]
    for c, time, cid in (("Id", False, None), ("Day", True, "snapshot_date")):
        defs.append({"kind": "field", "id": f"x:field/T_Day/{c}", "source_id": f"x/field/T_Day/{c}", "concept_id": cid,
                     "source_metadata": {"dimension": {"is_time": time}}})
    assert snapshot_field(defs, "T_Day") == "Day"
    defs[0]["source_metadata"]["primary_key"] = ["Id"]                       # the date field outside the primary key
    assert snapshot_field(defs, "T_Day") is None
    defs[0]["source_metadata"]["primary_key"] = ["Day", "Id"]
    defs[2]["concept_id"] = "order_date"                                    # a date in the key, not a snapshot date
    assert snapshot_field(defs, "T_Day") is None
    body = inspect.getsource(snapshot_field)
    assert not [n for n in ("BusinessDate", "SourceBatch", "Customers", "finance", "CustomerID") if n in body]


# ---------------------------------------------------------------- K2-1, K2-2, K2-3: the loop's query

def test_k2_1_a_field_read_with_no_date_reads_the_latest_date_and_says_so(answer_pg):
    s = session(answer_pg, ASKED)
    out = s.query(WHO)
    assert "error" not in out and "needs" not in out, out
    assert out["value"] == "RM003" and out["filters"]["BusinessDate"] == LATEST, out
    fact = s.facts[out["id"]]
    assert fact["assumed"] == {"BusinessDate": LATEST} and fact["assumedNote"] == NOTE


def test_k2_2_a_stated_date_is_used_as_stated_with_no_assumed_note(answer_pg):
    s = session(answer_pg, "Who was the primary relationship manager of customer CUST00040 on 4 November 2026?")
    out = s.query({**WHO, "time": "4 November 2026"})
    assert out["value"] == "RM001" and out["filters"]["BusinessDate"] == "2026-11-04", out
    assert "assumed" not in s.facts[out["id"]] and not s.ctx.assumed


def test_k2_3_a_table_without_the_declaration_reads_as_before(answer_pg):
    s = session(answer_pg, "What is the total due of purchase order 2?", dataset=MFG)
    field, key = "field/Purchasing_PurchaseOrderHeader/TotalDue", "field/Purchasing_PurchaseOrderHeader/PurchaseOrderID"
    out = s.query({"measure": field, "aggregate": "value", "filters": [{"field": key, "value": "2"}]})
    assert "error" not in out, out
    fact = s.facts[out["id"]]
    assert "assumed" not in fact and not s.ctx.assumed and not s.ctx.assumed_filters
    ctx = s.ctx
    before = query_field(ctx.ws, ctx.by_short[field]["id"], [ap.Filter(field="PurchaseOrderID", op="=", value="2")], ctx.db)
    assert fact["sql"] == before["sql"] and out["value"] == before["value"]


# ---------------------------------------------------------------- K2-4, K2-5: the older path, and the measure pinned

def test_k2_4_the_older_path_reads_one_field_on_the_latest_date_with_the_same_note(answer_pg):
    result = run(answer_pg, FIN, ASKED, PlanScript([plan(measure=RM, aggregate="value",
                                                         filters=[{"field": CUST, "value": "CUST00040"}])]))
    assert result["status"] == "answered", result.get("reason")
    assert result["conclusion"] == "RM003" and result["facts"][0]["filters"]["BusinessDate"] == LATEST
    assert result["assumed"] == [NOTE] and result["facts"][0]["assumed"] == {"BusinessDate": LATEST}


STATE_NONKEY = ("Which currency does customer CUST00051 hold accounts in?",
                {"measure": "field/Accounts/Currency", "aggregate": "value",
                 "filters": [{"field": "field/Accounts/CustomerID", "value": "CUST00051"}]})   # accounts kept on 5 Nov only


def test_k2_4_a_record_absent_on_the_latest_date_is_said_with_that_date(answer_pg):
    # a STATE table (its records repeat across dates) read by a filter that is not its key, no row on the latest date:
    # refused, with the latest date said (fix round 3: an event table reads as before K2)
    result = run(answer_pg, FIN, STATE_NONKEY[0], PlanScript([plan(**STATE_NONKEY[1])]))
    assert result["status"] == "refused" and LATEST in result["reason"] and "latest business date" in result["reason"], result


def test_k2_5_a_measure_with_a_required_business_date_is_unchanged_in_both_engines(answer_pg):
    older = run(answer_pg, FIN, "How many customers do we have?", PlanScript([plan(measure=CUSTOMERS)]))
    assert older["status"] == "answered" and older["facts"][0]["filters"]["BusinessDate"] == LATEST
    assert older["assumed"] == [NOTE]
    s = session(answer_pg, "How many customers do we have?")
    out = s.query({"measure": CUSTOMERS})
    assert out.get("needs") == "business date" and out["latest"] == LATEST and not s.facts, out


# ---------------------------------------------------------------- K2-6: a period or a change is not forced

def test_k2_6_a_period_or_a_change_across_dates_is_not_forced_to_one_date(answer_pg):
    s = session(answer_pg, "Who was the relationship manager of customer CUST00040 from 4 November 2026 to 6 November 2026?")
    out = s.query({**WHO, "time": "4 November 2026 to 6 November 2026"})
    assert "error" in out and not s.ctx.assumed, out              # several values over the period: asked, as before
    s = session(answer_pg, "Has the relationship manager of customer CUST00040 changed?")
    out = s.query(WHO)
    assert "error" in out and not s.ctx.assumed, out
    ranged = s.query({**WHO, "aggregate": "range"})
    assert "error" not in ranged and not s.ctx.assumed, ranged
    older = run(answer_pg, FIN, "Has the relationship manager of customer CUST00040 changed?", PlanScript([plan(
        measure=RM, aggregate="value", filters=[{"field": CUST, "value": "CUST00040"}])]))
    assert older["status"] != "answered" and not older.get("assumed"), older


# ---------------------------------------------------------------- K2-7, K2-9: the scripted loop

DATE_CLARIFY = ("clarify", {"question": "Which business date do you mean?", "about": "period", "choices": [
    {"label": "4 November 2026", "value": "2026-11-04", "reply": f"{ASKED} On 4 November 2026."},
    {"label": "6 November 2026", "value": LATEST, "reply": f"{ASKED} On 6 November 2026."}]})


@pytest.fixture
def loop_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")      # the loop's turns are scripted; the plan step has its own test


def _loop(pg, *steps):
    s = session(pg, ASKED)
    script = Script(understood(concepts=["primary relationship manager"], conditions=CONDITION),
                    ("tool", "query", {"plan": WHO}), *steps)
    return loop.run(s, ASKED, [], model=FunctionModel(script)), script


def test_k2_7_a_date_clarification_of_the_model_ends_in_the_answer_on_the_assumed_date(answer_pg, loop_only):
    out, script = _loop(answer_pg, DATE_CLARIFY)
    assert out["kind"] == "answer", out
    assert out["conclusion"] == "RM003" and out["assumed"] == [NOTE], out
    assert out["facts"][0]["assumed"] == {"BusinessDate": LATEST} and "assumedNote" not in out["facts"][0]
    assert script.requests == 3                                    # understand, query, the clarification: no new call


def test_k2_9_a_scripted_answer_uses_no_more_model_requests_and_says_the_date(answer_pg, loop_only):
    answer = ("answer", {"value_from": "F1", "facts": ["F1"], "citations": [], "assumed": [], "sentence": "RM003."})
    out, script = _loop(answer_pg, answer, OK)
    assert out["kind"] == "answer" and out["assumed"] == [NOTE], out
    assert script.requests == 4 and out["usage"]["modelCalls"] == 4   # understand, query, answer, evaluator


def test_k2_7_a_clarification_about_something_else_stands(answer_pg, loop_only):
    other = ("clarify", {"question": "Which relationship type do you mean?", "about": "value", "choices": [
        {"label": "Primary RM", "value": "Primary RM", "reply": f"{ASKED} Primary RM."}]})
    s = session(answer_pg, ASKED)
    s.offered.add("Primary RM")
    script = Script(understood(concepts=["primary relationship manager"], conditions=CONDITION),
                    ("tool", "values_of", {"field": "field/Customer_RM_Relationship/RelationshipType"}),
                    ("tool", "query", {"plan": WHO}), other)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert out["kind"] == "clarify", out


def test_k2_9_the_plan_step_answers_on_the_latest_date_in_three_requests(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "1")
    s = session(answer_pg, ASKED)
    script = Script(understood(concepts=["primary relationship manager"], conditions=CONDITION), ("plan", {"plan": WHO}), OK)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["usage"]["path"] == "plan", out
    assert out["conclusion"] == "RM003" and out["assumed"] == [NOTE], out
    assert script.requests == 3                                    # understand, plan, evaluator


# ---------------------------------------------------------------- K2-8: restricted and masking readers

def test_k2_8_a_restricted_reader_reads_no_date_and_a_masking_reader_gets_the_fixed_note(answer_pg):
    s = session(answer_pg, ASKED)
    for src in s.ws["sources"]:
        if src.get("kind") == "workbook":       # as access.project_workspace marks a withheld workbook
            s.principal["withheld"].append(src["id"])
            src.clear()
            src.update(id=s.principal["withheld"][-1], title="workbook", kind="workbook", access="withheld")
    out = s.query(WHO)
    assert "error" in out and not s.ctx.assumed and LATEST not in json.dumps(out), out
    s = session(answer_pg, ASKED)
    s.masked = lambda text: str(text).replace("CUST00040", "CUST*****")
    out = s.query(WHO)
    assert s.facts[out["id"]]["assumedNote"] == NOTE and mask_extracted(NOTE) == NOTE and s.masked(NOTE) == NOTE


# ---------------------------------------------------------------- fix round 1 (independent review, 3 December)

SNAP = "field/Customer_RM_Relationship/BusinessDate"
TYPE = "field/Customer_RM_Relationship/RelationshipType"


def test_f2_a_date_clarification_stands_when_another_part_of_the_question_needs_a_date(answer_pg, loop_only):
    asked = "Who is the relationship manager of customer CUST00040 and how many customers do we have?"
    s = session(answer_pg, asked)
    script = Script(understood(concepts=["relationship manager", "customers"], conditions=CONDITION),
                    ("tool", "query", {"plan": WHO}), ("tool", "query", {"plan": {"measure": CUSTOMERS}}), DATE_CLARIFY)
    out = loop.run(s, asked, [], model=FunctionModel(script))
    assert out["kind"] == "clarify", out


def test_f2_a_date_clarification_stands_when_the_session_holds_two_facts(answer_pg, loop_only):
    s = session(answer_pg, ASKED)
    s.offered.add("Primary RM")
    kind = {"measure": TYPE, "aggregate": "value", "filters": [{"field": CUST, "value": "CUST00040"}]}
    script = Script(understood(concepts=["primary relationship manager"], conditions=CONDITION),
                    ("tool", "query", {"plan": WHO}), ("tool", "query", {"plan": kind}), DATE_CLARIFY)
    out = loop.run(s, ASKED, [], model=FunctionModel(script))
    assert len(s.facts) == 2 and out["kind"] == "clarify", out


def test_f3_a_date_written_as_a_filter_on_the_snapshot_field_is_read_as_stated(answer_pg):
    # validate_plan refuses this shape in both engines today; the rule must not override it if a plan carries it
    s = session(answer_pg, "Who was the primary relationship manager of customer CUST00040 on 2026-11-04?")
    got = s.checked(WHO)
    dated = {**got["plan"], "filters": [*got["plan"]["filters"], {"field": SNAP, "op": "=", "value": "2026-11-04"}]}
    facts = ap._all_facts(s.ctx, dated, got["offers"])
    assert facts[0]["value"] == "RM001" and not s.ctx.assumed, facts


def test_f3_a_date_the_question_states_and_the_plan_left_out_gets_no_note(answer_pg):
    s = session(answer_pg, "Who was the primary relationship manager of customer CUST00040 on 4 November 2026?")
    out = s.query(WHO)
    assert not s.ctx.assumed and NOTE not in json.dumps(out), out
    older = run(answer_pg, FIN, "Who was the primary relationship manager of customer CUST00040 on 4 November 2026?",
                PlanScript([plan(measure=RM, aggregate="value", filters=[{"field": CUST, "value": "CUST00040"}])]))
    assert not older.get("assumed"), older


def test_decision_min_max_avg_of_one_snapshot_table_read_the_latest_date(answer_pg):
    s = session(answer_pg, ASKED)
    out = s.query({**WHO, "aggregate": "min"})
    assert out.get("value") == "RM003" and out["filters"]["BusinessDate"] == LATEST, out      # not RM001 of an old date
    assert s.facts[out["id"]]["assumedNote"] == NOTE
    older = run(answer_pg, FIN, ASKED, PlanScript([plan(measure=RM, aggregate="max", filters=[{"field": CUST, "value": "CUST00040"}])]))
    assert older["status"] == "answered" and older["assumed"] == [NOTE], older.get("reason")


def test_decision_a_stated_range_and_the_range_aggregate_are_untouched(answer_pg):
    s = session(answer_pg, "What was the lowest relationship manager ID of customer CUST00040 from 4 November 2026 to 6 November 2026?")
    out = s.query({**WHO, "aggregate": "min", "time": "4 November 2026 to 6 November 2026"})
    assert out.get("value") == "RM001" and not s.ctx.assumed, out
    s = session(answer_pg, ASKED)
    out = s.query({**WHO, "aggregate": "range"})
    assert "error" not in out and not s.ctx.assumed, out


def test_f6_over_time_words_in_both_chinese_scripts_and_english():
    for q in ("客戶的經理有變化嗎", "有沒有變更", "歷史經理", "趨勢", "Who was the previous manager?",
              "Was it ever another manager?", "Who has managed it since 2025?", "Who used to manage it?"):
        assert ap._OVER_TIME.search(q), q


def test_f7_the_refusal_names_the_entity_type_not_a_table_fragment(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
    result = run(answer_pg, FIN, STATE_NONKEY[0], PlanScript([plan(**STATE_NONKEY[1])]))
    assert "record of Account " in result["reason"] and "record of account " not in result["reason"], result["reason"]


def test_n3_without_the_ontology_switch_the_refusal_names_the_record_kind(answer_pg, monkeypatch):
    monkeypatch.delenv("V2_ASK_ONTOLOGY", raising=False)
    result = run(answer_pg, FIN, STATE_NONKEY[0], PlanScript([plan(**STATE_NONKEY[1])]))
    assert "record of account with this key" in result["reason"], result["reason"]


# ---------------------------------------------------------------- fix round 2: the record's own latest date (user, 3 December)
# fix round 3: on a STATE table (records repeat across dates, `rows_repeat`); an event table reads as before K2

ACC, ACC_NR = "field/Accounts/Currency", "field/Accounts/AccountNumber"
EARLY, LATE = "1234567833459910", "MY-CA-00040-3"     # account kept on 4 November only (JPY); kept on 6 November (HKD)
HELD = getattr(ap, "NOTE_RECORD_LATEST", "")
CARD, CARD_ID, CARD_ACCOUNT = "field/CreditCard_Txn/Amount", "field/CreditCard_Txn/TransactionID", "field/CreditCard_Txn/AccountNumber"


def _acc(nr):
    return {"measure": ACC, "aggregate": "value", "filters": [{"field": ACC_NR, "value": nr}]}


def _older(pg, question, the_plan, principal=None):
    chat = PlanScript([plan(**the_plan)])
    return run(pg, FIN, question, chat, principal=principal), chat


def test_r2_the_sentence_is_fixed_and_has_a_chinese_entry():
    from test_i18n_server_text import dictionary, shape
    assert HELD == "No date was given, so the latest business date that holds this record was used: {day}."
    assert shape(HELD) in {shape(k) for k in dictionary()}


def test_r2_the_older_path_reads_the_records_own_latest_date_and_is_final(answer_pg):
    from semantic_pipeline_v2 import ask_actions
    result, chat = _older(answer_pg, f"Which currency is account {EARLY} in?", _acc(EARLY))
    assert result["status"] == "answered", result.get("reason")
    assert result["conclusion"] == "JPY" and result["facts"][0]["filters"]["BusinessDate"] == "2026-11-04"
    assert result["assumed"] == [HELD.format(day=ap._spoken("2026-11-04"))] and NOTE not in result["assumed"]
    assert len(chat.calls) == 1 and ask_actions._fallback(result) is None      # one plan call; final, no loop


def test_r2_the_loop_reads_the_records_own_latest_date_in_four_requests(answer_pg, loop_only):
    asked = f"Which currency is account {EARLY} in?"
    s = session(answer_pg, asked)
    answer = ("answer", {"value_from": "F1", "facts": ["F1"], "citations": [], "assumed": [], "sentence": "JPY."})
    script = Script(understood(concepts=["account currency"], conditions=[{"text": EARLY, "english": EARLY}]),
                    ("tool", "query", {"plan": _acc(EARLY)}), answer, OK)
    out = loop.run(s, asked, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["assumed"] == [HELD.format(day=ap._spoken("2026-11-04"))], out
    assert out["facts"][0]["filters"]["BusinessDate"] == "2026-11-04" and script.requests == 4


def test_r2_a_record_present_on_the_latest_date_keeps_the_latest_date_note(answer_pg):
    result, _ = _older(answer_pg, f"Which currency is account {LATE} in?", _acc(LATE))
    assert result["status"] == "answered" and result["conclusion"] == "HKD" and result["assumed"] == [NOTE], result


def test_r3_a_non_key_read_on_an_event_table_answers_as_before(answer_pg):
    account = "1234567833459910"      # its one card transaction is dated 4 November
    result, _ = _older(answer_pg, f"What is the card amount of account {account}?", {
        "measure": CARD, "aggregate": "value", "filters": [{"field": CARD_ACCOUNT, "value": account}]})
    assert result["status"] == "answered" and result["conclusion"] == 23730.13, result.get("reason")
    assert not result.get("assumed") and "BusinessDate" not in result["facts"][0]["filters"]


@pytest.mark.parametrize("aggregate,value", [("max", 48395.26), ("min", 472.5)])
def test_r3_min_max_over_an_event_table_read_every_date_with_no_note(answer_pg, aggregate, value):
    s = session(answer_pg, "What is the largest card transaction amount?")
    out = s.query({"measure": CARD, "aggregate": aggregate})
    assert out.get("value") == value and not s.ctx.assumed and "BusinessDate" not in out["filters"], out
    older, _ = _older(answer_pg, "What is the largest card transaction amount?", {"measure": CARD, "aggregate": aggregate})
    assert older["conclusion"] == value and not older.get("assumed"), older


def test_r3_avg_over_an_event_table_reads_every_date_with_no_note(answer_pg):
    s = session(answer_pg, "What is the average card transaction amount?")
    out = s.query({"measure": CARD, "aggregate": "avg"})
    assert round(out.get("value"), 2) == 21909.71 and not s.ctx.assumed, out


def test_r3_max_over_a_state_table_reads_the_latest_date_with_the_note(answer_pg):
    older, _ = _older(answer_pg, ASKED, {"measure": RM, "aggregate": "max", "filters": [{"field": CUST, "value": "CUST00040"}]})
    assert older["status"] == "answered" and older["assumed"] == [NOTE], older.get("reason")
    assert older["facts"][0]["filters"]["BusinessDate"] == LATEST


def test_r2_a_record_on_no_date_says_no_record_with_this_key_exists(answer_pg):
    s = session(answer_pg, "Which currency is account 9999999999999999 in?")
    out = s.query(_acc("9999999999999999"))
    assert "error" in out and "no record" in out["error"] and HELD.split(":")[0] not in json.dumps(out), out


def test_r2_a_stated_date_is_never_replaced(answer_pg):
    s = session(answer_pg, f"Which currency was account {EARLY} in on 6 November 2026?")
    out = s.query({**_acc(EARLY), "time": "6 November 2026"})
    assert "error" in out and not s.ctx.assumed, out          # the record is not kept on the stated date


def test_r2_a_withheld_table_gives_no_date_and_a_masking_reader_gets_the_sentence_unchanged(answer_pg):
    s = session(answer_pg, f"Which currency is account {EARLY} in?")
    for src in s.ws["sources"]:
        if src.get("kind") == "workbook":
            s.principal["withheld"].append(src["id"])
            src.clear()
            src.update(id=s.principal["withheld"][-1], title="workbook", kind="workbook", access="withheld")
    out = s.query(_acc(EARLY))
    assert "error" in out and not s.ctx.assumed and "2026-11-04" not in json.dumps(out), out
    s = session(answer_pg, f"Which currency is account {EARLY} in?")
    s.masked = lambda text: str(text).replace(EARLY, "1234************")
    out = s.query(_acc(EARLY))
    note = s.facts[out["id"]]["assumedNote"]
    assert note == HELD.format(day=ap._spoken("2026-11-04")) and mask_extracted(note) == note and s.masked(note) == note


class _Kept:
    """Lookup's fake database: customer C00042 is kept up to `kept` (None: on no date); the batch's latest is 5 Nov."""

    def __new__(cls, kept, rows):
        from test_ask_lookup_round2 import Dated

        class Kept(Dated):
            def sql(self, text, **params):
                if text.startswith("SELECT COALESCE(MAX(") and "customerid = 'C00042'" in text:
                    self.seen.append(text)
                    return kept or ""
                return super().sql(text, **params)
        return Kept(rows)


@pytest.fixture
def lookup_defs(monkeypatch):
    import test_ask_lookup as tl
    monkeypatch.setattr(ap, "_list_metric_defs", lambda db, dataset: tl.DEFS[dataset])
    monkeypatch.setattr(ap, "loaded_tables", lambda db, dataset: None)
    return tl


def test_r2_lookup_uses_the_same_rule_for_a_record_absent_on_the_latest_date(lookup_defs):
    db = _Kept("2026-11-04", [{"a1": "Retail"}])
    s = lookup_defs.session("Which segment is customer C00042 in?", db, dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert "error" not in out, out
    assert "customers.businessdate = '2026-11-04'" in " ".join(db.records()[0].split())
    assert s.facts[out["facts"][0]["id"]]["assumedNote"] == HELD.format(day=ap._spoken("2026-11-04"))


def test_r3_lookup_on_the_records_own_date_with_no_row_says_that_date_not_the_latest(lookup_defs):
    from semantic_pipeline_v2.ask_agent import tools
    s = lookup_defs.session("Which segment is customer C00042 in?", _Kept("2026-11-04", []), dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert out["error"] == tools.LOOKUP_NONE_ON.format(entity="Customer", day="2026-11-04"), out


def test_r3_lookup_of_a_record_on_no_date_says_no_record_with_this_key(lookup_defs):
    from semantic_pipeline_v2.ask_agent import tools
    s = lookup_defs.session("Which segment is customer C00042 in?", _Kept(None, []), dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert out["error"] == tools.LOOKUP_NONE.format(entity="Customer"), out
