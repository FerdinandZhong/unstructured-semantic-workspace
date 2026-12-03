"""A6 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md (AO-14): the stored and shown stop of an Ask run is the stage
that was running when it ended, not "decide" after every run. Scripted model, fake database; style of
test_ask_progress_steps. No model call, no server."""
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
import pytest

from semantic_pipeline_v2 import ask_agent, ask_trace
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_trace import ANSWER, Trace, active, answer_steps
from test_ask_agent_loop import OK, Script, understood
from test_ask_lookup import ORDER, ROW, WANTED, FakeDB, _defs, session  # noqa: F401 - _defs is the autouse fixture

LOOKUP = ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": WANTED})
ANSWER_ = ("answer", {"value_from": "F1", "facts": ["F1", "F2", "F3"], "citations": [], "assumed": [],
                      "sentence": "Synthetic Vendor One; OVERSEAS - DELUXE; shipped on 2024-11-27."})


class RunTimedOut(AgentRunError):
    """What the agent framework raises when the question's time runs out (the loop reads the class name)."""


class Stops(Script):
    """A script whose step ("timeout",) raises the timeout at that request."""

    def __call__(self, messages, info):
        if self.steps and self.steps[0] == ("timeout",):
            self.requests += 1
            raise RunTimedOut("time is up")
        return super().__call__(messages, info)


@pytest.fixture(autouse=True)
def _loop_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")


def stopped(*steps):
    """(the stage the stored steps say the run stopped at, the steps, the loop's result) of one scripted run."""
    s = session(ORDER, FakeDB([ROW]))
    trace = Trace(ANSWER)
    with active(trace):
        ask_trace.mark("understand")
        out = loop.run(s, ORDER, [], model=FunctionModel(Stops(*steps)))
        ask_agent._ended(out)
    reply = ask_agent._reply(out, ORDER, "manufacturing")
    shown = answer_steps(trace, reply)
    stop = next((x["key"] for x in shown if x["detail"].get("stopped")), None)
    return stop, shown, out


def test_ao14_a_timeout_during_a_tool_turn_stops_at_that_tool_s_stage():
    stop, shown, out = stopped(understood(concepts=["purchase order"]), LOOKUP, ("timeout",))
    assert out["code"] == "timeout", out
    assert stop == "query", [(x["key"], x["state"]) for x in shown]
    assert next(x for x in shown if x["key"] == "decide")["state"] == "skipped"


def test_a_timeout_in_the_understand_call_stops_at_understand():
    stop, _, out = stopped(("timeout",))
    assert out["code"] == "timeout" and stop == "understand"


def test_an_answered_run_still_ends_at_decide_with_every_step_as_today():
    stop, shown, out = stopped(understood(concepts=["purchase order"]), LOOKUP, ANSWER_, OK)
    assert out["kind"] == "answer" and stop is None
    states = {x["key"]: x["state"] for x in shown}
    assert states["decide"] == "done" and states["understand"] == "done" and states["query"] == "done", states


def test_a_refusal_the_model_concludes_still_stops_at_decide_as_today():
    stop, _, out = stopped(understood(concepts=["purchase order"]), ("refuse", {"reason": "The data holds no such record."}))
    assert out["kind"] == "refuse" and out["code"] == "refused" and stop == "decide"


# ---------------------------------------------------------------- fix round 3: full pins and the other endings

def steps_of(steps, mark_as_today=False):
    """[(key, state, stopped)] of one scripted run's stored steps; with `mark_as_today` the stage is marked the way the
    code did before A6 (decide after every run)."""
    s = session(ORDER, FakeDB([ROW]))
    trace = Trace(ANSWER)
    with active(trace):
        ask_trace.mark("understand")
        out = loop.run(s, ORDER, [], model=FunctionModel(Stops(*steps)))
        ask_trace.mark("decide") if mark_as_today else ask_agent._ended(out)
    shown = answer_steps(trace, ask_agent._reply(out, ORDER, "manufacturing"))
    return [(x["key"], x["state"], x["detail"].get("stopped")) for x in shown], out


def test_r3_an_answered_run_stores_exactly_today_s_step_list():
    steps = (understood(concepts=["purchase order"]), LOOKUP, ANSWER_, OK)
    assert steps_of(steps)[0] == steps_of(steps, mark_as_today=True)[0]


def test_r3_a_concluded_refusal_stores_exactly_today_s_step_list():
    steps = (understood(concepts=["purchase order"]), ("refuse", {"reason": "The data holds no such record."}))
    assert steps_of(steps)[0] == steps_of(steps, mark_as_today=True)[0]


def stop_of(listed):
    return next((k for k, _, stopped in listed if stopped), None)


def test_r3_a_failed_run_stops_at_the_stage_that_was_running():
    class Down(Stops):
        def __call__(self, messages, info):
            if self.steps and self.steps[0] == ("down",):
                raise OSError("connection reset")
            return super().__call__(messages, info)
    s = session(ORDER, FakeDB([ROW]))
    trace = Trace(ANSWER)
    with active(trace):
        ask_trace.mark("understand")
        out = loop.run(s, ORDER, [], model=FunctionModel(Down(understood(concepts=["purchase order"]), LOOKUP, ("down",))))
        ask_agent._ended(out)
    shown = answer_steps(trace, ask_agent._reply(out, ORDER, "manufacturing"))
    assert out["code"] == "failed" and stop_of([(x["key"], x["state"], x["detail"].get("stopped")) for x in shown]) == "query"


def test_r3_a_run_stopped_by_the_step_limit_stops_at_the_stage_that_was_running(monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_STEPS", "3")
    many = [("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": [p]})
            for p in ("ship_date", "subtotal", "tax", "freight", "total_due", "order_date") * 10]
    listed, out = steps_of((understood(concepts=["purchase order"]), *many))
    assert out["code"] == "limit", out
    assert stop_of(listed) == "query", listed


def test_r3_a_run_stopped_by_the_budget_stops_at_the_stage_that_was_running(monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_MAX_CALLS", "1")
    many = [("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": [p]})
            for p in ("ship_date", "subtotal", "tax", "freight", "total_due", "order_date") * 10]
    listed, out = steps_of((understood(concepts=["purchase order"]), *many))
    assert out["code"] == "budget", out
    assert stop_of(listed) == "query", listed
