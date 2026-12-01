"""A total or count on a snapshot table when the question gives no date (round 4, 24 November 2026).

A table that holds the same records on each business snapshot date cannot be added over dates. With no date in the
question, the latest snapshot date the table holds is used and the reply says so (a caveat). A date the question
states is used as it is. (Since T1.5, 25 November 2026, the latest date is said under "assumed", not as a caveat.)
When the question names several dates, the clarification offers the dates the data holds.
Plans are the live planner's shapes (fake model); the SQL is real."""
import semantic_pipeline_v2.answer_path as ap
from test_answer_plan import FIN, Script, plan, run

CUSTOMERS = "metric/customers_on_business_date"
PRIVATE = [{"field": "field/Customers/CustomerType", "value": "Individual"},
           {"field": "field/Customers/CustomerSegment", "value": "Private"}]
LATEST = "6 November 2026"


def test_no_date_is_answered_on_the_latest_snapshot_with_a_caveat(answer_pg):
    result = run(answer_pg, FIN, "how many private banking customers?", Script([plan(measure=CUSTOMERS, filters=PRIVATE)]))
    assert result["status"] == "answered", result.get("reason")
    assert result["facts"][0]["filters"]["BusinessDate"] == "2026-11-06"
    assert any(LATEST in c for c in result.get("assumed") or []), result.get("assumed")   # T1.5: assumed, not a caveat
    dated = run(answer_pg, FIN, "how many private banking customers on 6 November 2026?",
                Script([plan(measure=CUSTOMERS, filters=PRIVATE, time=["D1"])]))
    assert dated["conclusion"] == result["conclusion"]


def test_a_stated_date_is_used_as_it_is_and_says_nothing_more(answer_pg):
    result = run(answer_pg, FIN, "how many private banking customers on 5 November 2026?",
                 Script([plan(measure=CUSTOMERS, filters=PRIVATE, time=["D1"])]))
    assert result["status"] == "answered" and result["facts"][0]["filters"]["BusinessDate"] == "2026-11-05"
    assert not result.get("caveats")


def test_a_bare_metric_with_no_date_is_answered_on_the_latest_snapshot(answer_pg):
    result = run(answer_pg, FIN, "How many customers do we have?", Script([plan(measure=CUSTOMERS)]))
    assert result["status"] == "answered" and result["facts"][0]["filters"]["BusinessDate"] == "2026-11-06", result.get("reason")
    assert any(LATEST in c for c in result.get("assumed") or [])   # T1.5: assumed, not a caveat


def test_a_count_of_a_snapshot_field_with_no_date_uses_the_latest_snapshot(answer_pg):
    result = run(answer_pg, FIN, "How many accounts are there?",
                 Script([plan(measure="field/Accounts/AccountNumber", aggregate="count")]))
    assert result["status"] == "answered", result.get("reason")
    assert any(LATEST in c for c in result.get("assumed") or [])   # T1.5: assumed, not a caveat


def test_a_count_over_several_snapshots_offers_the_real_dates(answer_pg):
    asked = "How many accounts were there from 4 November 2026 to 6 November 2026?"
    result = run(answer_pg, FIN, asked, Script([plan(measure="field/Accounts/AccountNumber", aggregate="count", time=["D1"])]))
    assert result["status"] == "clarify" and "YYYY-MM-DD" not in result["reason"], result.get("reason")
    texts = [h["text"] for h in result.get("hints") or []]
    assert texts and all(t.startswith("How many accounts were there on ") for t in texts), texts
    assert any(LATEST in t for t in texts)
    again = run(answer_pg, FIN, texts[0], Script([plan(measure="field/Accounts/AccountNumber", aggregate="count", time=["D1"])]))
    assert again["status"] == "answered", again.get("reason")
