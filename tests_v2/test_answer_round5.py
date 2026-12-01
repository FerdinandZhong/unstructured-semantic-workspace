"""Ask round 5 (24 November 2026, night). A live probe with new wordings on port 8298 (three runs each) found wrong or
unstable answers. The plans below are the raw shapes those runs returned (fake model, real SQL). Each test states one
mechanism: a check of the plan against the question, a value code computes, or a record a cited passage links to."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import periods
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import ADMIN, FIN, MFG, Index, Script, plan, run

ORDERS, REVENUE = "metric/sales_order_count", "metric/sales_line_revenue"
CUSTOMERS = "metric/customers_on_business_date"
TERRITORY = "field/Sales_SalesOrderHeader/TerritoryID"
ORDERED = "field/Sales_SalesOrderHeader/OrderDate"


def raw(**kw):
    return json.dumps(kw)


def run_links(pg, dataset, question, chat, docs, links, ws=None, principal=None):
    ws = ws or load_workspace(dataset)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in docs)]}
    return ap.answer(question, ws, principal or ADMIN(dataset), database=pg, chunks=Index(docs), links=lambda: links,
                     entity_keys=EntityKeys(ws), chat=chat)


# ---------------------------------------------------------------- feature: a cited passage's entity key shows its record

CASINO = {"form": 'LegalName = "GREAT GAMBLER" CasinoRelatedSuspiciousIndicators reported by the casino operator',
          "memo": "The quarterly review covered the branch network."}
NAME = {"need": "name of the customer reported by the Casino operator", "type": "text", "party": None, "required": True}
CASINO_Q = "name of the customers, who was reported by the Casino operator"


def casino(pg, links, **kw):
    chat = Script([plan(answer="text", evidence=[NAME])],
                  [{"found": [{"need": 1, "clause": 1, "value": "GREAT GAMBLER"}], "supporting": [], "summary": ""}])
    return run_links(pg, FIN, CASINO_Q, chat, {"form": CASINO["form"]}, links, **kw)


KEY = "Customers.CustomerID=CUST00003"
KEYED = [{"source_id": "form", "chunk_id": "c-form", "status": "corrected", "notes": {"identityApproved": KEY},    # a person approved this identity
          "entity_keys": [{"key": "Customers.CustomerID=CUST00003", "how": "stated"}]}]


def test_feature_a_cited_passage_with_an_entity_key_shows_its_record_as_database_facts(answer_pg):
    result = casino(answer_pg, KEYED)
    assert result["status"] == "answered" and result["conclusion"] == "GREAT GAMBLER", result.get("reason")
    by = {f["definition"].rsplit("/", 1)[-1]: f for f in result["facts"]}
    assert {"CustomerSegment", "RiskRating", "CountryOfOperation"} <= set(by), list(by)
    assert (by["CustomerSegment"]["value"], by["RiskRating"]["value"], by["CountryOfOperation"]["value"]) == ("Private", "Medium", "SG")
    for fact in result["facts"]:      # the key and the latest snapshot that holds the record are stated on each fact
        assert fact["filters"]["CustomerID"] == "CUST00003" and fact["filters"]["BusinessDate"] == "2026-11-06", fact["filters"]
        assert "/Customers/" in fact["definition"] and fact["sql"]
    assert len(result["facts"]) <= ap.MAX_RECORD_FIELDS


def test_feature_no_key_on_a_cited_passage_adds_no_fact(answer_pg):
    assert casino(answer_pg, [])["facts"] == []
    other = [{**KEYED[0], "chunk_id": "c-memo", "source_id": "memo"}]       # a key of a passage the answer does not cite
    assert casino(answer_pg, other)["facts"] == []
    rejected = [{**KEYED[0], "status": "rejected"}]
    assert casino(answer_pg, rejected)["facts"] == []


def test_feature_a_withheld_workbook_shows_no_record(answer_pg):
    ws = load_workspace(FIN)
    ws = {**ws, "sources": [{**s, "access": "withheld"} if s.get("kind") == "workbook" else s for s in ws["sources"]]}
    result = casino(answer_pg, KEYED, ws=ws)
    assert result["status"] == "answered" and result["facts"] == [], result["facts"]


def test_feature_at_most_a_few_records(answer_pg):
    many = [{**KEYED[0], "entity_keys": [{"key": f"Customers.CustomerID=CUST0000{i}", "how": "stated"}],
             "notes": {"identityApproved": f"Customers.CustomerID=CUST0000{i}"}} for i in range(1, 7)]
    keys = {f["filters"]["CustomerID"] for f in casino(answer_pg, many)["facts"]}
    assert 1 <= len(keys) <= ap.MAX_RECORDS, keys


def test_feature_an_identity_key_from_a_proposed_link_shows_a_line_and_no_row(answer_pg):
    # the model's CustomerID definition: "does not link to a document ... without a separately reviewed identity decision"
    result = casino(answer_pg, [{**KEYED[0], "status": "proposed", "notes": {}}])
    assert result["status"] == "answered" and result["facts"] == [], result["facts"]
    assert ap.PROPOSED_LINK.format(kind="customer", value="CUST00003") in result["caveats"], result.get("caveats")
    for status in ("degraded", "not_processed"):
        assert casino(answer_pg, [{**KEYED[0], "status": status, "notes": {}}])["facts"] == []


@pytest.mark.parametrize("case,links,row", [
    ("an approved ordinary link with the key", [{**KEYED[0], "notes": {"column": "LegalEntityType"}}], False),
    ("no notes at all", [{**KEYED[0], "notes": None}], False),
    ("the identity approved, whatever the link's status", [{**KEYED[0], "status": "proposed"}], True),
    ("the approval on another link of the cited source", [{**KEYED[0], "notes": {}}, {**KEYED[0], "chunk_id": "c-other"}], True),
    ("the approval on a rejected link", [{**KEYED[0], "notes": {}}, {**KEYED[0], "status": "rejected"}], False),
    ("the approval in another document", [{**KEYED[0], "notes": {}}, {**KEYED[0], "source_id": "memo", "chunk_id": "c-memo"}], False),
    ("the approval of another key", [{**KEYED[0], "notes": {"identityApproved": "Customers.CustomerID=CUST00004"}}], False),
    ("an inherited key", [{**KEYED[0], "entity_keys": [{"key": KEY, "how": "inherited"}]}], False),
    ("a spoken key", [{**KEYED[0], "entity_keys": [{"key": KEY, "how": "spoken"}]}], False)])
def test_feature_an_identity_key_counts_only_when_a_person_approved_that_identity(answer_pg, case, links, row):
    result = casino(answer_pg, links)
    line = ap.PROPOSED_LINK.format(kind="customer", value="CUST00003")
    assert bool(result["facts"]) is row and (line in (result.get("caveats") or [])) is not row, (case, result.get("caveats"))


def test_feature_an_identity_key_is_read_from_the_definition_text_not_the_column_name(answer_pg):
    ws = load_workspace(FIN)
    ctx = ap._Ctx("q", ws, ADMIN(FIN), answer_pg, None, None, EntityKeys(ws), None, None, None)
    assert ap._identity_key(ctx, "Customers", "CustomerID") and not ap._identity_key(ctx, "Accounts", "Currency")


def test_feature_a_non_identity_key_from_a_proposed_link_shows_the_row(answer_pg):
    docs = {"sheet": "Specification sheet for the Mountain-200 Black, 42 frame."}
    links = [{"source_id": "sheet", "chunk_id": "c-sheet", "status": "proposed",
              "entity_keys": [{"key": "Production_Product.ProductID=782", "how": "stated"}]}]
    need = {"need": "the product the sheet specifies", "type": "text", "party": None, "required": True}
    chat = Script([plan(answer="text", evidence=[need])],
                  [{"found": [{"need": 1, "clause": 1, "value": "Mountain-200 Black, 42"}], "supporting": [], "summary": ""}])
    result = run_links(answer_pg, MFG, "Which product does the specification sheet describe?", chat, docs, links)
    assert result["status"] == "answered" and result["facts"], result.get("reason")
    assert all(f["filters"]["ProductID"] == 782 or f["filters"]["ProductID"] == "782" for f in result["facts"]), result["facts"]


def test_feature_a_restricted_reader_sees_the_customer_id_masked(answer_pg):
    from semantic_pipeline_v2 import identifier_mask
    found = {"customer": {"CUST00003"}, "account": set(), "manager": set()}
    for links in (KEYED, [{**KEYED[0], "notes": {}}]):
        shown = json.dumps(identifier_mask.mask(casino(answer_pg, links), found), ensure_ascii=False)
        assert "CUST00003" not in shown and "•••• 0003" in shown


# ---------------------------------------------------------------- 1: a question that names nothing to measure

@pytest.mark.parametrize("asked", ["How are we?", "How are we doing?", "How is business going?", "How did we do in 2023?", "What's the situation lately?", "Are things okay over there?", "Give me the highlights"])
@pytest.mark.parametrize("kind", ["document", "measure"])
def test_1_a_question_that_names_nothing_is_a_clarification_whatever_the_planner_invents(answer_pg, asked, kind):
    need = {"need": "Summary of the key points", "type": "text", "party": None, "required": True}
    live = plan(answer="text", evidence=[need]) if kind == "document" else plan(measure="metric/active_accounts")
    chat = Script([live] * 2, [{"found": [{"need": 1, "clause": 1, "value": "the payment obligations"}], "supporting": [], "summary": ""}] * 2)
    result = run(answer_pg, FIN, asked, chat, docs={"call": "A summary of the key points and the payment obligations in this situation."})
    assert result["status"] == "clarify", (result["status"], result.get("conclusion"))
    assert result["hints"] and all(h.get("definition") for h in result["hints"]), result.get("hints")
    assert not result["facts"] and not result.get("citations")


def test_1_a_question_that_names_a_measure_is_planned(answer_pg):
    chat = Script([plan(measure="metric/active_accounts")])
    result = run(answer_pg, FIN, "How many accounts does the bank have?", chat)
    assert result["status"] == "answered" and len(chat.calls) == 1


# ---------------------------------------------------------------- 2: a plan that drops a condition the question states

INDIVIDUAL = {"field": "field/Customers/CustomerType", "value": "Individual"}
PRIVATE = {"field": "field/Customers/CustomerSegment", "value": "Private"}


def test_2_a_plan_that_drops_a_stated_condition_is_sent_back_once(answer_pg):
    chat = Script([plan(measure=CUSTOMERS, filters=[INDIVIDUAL]), plan(measure=CUSTOMERS, filters=[INDIVIDUAL, PRIVATE])])
    result = run(answer_pg, FIN, "how many private banking customers?", chat)
    assert len(chat.calls) == 2 and "Private" in chat.calls[1][1].rsplit("rejected", 1)[-1], chat.calls[-1][1][-400:]
    assert result["status"] == "answered" and result["facts"][0]["filters"].get("CustomerSegment") == "Private", result.get("reason")


def test_2_a_plan_that_drops_it_twice_is_a_clarification_that_names_it(answer_pg):
    chat = Script([plan(measure=CUSTOMERS, filters=[INDIVIDUAL]), plan(measure=CUSTOMERS, filters=[INDIVIDUAL])])
    result = run(answer_pg, FIN, "how many private banking customers?", chat)
    assert result["status"] == "clarify" and "Private" in result["reason"], (result["status"], result.get("conclusion"))
    assert result["hints"] and all("Private" in h["text"] for h in result["hints"]), result.get("hints")


@pytest.mark.parametrize("asked,filters,measure", [
    ("how many private banking customers?", [PRIVATE], CUSTOMERS),
    ("number of corporate customers", [{"field": "field/Customers/CustomerType", "value": "Corporate"}], CUSTOMERS),
    ("How many active accounts are there?", [], "metric/active_accounts"),
    ("How much revenue did we make in 2023?", [], REVENUE)])
def test_2_a_plan_that_keeps_every_stated_condition_is_used_at_once(answer_pg, asked, filters, measure):
    chat = Script([plan(measure=measure, filters=filters, time=["D1"] if "2023" in asked else [])])
    result = run(answer_pg, FIN if "customer" in asked or "account" in asked else MFG, asked, chat)
    assert len(chat.calls) == 1 and result["status"] == "answered", (result["status"], result.get("reason"))


# ---------------------------------------------------------------- 3: a threshold on each record's own count

@pytest.mark.parametrize("asked", ["Which customers placed more than 10 orders?", "Customers with 10 or more orders",
                                   "Show the customers that have placed at least 5 orders"])
def test_3_a_threshold_on_the_count_of_each_records_rows_is_refused_before_planning(answer_pg, asked):
    chat = Script([])
    result = run(answer_pg, MFG, asked, chat)
    assert result["status"] == "refused" and not chat.calls and result["reason"] == ap.GROUP_CONDITION, result.get("reason")


def test_3_a_threshold_on_an_identifier_is_never_answered(answer_pg):
    live = plan(measure=ORDERS, group_by="field/Sales_SalesOrderHeader/CustomerID", answer="text",
                filters=[{"field": "field/Sales_SalesOrderHeader/CustomerID", "op": "gt", "value": 10}])
    chat = Script([live, live])
    result = run(answer_pg, MFG, "List the customers who ordered more than 10 times.", chat)
    assert result["status"] != "answered", result.get("conclusion")


# ---------------------------------------------------------------- 4: two named records, which one, yes or no

def test_4_two_values_of_one_field_written_as_a_list_give_two_values(answer_pg):
    live = raw(measure=ORDERS, aggregate=None, entities=[], filters=[{"field": "Sales_SalesOrderHeader.TerritoryID", "value": ["1", "5"]},
               {"field": "Sales_SalesOrderHeader.OrderDate", "op": "between", "value": ["2024-01-01", "2024-12-31"]}],
               time=["D1"], time_field="Sales_SalesOrderHeader.OrderDate", group_by=None, answer="count", document=None,
               evidence=[], compare=None, parties=[], unsupported=None)
    result = run(answer_pg, MFG, "Orders in sales territory 1 and sales territory 5 in 2024", Script([live]))
    assert result["status"] == "answered", result.get("reason")
    text = str(result["conclusion"])
    assert "2061" in text and "180" in text and "1" in text and "5" in text, text


def test_4_which_one_has_more_names_the_record_and_both_values(answer_pg):
    live = plan(measure=ORDERS, filters=[{"field": TERRITORY, "value": "1"}, {"field": TERRITORY, "value": "5"}], time=["D1"],
                time_field=ORDERED, answer="boolean")
    asked = "Compare the number of orders in sales territory 1 and sales territory 5 in 2024 and state which one has more."
    result = run(answer_pg, MFG, asked, Script([live]))
    text = result["conclusion"]
    assert result["status"] == "answered" and isinstance(text, str), text
    assert text.startswith("Sales territory ID 1") and "2061" in text and "180" in text, text
    fewer = run(answer_pg, MFG, asked.replace("has more", "has fewer"), Script([live]))["conclusion"]
    assert fewer.startswith("Sales territory ID 5"), fewer


@pytest.mark.parametrize("asked,yes", [("Was 2024 revenue higher than 2023?", True), ("Was 2023 revenue higher than 2024?", False),
                                       ("Was revenue in 2023 lower than in 2024?", True)])
def test_4_a_yes_no_comparison_says_which_is_higher_and_by_how_much(answer_pg, asked, yes):
    live = plan(measure=REVENUE, time=["D1", "D2"], time_field=ORDERED, answer="boolean")
    result = run(answer_pg, MFG, asked, Script([live]))
    text = result["conclusion"]
    assert result["status"] == "answered" and result["comparison"]["value"] is yes, result.get("comparison")
    assert text.startswith("Yes" if yes else "No"), text
    assert "2024 (43671889.5) is higher than 2023 (31604921.95) by 12066967.56" in text, text


# ---------------------------------------------------------------- 5: a comparing follow-up and its other period

@pytest.mark.parametrize("text,out", [
    ("Compare the revenue in 2023 versus the year before.", "2022"),
    ("revenue in 2023 compared with the previous year", "2022"),
    ("Revenue in Q2 2024 versus the quarter before", "Q1 2024"),
    ("orders in March 2024 against the prior month", "February 2024"),
    ("Revenue in 2023?", None)])
def test_5_the_period_before_a_stated_period_is_written_out(text, out):
    said, notes = periods.preceding(text)
    assert (out in said) if out else said == text, said


def test_5_a_comparison_with_the_year_before_reads_both_years(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED)
    result = run(answer_pg, MFG, "Compare the revenue in 2023 versus the year before.", Script([live]))
    assert result["status"] == "answered", result.get("reason")
    sides = {result["comparison"]["left"]["label"], result["comparison"]["right"]["label"]}
    assert sides == {"2022", "2023"}, result["comparison"]


def test_5_a_comparison_with_one_side_offers_the_other_periods_as_choices(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED)
    result = run(answer_pg, MFG, "How does revenue in 2023 compare?", Script([live]))
    assert result["status"] == "clarify" and result["reason"] == ap.ONE_SIDE
    labels = [h["label"] for h in result["hints"]]
    assert "2022" in labels and "2024" in labels, result.get("hints")


# ---------------------------------------------------------------- 6: a list of the records the earlier rows contain

LISTED = "List the products contained in the orders in sales territory 6 in 2024."


def test_6_a_list_grouped_by_a_field_the_measure_cannot_reach_lists_by_the_rows_that_link_them(answer_pg):
    live = plan(measure=ORDERS, filters=[{"field": TERRITORY, "value": "6"}], time=["D1"], time_field=ORDERED,
                group_by="field/Production_Product/ProductID", answer="text")
    result = run(answer_pg, MFG, LISTED, Script([live]))
    assert result["status"] == "answered" and len(result["groups"]["rows"]) > 1, result.get("reason")


def test_6_a_list_planned_as_one_document_value_is_sent_back_then_refused(answer_pg):
    doc = plan(answer="text", document="Product specification sheet",
               evidence=[{"need": "list of products contained in the specification sheet", "type": "text", "party": None, "required": True}])
    grouped = plan(filters=[{"field": TERRITORY, "value": "6"}], time=["D1"], time_field=ORDERED,
                   group_by="field/Production_Product/ProductID", answer="text")
    chat = Script([doc, grouped])
    result = run(answer_pg, MFG, LISTED, chat)
    assert len(chat.calls) == 2 and result["status"] == "answered" and len(result["groups"]["rows"]) > 1, result.get("reason")
    again = run(answer_pg, MFG, LISTED, Script([doc, doc]), docs={"spec": "Product: Road-250 Black, 48."})
    assert again["status"] == "refused", again.get("conclusion")


# ---------------------------------------------------------------- 7: what a party promised

PROMISES = {
    "Relationship manager call note": "3.1 The Customer promised to route at least HKD 60,000 of credits through account "
                                      "HK-CA-00032-1.\n3.2 The Customer promised at least 8 credit transactions on account HK-CA-00032-1.",
    "Fee schedule letter": "The Bank will waive the annual fee for the first year.",
}


def test_7_what_a_named_party_promised_is_read_from_the_clauses_where_that_party_promises(answer_pg):
    chat = Script([plan(answer="text", evidence=[{"need": "the customer's promise", "type": "text", "party": None, "required": True}])],
                  [{"found": [{"need": 1, "clause": 1, "value": "The Bank will waive the annual fee"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, FIN, "What did the customer promise?", chat, docs=PROMISES)
    assert result["status"] == "answered", result.get("reason")
    text = str(result["conclusion"])
    assert "HKD 60,000" in text and "8 credit transactions" in text and "Customer" in text and "Bank" not in text, text
    assert {c["source"] for c in result["citations"]} == {"Relationship manager call note"}


def test_7_another_partys_promise_never_answers_for_the_named_party(answer_pg):
    chat = Script([plan(answer="text", evidence=[{"need": "the agent's promise", "type": "text", "party": None, "required": True}])] * 2,
                  [{"found": [{"need": 1, "clause": 1, "value": "The Customer promised at least 8 credit transactions"}],
                    "supporting": [], "summary": ""}] * 2)
    result = run(answer_pg, FIN, "What did the agent promise?", chat, docs=PROMISES)
    assert result["status"] != "answered", result.get("conclusion")


def test_7_a_party_that_promised_in_two_documents_is_a_clarification_with_the_documents_as_choices(answer_pg):
    docs = {**PROMISES, "Banking facility letter": "4.2 The Customer agreed to maintain credit turnover of at least USD 45,000."}
    result = run(answer_pg, FIN, "What did the customer promise?", Script([]), docs=docs)
    assert result["status"] == "clarify", result.get("conclusion")
    labels = {h["label"] for h in result["hints"]}
    assert labels == {"Relationship manager call note", "Banking facility letter"}, labels
    chosen = run(answer_pg, FIN, result["hints"][0]["text"], Script([]), docs=docs)
    assert chosen["status"] == "answered", chosen.get("reason")


def test_7_who_promised_names_the_party_and_the_promise(answer_pg):
    call = {"customer-call.m4a": "My name is Sarah and I'll make sure the next steps are clearly communicated to you."}
    needs = [{"need": "Name of the person who made a promise on the call", "type": "text", "party": None, "required": True},
             {"need": "Description of the promise made on the call", "type": "text", "party": None, "required": True}]
    chat = Script([plan(answer="text", document="customer-call.m4a", evidence=needs)],
                  [{"found": [{"need": 1, "clause": 1, "value": "Sarah"},
                              {"need": 2, "clause": 1, "value": "I'll make sure the next steps are clearly communicated to you"}],
                    "supporting": [], "summary": ""}])
    result = run(answer_pg, FIN, "Who made a promise on the call and what was it?", chat, docs=call)
    text = str(result["conclusion"])
    assert result["status"] == "answered" and "Sarah" in text and "make sure the next steps" in text, text
    alone = Script([plan(answer="text", document="customer-call.m4a", evidence=needs[:1])],
                   [{"found": [{"need": 1, "clause": 1, "value": "Sarah"}], "supporting": [], "summary": ""}])
    named = run(answer_pg, FIN, "Who made a promise on the call and what was it?", alone, docs={"customer-call.m4a": "My name is Sarah."})
    assert named["status"] != "answered", named.get("conclusion")       # a name alone never answers it


# ---------------------------------------------------------------- 8: a stated number of top records

@pytest.mark.parametrize("asked,size", [("Show the 3 best-selling products by revenue for 2023", 3),
                                        ("the five largest territories by revenue in 2023", 5)])
def test_8_a_stated_number_of_top_records_is_the_limit(answer_pg, asked, size):
    group = "field/Sales_SalesOrderDetail/ProductID" if "product" in asked else TERRITORY
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by=group, answer="text")
    result = run(answer_pg, MFG, asked, Script([live]))
    assert result["status"] == "answered" and len(result["groups"]["rows"]) == size, result.get("groups")
    assert result["groups"]["order"] == "desc"



def test_8_the_size_of_a_ranking_is_never_read_as_a_threshold_on_the_groups(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by="field/Sales_SalesOrderDetail/ProductID", answer="text",
                compare={"op": "<=", "left": "fact", "right": "N1"})
    result = run(answer_pg, MFG, "Show the 3 best-selling products by revenue for 2023", Script([live]))
    assert result["status"] == "answered" and len(result["groups"]["rows"]) == 3, result.get("reason")


def test_6_a_follow_up_that_points_back_is_never_read_alone():
    from semantic_pipeline_v2 import ui_lang

    class Same:
        def complete(self, system, user):
            return json.dumps({"english": None, "standalone": "what products did they contain?"})
    history = [{"text": "Number of orders in sales territory 6 in 2024?", "status": "answered"}]
    out = ui_lang.standalone(Same(), "what products did they contain?", history)
    assert out["standalone"] == "Number of orders in sales territory 6 in 2024? what products did they contain?"


def test_7_a_request_is_not_a_promise(answer_pg):
    needs = [{"need": n, "type": "text", "party": None, "required": True} for n in ("who", "the promise")]
    text = "My name is Sarah and please don't assume the payment is suspended."
    chat = Script([plan(answer="text", document="Call", evidence=needs)],
                  [{"found": [{"need": 1, "clause": 1, "value": "Sarah"}, {"need": 2, "clause": 1, "value": "don't assume the payment is suspended"}],
                    "supporting": [], "summary": ""}])
    result = run(answer_pg, FIN, "Who made a promise on the call and what was it?", chat, docs={"Call": text})
    assert result["status"] != "answered", result.get("conclusion")


def test_the_call_write_never_takes_a_customer_key_from_an_unapproved_link():
    from semantic_pipeline_v2 import ask_actions
    link = {"source_id": "a", "relation": "states_value_of", "definition_id": "x:definition:y/field/Customers/CustomerID", "chunk_id": "c",
            "stated_value": "CUST00003", "status": "proposed"}

    class Ctx:
        principal = ADMIN(FIN)

        def links(self, source_id, workspace):
            return [link]
    ws = load_workspace(FIN)
    ws = {**ws, "sources": [*ws["sources"], {"id": "a", "kind": "audio", "title": "call"}]}
    with pytest.raises(ask_actions._Refusal, match="0 customer IDs"):
        ask_actions._call_plan(Ctx(), ws, {"sourceId": "a"})


def test_guard_a_promised_date_is_not_a_question_about_a_party():
    assert ap._promiser("What is the promised delivery date for order 51131?") is None
    assert ap._promiser("What did the customer promise?") == "customer"


def test_2_a_filter_that_contradicts_what_the_metric_fixes_is_never_answered_with_zero(answer_pg):
    medium = {"field": "field/Customers/RiskRating", "value": "Medium"}
    bad, good = plan(measure="metric/high_risk_customers", filters=[medium]), plan(measure=CUSTOMERS, filters=[medium])
    result = run(answer_pg, FIN, "how many medium risk customers are there?", Script([bad, good]))
    assert result["status"] == "answered" and result["conclusion"] > 0, result.get("reason")
    again = run(answer_pg, FIN, "how many medium risk customers are there?", Script([bad, bad]))
    assert again["status"] == "clarify", again.get("conclusion")


def test_3_bounds_of_a_ranking_key_the_question_does_not_state_are_not_two_sides(answer_pg):
    key = "field/Sales_Customer/TerritoryID"
    live = plan(measure=REVENUE, filters=[{"field": TERRITORY, "value": "1"}, {"field": TERRITORY, "value": "10"}], time=["D1"],
                time_field=ORDERED, group_by=key, order="asc", limit=1)
    result = run(answer_pg, MFG, "Which territory sold the least in 2023?", Script([live]))
    assert result["status"] == "answered" and result["conclusion"].startswith("8: "), (result["status"], result.get("reason"))


def test_feature_a_document_that_never_states_the_questions_own_word_does_not_answer(answer_pg):
    docs = {"review": "This report documents the review of customer AHMAD BIN OSMAN reported as suspicious.",
            "form": 'Reported by the casino operator as suspicious. LegalName = "GREAT GAMBLER"'}
    chat = Script([plan(answer="text", document="review", evidence=[NAME])],
                  [{"found": [{"need": 1, "clause": 1, "value": "AHMAD BIN OSMAN"}], "supporting": [], "summary": ""}] * 2)
    result = run(answer_pg, FIN, "Which customer did the casino report as suspicious?", chat, docs=docs)
    if result["status"] == "answered":       # clause 1 may be either document; only the one that states the word may answer
        assert {c["source"] for c in result["citations"]} == {"form"}, result["conclusion"]
    else:
        assert result["status"] == "clarify" and [h["label"] for h in result["hints"]] == ["form"], result.get("reason")


def test_7_a_passage_that_does_not_name_its_speaker_says_so(answer_pg):
    chat = Script([plan(answer="text", evidence=[{"need": "the agent's promise", "type": "text", "party": None, "required": True}])],
                  [{"found": [{"need": 1, "clause": 1, "value": "the next steps are clearly communicated"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, FIN, "What did the agent promise?", chat, docs={"Call": "I'll make sure the next steps are clearly communicated."})
    assert result["status"] == "answered" and result["conclusion"].startswith("agent: I'll make sure"), result.get("conclusion")
    assert ap.SPEAKER_UNSTATED.format(party="agent") in result["caveats"]


def test_1_a_document_value_whose_passage_shares_no_word_with_the_question_is_not_an_answer(answer_pg):
    need = {"need": "performance overview", "type": "text", "party": None, "required": True}
    chat = Script([plan(answer="text", evidence=[need])], [{"found": [{"need": 1, "clause": 1, "value": "13 July 2024"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, MFG, "How is business going?", chat, docs={"memo": "Performance overview dated 13 July 2024."})
    assert result["status"] == "clarify", result.get("conclusion")


def test_6_a_list_worded_without_which_or_list_is_read_from_the_plans_own_answer_kind(answer_pg):
    live = plan(measure=ORDERS, filters=[{"field": TERRITORY, "value": "6"}], time=["D1"], time_field=ORDERED,
                group_by="field/Production_Product/ProductID", answer="text")
    result = run(answer_pg, MFG, "Show the products contained in the orders in sales territory 6 in 2024.", Script([live]))
    assert result["status"] == "answered" and len(result["groups"]["rows"]) > 1, result.get("reason")


def test_7_the_party_word_never_chooses_the_document(answer_pg):
    chat = Script([plan(answer="text", evidence=[{"need": "the agent's promise", "type": "text", "party": None, "required": True}])],
                  [{"found": [{"need": 1, "clause": 1, "value": "the next steps are clearly communicated"}], "supporting": [], "summary": ""}])
    docs = {"Call": "I'll make sure the next steps are clearly communicated.", "Guide": "An agent greets the caller."}
    result = run(answer_pg, FIN, "What did the agent promise the caller?", chat, docs=docs)
    assert result["status"] == "answered" and result["citations"][0]["source"] == "Call", result.get("reason")


@pytest.mark.parametrize("text,other", [
    ("3.1 The Customer promised to route at least HKD 60,000.", True), ("The Customer has agreed to pay.", True),
    ("The Bank shall review it.", True), ("The agent promised a call back.", False), ("I'll make sure it is sent.", False),
    ("I promise to call you.", False), ("We will contact you.", False)])
def test_7_the_subject_of_a_commitment_is_read_past_its_article(text, other):
    assert ap._promised_by_other(text, "agent") is other
