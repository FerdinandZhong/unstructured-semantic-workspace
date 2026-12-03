"""A1 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md: a value a fact of this session returned is a stated filter
value (AO-1); a value no tool returned and the person did not type stays refused (AO-2). Fake session, no database."""
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.workspace import load_workspace

QUESTION = "Which vendor took purchase order 4004?"
VENDOR_ID = "field/Purchasing_Vendor/BusinessEntityID"
PLAN = {"measure": "field/Purchasing_Vendor/Name", "filters": [{"field": VENDOR_ID, "value": "1636"}]}
NOT_STATED = "was not stated by the user"


def session():
    ws = load_workspace("manufacturing")
    return Session(QUESTION, ws, {"id": "p", "role": "admin", "datasets": ["manufacturing"], "withheld": []})


def test_ao1_a_value_a_fact_of_this_session_returned_is_accepted_as_stated():
    s = session()
    assert NOT_STATED in s.checked(PLAN)["error"]          # before the fact: refused, as today
    s.facts["F1"] = {"label": "Vendor id of the order", "value": 1636, "filters": [], "kind": "field", "plan": {"aggregate": "value"}}   # as `query` records a fact
    assert NOT_STATED not in s.checked(PLAN).get("error", "")


def test_ao2_a_value_no_tool_returned_and_nobody_typed_stays_refused():
    s = session()
    s.facts["F1"] = {"label": "Vendor id of the order", "value": 1636, "filters": [], "kind": "field", "plan": {"aggregate": "value"}}
    other = {**PLAN, "filters": [{"field": VENDOR_ID, "value": "1637"}]}
    assert NOT_STATED in s.checked(other)["error"]


def test_a_fact_of_another_session_does_not_count():
    s, other = session(), session()
    other.facts["F1"] = {"label": "Vendor id of the order", "value": 1636, "filters": [], "kind": "field", "plan": {"aggregate": "value"}}
    assert NOT_STATED in s.checked(PLAN)["error"]


def test_a_value_inside_a_fact_filter_is_not_a_returned_value_and_the_period_is_not_loosened():
    s = session()
    s.facts["F1"] = {"label": "Orders", "value": 3, "filters": [{"field": VENDOR_ID, "value": "1636"}]}
    assert NOT_STATED in s.checked(PLAN)["error"]
    s.facts["F2"] = {"label": "Ship date", "value": "2024-11-27", "filters": [], "kind": "field", "plan": {"aggregate": "value"}}
    dated = s.checked({**PLAN, "filters": [], "time": "2024-11-27"})
    assert "was not stated by the user" in dated["error"]      # a period still needs the person's words


def test_ao22_a_count_or_a_total_never_makes_its_number_a_stated_value():
    s = session()
    s.facts["F1"] = {"label": "Purchase orders (count)", "value": 3, "kind": "field", "plan": {"aggregate": "count"}}
    s.facts["F2"] = {"label": "Orders total", "value": 1636, "kind": "metric", "plan": {"aggregate": None}}
    three = {**PLAN, "filters": [{"field": VENDOR_ID, "value": "3"}]}
    assert NOT_STATED in s.checked(three)["error"]
    assert NOT_STATED in s.checked(PLAN)["error"]
