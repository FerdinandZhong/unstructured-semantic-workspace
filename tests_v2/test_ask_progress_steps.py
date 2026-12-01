"""Ask progress follows the agent's steps; at most 30 steps run for one question
(docs/plans/2026-11-28-v2-ask-progress-steps.md, PS-1 to PS-5). Fake models, real SQL."""
import json

import pytest
from pydantic_ai.models.function import FunctionModel

from semantic_pipeline_v2 import ask_trace
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_trace import ANSWER, PREVIEW, Progress, Trace, active
from test_ask_agent_loop import CUSTOMERS, SEGMENT, Script, session, understood


@pytest.fixture(autouse=True)
def _loop_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")


def running(trace):
    return next((s["key"] for s in trace.view() if s["state"] == "running"), None)


def test_each_tool_moves_the_panel_to_its_stage(answer_pg):                                    # PS-1
    s = session(answer_pg, "How many customers in segment Private?")
    trace = Trace(ANSWER)
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="customers")
        assert running(trace) == "plan"
        s.call("search_passages", words="service level pilot")
        assert running(trace) == "read"
        s.call("values_of", field=SEGMENT)
        assert running(trace) == "plan"
        s.call("query", plan={"measure": CUSTOMERS})
        assert running(trace) == "query"
        s.call("compare", a="48 hours", b="12 hours", op="difference")
        assert running(trace) == "query"
        p = s.call("search_passages", words="service level pilot")["passages"][0]["id"]
        s.call("read_passage", passage_id=p)
        assert running(trace) == "read"
        assert trace.calls == 7


def test_steps_past_the_cap_are_not_run(answer_pg):                                            # PS-2
    s = session(answer_pg, "How many customers in segment Private?")
    s.max_steps = 3
    for words in ("customers", "segment", "private"):
        assert "error" not in s.call("find_concepts", words=words), s.trace[-1]
    for _ in range(2):
        out = s.call("search_passages", words="service level pilot")
        assert "limit of 3 steps" in out.get("error", ""), out
    assert s.steps_run == 3 and len(s.trace) == 5


def test_a_run_that_keeps_calling_is_refused_at_the_step_cap(answer_pg, monkeypatch):          # PS-3
    monkeypatch.setenv("V2_ASK_AGENT_MAX_STEPS", "5")
    s = session(answer_pg, "How many customers are there?")
    s.call("search_passages", words="service level pilot")
    model = FunctionModel(Script(understood(), *[("tool", "read_passage", {"passage_id": "P1"})] * 60))
    out = loop.run(s, "How many customers are there?", [], model=model)
    assert out["kind"] == "refuse" and "5 steps" in out["reason"], out
    assert s.steps_run <= 5, s.steps_run


def test_live_progress_carries_the_count_and_the_cap_and_no_detail(answer_pg):                 # PS-4
    s = session(answer_pg, "How many customers in segment Private?")
    s.max_steps = 30
    trace, progress = Trace(ANSWER), Progress()
    progress.add("a" * 32, "owner", trace)
    with active(trace):
        ask_trace.mark("understand")
        for words in ("customers", "segment", "private", "pilot"):
            s.call("find_concepts", words=words)
        live = progress.read("a" * 32, "owner")
        assert live["toolCalls"] == 4 and live["maxSteps"] == 30, live
        assert live["lastStep"] == "find_concepts", live            # the tool's name only, never its arguments
        assert "customers" not in str(live["steps"]), live          # the words show only in the action log (round 2)
        assert all(step["detail"] == {} for step in live["steps"]), live


def test_a_tool_call_under_another_trace_marks_nothing(answer_pg):                             # PS-5
    s = session(answer_pg, "How many customers?")
    trace = Trace(PREVIEW)
    with active(trace):
        ask_trace.mark("preview")
        s.call("find_concepts", words="customers")
        assert running(trace) == "preview"


