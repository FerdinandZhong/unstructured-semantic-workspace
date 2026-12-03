"""N6 (plan docs/plans/2026-12-01-v2-ask-stability-and-first-seconds.md): the live progress reply says which engine
works, by one fixed `phase` code set by code (`direct` before the older path, `stepwise` when the loop takes over), and
the page shows a truthful line for it. No model call, no name, reason or count. Engines are the fakes of test_ask_first."""
import json
import re
from pathlib import Path

from semantic_pipeline_v2 import answer_path, ask_trace
from test_ask_first import CLARIFY, ID, ask, engines, served  # noqa: F401  (fixtures)
from test_answer_plan import MFG

ROOT = Path(__file__).resolve().parents[1]
PROGRESS = f"/api/ask/progress?id={ID}&dataset={MFG}"
LINES = {"placeholder": "Reading the question…", "direct": "Trying a direct plan…",
         "stepwise": "The direct plan was not enough; searching step by step…"}


def _ask_with_id(call):
    status, out = call("POST", "/api/ask", {"dataset": MFG, "text": "How many orders were placed in 2023?", "context": {},
                                             "requestId": ID})
    assert status == 200, out
    return out


def _watch_older(monkeypatch, call, live):
    fake = answer_path.answer

    def older(*a, **k):
        live.append(call("GET", PROGRESS))
        return fake(*a, **k)
    monkeypatch.setattr(answer_path, "answer", older)


def test_n6_2_while_the_older_path_runs_the_phase_is_direct_and_there_is_no_action_log(served, engines, monkeypatch):  # noqa: F811
    call, live = served[0], []
    _watch_older(monkeypatch, call, live)
    _ask_with_id(call)
    status, got = live[0]
    assert status == 200 and got["phase"] == "direct" and got["done"] is False, got
    assert not {"recent", "toolCalls", "earlier"} & set(got), got


def test_n6_3_when_the_loop_takes_over_the_phase_is_stepwise_and_the_steps_start_again(served, engines):  # noqa: F811
    call, live = served[0], []
    engines.older = CLARIFY
    engines.during = lambda: live.append(call("GET", PROGRESS))
    _ask_with_id(call)
    status, got = live[0]
    assert status == 200 and got["phase"] == "stepwise", got
    assert [s["state"] for s in got["steps"]][1:] == ["waiting"] * 5, got["steps"]


def test_n6_4_an_unknown_phase_or_a_call_outside_a_traced_request_is_ignored():
    ask_trace.phase("direct")                    # no traced request: nothing happens, nothing raises
    trace = ask_trace.Trace(ask_trace.ANSWER)
    with ask_trace.active(trace):
        ask_trace.phase("searching")             # no such code
        ask_trace.phase(None)
        assert trace.phase is None
        ask_trace.phase("stepwise")
    assert trace.phase == "stepwise"
    progress = ask_trace.Progress()
    progress.add(ID, "o", ask_trace.Trace(ask_trace.ANSWER))
    assert "phase" not in progress.read(ID, "o")


def test_n6_5_a_restricted_account_on_the_takeover_path_gets_only_the_phase_code(served, engines):  # noqa: F811
    call, prin, _ = served
    prin["withheld"] = ["closed-memo"]
    live = []
    engines.older = CLARIFY
    engines.during = lambda: live.append(call("GET", PROGRESS))
    _ask_with_id(call)
    got = live[0][1]
    assert got["phase"] in ("direct", "stepwise") and set(got) == {"steps", "done", "phase"}, got


def test_n6_6_a_finished_reply_and_its_stored_trace_carry_no_phase(served, engines):  # noqa: F811
    call = served[0]
    engines.older = CLARIFY
    out = _ask_with_id(call)
    assert "phase" not in json.dumps(out["trace"]) and "phase" not in out["result"], out
    assert out["result"]["conclusion"] == 7 and out["result"]["agent"]["usage"]["fallback"] == "clarify", out
    status, after = call("GET", PROGRESS)
    assert status == 200 and after["done"] is True and after["phase"] == "stepwise", after


def test_n6_1_the_page_shows_the_three_fixed_lines_in_english_and_chinese():
    source = (ROOT / "docs/design/v2-workspace/app/src/AskProgress.jsx").read_text()
    built = (ROOT / "docs/design/v2-workspace/pipeline.js").read_text()
    zh = (ROOT / "docs/design/v2-workspace/i18n/zh-CN.pipeline.js").read_text()
    for line in LINES.values():
        assert line in source and line.replace("…", "\\u2026") in built, line      # esbuild writes … as \u2026
        assert re.search(rf'"{re.escape(line)}":\s*"[^"]+"', zh), line
    assert "Waiting for the server's first recorded step" not in source
    assert "className=\"pf-ist-log\"" in source and "data-phase" in source     # the existing log style; no new class