def test_a_stage_entered_again_keeps_its_earlier_time():                                       # review finding 1
    now = [0.0]
    trace = Trace(ANSWER, clock=lambda: now[0])
    for key, seconds in (("plan", 9), ("query", 2), ("plan", 1), ("read", 3)):
        trace.start(key)
        now[0] += seconds
    trace.end()
    ms = {s["key"]: s["ms"] for s in trace.view()}
    assert ms["plan"] == 10000 and ms["query"] == 2000 and ms["read"] == 3000, ms
    plan = next(s for s in trace.view() if s["key"] == "plan")
    assert plan["startMs"] == 0, plan                                   # the first start is kept


@pytest.mark.parametrize("value, cap", [("", 30), ("x", 30), ("0", 1), ("-4", 1), ("12", 12)])
def test_a_bad_step_setting_falls_back(monkeypatch, value, cap):                                # review finding 3
    monkeypatch.setenv("V2_ASK_AGENT_MAX_STEPS", value)
    assert loop.max_steps() == cap


def test_a_takeover_starts_the_count_again():                                                   # review finding 5
    trace, progress = Trace(ANSWER), Progress()
    progress.add("b" * 32, "owner", trace)
    with active(trace):
        ask_trace.mark("understand")
        ask_trace.tool_call("find_concepts", "plan", 30)
        ask_trace.again()
        assert "toolCalls" not in progress.read("b" * 32, "owner")


# ---------------------------------------------------------------- round 2: the action log (PS-9 to PS-14)

RID = "c" * 32


def live_of(s, who="owner", trace=None):
    trace, progress = trace or Trace(ANSWER), Progress()
    progress.add(RID, who, trace)
    return trace, lambda: progress.read(RID, who)


def test_recent_holds_the_last_three_actions_with_their_words_and_counts(answer_pg):            # PS-9
    s = session(answer_pg, "How many customers in segment Private?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="customers")
        s.call("values_of", field=SEGMENT)
        found = s.call("search_passages", words="service level pilot", document="open-memo")
        s.call("query", plan={"measure": CUSTOMERS, "time": "1 January 2025"})
        s.call("compare", a="48 hours", b="12 hours", op="difference")
        live = read()
    assert live["earlier"] == 2 and [a["tool"] for a in live["recent"]] == ["search_passages", "query", "compare"], live
    search, query, compare = live["recent"]
    assert search == {"tool": "search_passages", "words": "service level pilot", "document": "open-memo",
                      "count": len(found["passages"]), "state": "done"}, search
    assert query["words"] is None and query["document"] is None and query["state"] == "done", query
    assert compare == {"tool": "compare", "words": None, "document": None, "count": None, "state": "done"}, compare


def test_each_tool_shows_what_the_brief_allows(answer_pg):                                      # PS-9
    s = session(answer_pg, "How many customers in segment Private?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        concepts = s.call("find_concepts", words="customers")
        a = read()["recent"][-1]
        values = s.call("values_of", field=SEGMENT)
        b = read()["recent"][-1]
        p = s.call("search_passages", words="service level pilot")["passages"][0]["id"]
        s.call("read_passage", passage_id=p)
        c = read()["recent"][-1]
    assert (a["words"], a["count"]) == ("customers", len(concepts["concepts"])), a
    assert (b["words"], b["count"]) == ("CustomerSegment", len(values["values"])), b
    assert (c["tool"], c["words"], c["document"], c["count"]) == ("read_passage", None, s.passages[p][0], None), c


def test_a_call_in_flight_is_running_with_no_count(answer_pg):                                  # PS-10
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    seen = []
    original = s.find_concepts
    s.find_concepts = lambda **kw: (seen.append(read()), original(**kw))[1]
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="customers")
        after = read()
    assert seen[0]["recent"] == [{"tool": "find_concepts", "words": "customers", "document": None, "count": None,
                                  "state": "running"}], seen
    assert after["recent"][0]["state"] == "done" and after["recent"][0]["count"] > 0, after


def test_a_withheld_source_is_never_named_or_counted(answer_pg):                                # PS-11
    docs = {"open-memo": "Synthetic memo. The service level for the pilot is 48 hours for every request.",
            "closed-memo": "Synthetic memo. The escalation desk answers every escalation within 12 hours."}
    s = session(answer_pg, "How fast does the escalation desk answer?", withheld=["closed-memo"], docs=docs)
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("search_passages", words="escalation desk answers", document="closed-memo")
        named = read()["recent"][-1]
        got = s.call("search_passages", words="escalation desk answers")
        best = read()["recent"][-1]
        live = read()
    assert "withheld" in got and named["document"] is None and named["count"] is None, (named, got)
    assert best["count"] == len(got["passages"]) and best["document"] is None, best
    assert "closed-memo" not in json.dumps(live), live


def test_long_words_are_cut(answer_pg):                                                         # PS-12
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="customers " + "x" * 200)
        words = read()["recent"][0]["words"]
    assert words == ("customers " + "x" * 200)[:60] + "…" and len(words) == 61, words


def test_a_stopped_call_and_a_tool_error_show_no_count_and_no_text(answer_pg):                  # PS-13
    s = session(answer_pg, "How many customers?")
    s.max_steps = 2
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("values_of", field="nonsense/field")                       # a tool error
        s.call("find_concepts", words="customers")
        s.call("search_passages", words="pilot")                          # stopped: the step cap
        live = read()
    assert live["toolCalls"] == 2 and s.steps_run == 2, live              # a stopped call is no step
    assert [(a["tool"], a["count"], a["state"]) for a in live["recent"]][0] == ("values_of", None, "done"), live
    assert live["recent"][2] == {"tool": "search_passages", "words": "pilot", "document": None, "count": None,
                                 "state": "done"}, live
    text = json.dumps(live)
    assert "limit of" not in text and "not a field" not in text and "error" not in text.replace("recent", ""), text


def test_the_live_view_and_the_finished_trace_have_no_log_until_an_action_ran(answer_pg):       # PS-14
    trace, read = live_of(None)
    assert "recent" not in read() and "earlier" not in read()
    s = session(answer_pg, "How many customers?")
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="customers")
    finished = trace.view()
    assert all(set(step) == {"key", "title", "state", "startMs", "ms", "detail"} for step in finished), finished
    assert "recent" not in json.dumps(finished) and "customers" not in json.dumps(finished)
    trace.again()
    assert "recent" not in read()


# ---------------------------------------------------------------- round 2 fix round (review-2)

WORKBOOK = "financial-services:source:workbook"


def restricted(pg, question, withheld=(), docs=None):
    """A session whose account may not read the workbook (the view access.project_workspace builds)."""
    from copy import deepcopy
    s = session(pg, question, withheld=[WORKBOOK, *withheld], **({"docs": docs} if docs else {}))
    s.ws = deepcopy(s.ws)
    for src in s.ws["sources"]:
        if src["id"] == WORKBOOK:
            src.clear()
            src.update(id=WORKBOOK, title="workbook", kind="workbook", access="withheld")
    s.ctx.ws = s.ws
    return s


def test_parallel_calls_each_close_their_own_action():                                          # I-1
    trace = Trace(ANSWER)
    with active(trace):
        a = ask_trace.tool_call("search_passages", "read", 30, "A")
        b = ask_trace.tool_call("find_concepts", "plan", 30, "B")
        ask_trace.action_done(a, 3)
        ask_trace.action_done(b, 2)
    got = [(x["words"], x["count"], x["state"]) for x in Progress_actions(trace)]
    assert got == [("A", 3, "done"), ("B", 2, "done")], got


def Progress_actions(trace):
    progress = Progress()
    progress.add(RID, "o", trace)
    return progress.read(RID, "o")["recent"]


def test_a_values_call_on_a_withheld_field_names_nothing(answer_pg):                            # I-2
    s = restricted(answer_pg, "How many customers?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("values_of", field=SEGMENT)
        s.call("values_of", field="Segment = Private")
        live = read()
    assert [a["words"] for a in live["recent"]] == [None, None], live
    assert "CustomerSegment" not in json.dumps(live) and "Private" not in json.dumps(live), live


def test_a_readable_values_call_shows_the_fields_own_name(answer_pg):                           # I-2
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("values_of", field=SEGMENT)
        assert read()["recent"][0]["words"] == "CustomerSegment"


def test_words_that_echo_a_withheld_name_are_dropped(answer_pg):                                # M-6
    docs = {"open-memo": "Synthetic memo. The pilot service level is 48 hours.",
            "closed-memo": "Synthetic memo. The escalation desk answers within 12 hours."}
    s = restricted(answer_pg, "How fast?", withheld=["closed-memo"], docs=docs)
    for src in s.ws["sources"]:
        if src["id"] == "closed-memo":
            src["title"] = "Escalation Handbook"
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        for words in ("customersegment values", "what does the ESCALATION HANDBOOK say", "customer risk",
                      "customers on business date"):
            s.call("find_concepts", words=words)
        s.call("search_passages", words="escalation handbook")
        s.call("search_passages", words="pilot service level")
        live = read()
        shown = [a["words"] for a in live["recent"]]
    assert shown[-1] == "pilot service level" and shown[-2] is None, shown
    assert live["earlier"] == 3
    assert not any(w and ("handbook" in w.lower() or "customersegment" in w.lower()) for w in shown), shown


def test_a_title_that_differs_from_its_id_shows_and_the_id_never_does(answer_pg):                # M-1
    docs = {"src-aa11": "Synthetic memo. The pilot service level is 48 hours.",
            "src-bb22": "Synthetic memo. The escalation desk answers within 12 hours."}
    s = session(answer_pg, "How fast?", withheld=["src-bb22"], docs=docs)
    for src in s.ws["sources"]:
        src["title"] = {"src-aa11": "Pilot memo", "src-bb22": "Desk memo"}.get(src["id"], src["title"])
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("search_passages", words="pilot service level", document="src-aa11")
        s.call("search_passages", words="pilot service level", document="Desk memo")
        live = read()
    assert live["recent"][0]["document"] == "Pilot memo" and live["recent"][1]["document"] is None, live
    assert "src-aa11" not in json.dumps(live) and "Desk memo" not in json.dumps(live), live


def test_a_raised_tool_closes_its_action_with_no_count(answer_pg):                              # M-1
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    s.find_concepts = lambda **kw: 1 / 0
    with active(trace):
        ask_trace.mark("understand")
        out = s.call("find_concepts", words="customers")
        live = read()
    assert "failed" in out["error"] and live["recent"] == [
        {"tool": "find_concepts", "words": "customers", "document": None, "count": None, "state": "done"}], live


def test_a_cached_call_shows_the_count_of_the_cached_result(answer_pg):                         # M-1
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        first = s.call("find_concepts", words="customers")
        s.call("find_concepts", words="customers")
        live = read()
    assert [a["count"] for a in live["recent"]] == [len(first["concepts"])] * 2 and live["recent"][1]["state"] == "done", live


def test_empty_words_show_as_none(answer_pg):                                                   # M-3
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("find_concepts", words="   ")
        assert read()["recent"][0]["words"] is None


def test_an_unexpected_result_shape_never_breaks_a_call(answer_pg):                             # M-7
    s = session(answer_pg, "How many customers?")
    trace, read = live_of(s)
    odd = {"concepts": iter(())}                # iterable, but has no length
    s.find_concepts = lambda **kw: odd
    with active(trace):
        ask_trace.mark("understand")
        assert s.call("find_concepts", words="customers") is odd
        assert read()["recent"][0]["state"] == "done"


def test_a_short_chinese_title_of_a_withheld_source_is_dropped(answer_pg):                       # re-review: CJK names
    docs = {"open-memo": "Synthetic memo. The pilot service level is 48 hours.",
            "closed-memo": "Synthetic memo. The escalation desk answers within 12 hours."}
    s = restricted(answer_pg, "保修期?", withheld=["closed-memo"], docs=docs)
    for src in s.ws["sources"]:
        if src["id"] == "closed-memo":
            src["title"] = "加工合同"
    trace, read = live_of(s)
    with active(trace):
        ask_trace.mark("understand")
        s.call("search_passages", words="加工合同 质量保证期")
        s.call("search_passages", words="质量保证期")
        shown = [a["words"] for a in read()["recent"]]
    assert shown == [None, "质量保证期"], shown
