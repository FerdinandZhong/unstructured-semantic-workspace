"""Stage 1 tracing (plan 2026-12-06): off means off; one span per provider call; no content and no secret by default."""
import io
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from semantic_pipeline_v2 import telemetry
from semantic_pipeline_v2.interpreter import ChatError, MistralChat

KEY = "k-secret-123"


class Opener:
    def __init__(self, body=None, error=None):
        self.body, self.error = body, error

    def open(self, request, timeout=None):
        if self.error:
            raise self.error
        return io.BytesIO(json.dumps(self.body).encode())


REPLY = {"choices": [{"finish_reason": "stop", "message": {"content": "{\"ok\": true}"}}],
         "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}}


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    telemetry.setup({"MISTRAL_API_KEY": KEY}, exporter=exporter)
    yield exporter
    telemetry.shutdown()


def test_b1_off_means_off(tmp_path):
    telemetry.shutdown()
    assert telemetry.setup({}) is None
    with telemetry.span("x", a=1) as s:
        assert s is None
    telemetry.note(a=1)
    assert MistralChat(KEY, "m", opener=Opener(REPLY)).complete("s", "u") == "{\"ok\": true}"
    assert telemetry.carry(len) is len
    # in a fresh process: every helper runs and the tracing SDK is never imported
    code = ("import sys\nfrom semantic_pipeline_v2 import telemetry\nassert telemetry.setup({}) is None\n"
            "with telemetry.span('x', a=1) as s:\n    telemetry.note(a=1); telemetry.content(b='t'); telemetry.usage({})\n"
            "assert s is None and telemetry.carry(len) is len\nassert 'opentelemetry.sdk' not in sys.modules\n")
    import subprocess
    import sys
    done = subprocess.run([sys.executable, "-B", "-c", code], cwd=tmp_path.parent, capture_output=True, text=True,
                          env={"PYTHONPATH": str(Path(telemetry.__file__).parents[1]), "PATH": ""})
    assert done.returncode == 0, done.stderr
    assert list(tmp_path.iterdir()) == []


def test_b2_a_provider_call_is_one_llm_span(spans):
    MistralChat(KEY, "mistral-small-latest", opener=Opener(REPLY)).complete("system text", "user text")
    (s,) = spans.get_finished_spans()
    assert s.name == "provider.chat" and s.attributes["openinference.span.kind"] == "LLM"
    assert s.attributes["llm.model_name"] == "mistral-small-latest"
    assert s.attributes["llm.token_count.prompt"] == 11 and s.attributes["llm.token_count.total"] == 14
    assert s.status.status_code.name in ("UNSET", "OK")


def test_b3_a_failed_call_is_recorded(spans):
    error = HTTPError("https://example.invalid", 429, "rate", {}, None)
    with pytest.raises(ChatError):
        MistralChat(KEY, "m", opener=Opener(error=error)).complete("s", "u")
    (s,) = spans.get_finished_spans()
    assert s.status.status_code.name == "ERROR"


def test_b4_no_content_by_default(spans, monkeypatch):
    monkeypatch.delenv("V2_TRACE_CONTENT", raising=False)
    MistralChat(KEY, "m", opener=Opener(REPLY)).complete("system text", "user text")
    telemetry.content(input="user text")
    blob = json.dumps([dict(s.attributes) for s in spans.get_finished_spans()])
    assert "user text" not in blob and "system text" not in blob and '{\\"ok\\": true}' not in blob and '"ok"' not in blob


def test_b5_secrets_are_scrubbed(spans):
    with telemetry.span("x", detail=f"Bearer {KEY}"):
        telemetry.note(other=f"key={KEY}")
    (s,) = spans.get_finished_spans()
    assert KEY not in json.dumps(dict(s.attributes)) and "***" in s.attributes["detail"]


def test_b6_jsonl_output(tmp_path):
    telemetry.shutdown()
    telemetry.setup({"V2_TRACE_DIR": str(tmp_path)})
    with telemetry.span("outer", n=1):
        with telemetry.span("inner"):
            pass
    telemetry.shutdown()
    (file,) = tmp_path.glob("*.jsonl")
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    inner, outer = rows
    assert outer["name"] == "outer" and outer["attributes"]["n"] == 1 and outer["parent_id"] is None
    assert inner["parent_id"] == outer["span_id"] and inner["trace_id"] == outer["trace_id"]
    assert {"start_ns", "end_ns", "status"} <= set(inner)


def test_b7_the_agent_library_emits_spans(spans):
    from pydantic_ai import Agent
    from pydantic_ai.models.test import TestModel
    Agent(TestModel(), instructions="the-system-words").run_sync("the-question-words")
    done = spans.get_finished_spans()
    assert done
    blob = json.dumps([dict(s.attributes) for s in done], default=str)
    assert "the-question-words" not in blob and "the-system-words" not in blob


def test_b8_usage_feedback_fields():
    payload = {"tool": "answer", "requestId": "abc", "result": {
        "status": "answered", "dataset": "manufacturing", "definitions": ["d1", "d2"], "citations": [{"id": "c1"}],
        "agent": {"usage": {"modelCalls": 4, "toolCalls": 3},
                  "steps": [{"tool": "find_concepts", "args": {"words": "po"}},
                            {"tool": "read_passage", "args": {"passage_id": "P2"}},
                            {"tool": "read_passage", "args": {"passage_id": "P2"}}]}}}
    assert telemetry.question_attributes(payload) == {
        "ask.tool": "answer", "ask.status": "answered", "ask.dataset": "manufacturing",
        "ask.definitions": ["d1", "d2"], "ask.citations": 1, "ask.tools": ["find_concepts", "read_passage", "read_passage"],
        "ask.passages_read": ["P2"], "ask.model_calls": 4}


SITES = {"interpreter.py": "provider.chat", "evidence_labeler.py": "provider.chat", "concept_induction.py": "provider.chat",
         "concept_catalog.py": "provider.chat", "talk_to_data.py": "provider.chat", "ocr.py": "provider.ocr",
         "transcribe.py": "provider.transcribe", "chunk_index.py": "provider.embed"}


def test_every_provider_call_site_is_traced():
    from pathlib import Path
    root = Path(telemetry.__file__).parent
    for name, span_name in SITES.items():
        assert f'@telemetry.traced("{span_name}"' in (root / name).read_text(), name
    server = (root / "workspace_server.py").read_text()
    assert "telemetry.setup()" in server and '@telemetry.traced("ingest.file")' in server
    assert 'telemetry.span("ask.question"' in (root / "ask_actions.py").read_text()


def _everything(spans):
    return json.dumps([[dict(s.attributes), [(e.name, dict(e.attributes)) for e in s.events], s.status.description]
                       for s in spans.get_finished_spans()], default=str)


def test_exception_text_never_reaches_an_exporter(spans):
    with pytest.raises(ValueError):
        with telemetry.span("x"):
            raise ValueError(f"boom {KEY} some passage text")
    (s,) = spans.get_finished_spans()
    assert s.status.status_code.name == "ERROR" and s.status.description is None and not s.events
    assert s.attributes["error.type"] == "ValueError"
    assert KEY not in _everything(spans) and "passage text" not in _everything(spans)


def test_spans_of_another_library_are_cleaned_too(spans):
    tracer = telemetry._provider.get_tracer("another-library")
    with tracer.start_as_current_span("theirs") as s:
        s.set_attribute("detail", f"Bearer {KEY} " + "x" * 9000)
        s.record_exception(RuntimeError(f"provider said {KEY}"))
    (done,) = spans.get_finished_spans()
    assert KEY not in _everything(spans) and not done.events
    assert done.attributes["error.type"] == "RuntimeError" and len(done.attributes["detail"]) <= 4000


def test_a_span_in_a_pool_worker_keeps_its_parent(spans, monkeypatch):
    from semantic_pipeline_v2.evidence_links import _pool_map
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "2")

    def work(i):
        with telemetry.span("child", n=i):
            return i

    with telemetry.span("parent"):
        assert _pool_map(work, [1, 2, 3]) == [1, 2, 3]
    done = {s.name: s for s in spans.get_finished_spans() if s.name == "parent"}
    children = [s for s in spans.get_finished_spans() if s.name == "child"]
    assert len(children) == 3
    assert all(c.parent is not None and c.parent.span_id == done["parent"].context.span_id for c in children)


def test_setup_twice_and_the_file_name(tmp_path):
    import os
    telemetry.shutdown()
    first = telemetry.setup({"V2_TRACE_DIR": str(tmp_path)})
    second = telemetry.setup({"V2_TRACE_DIR": str(tmp_path)})
    assert second is not first and telemetry._provider is second
    with telemetry.span("x"):
        pass
    telemetry.shutdown()
    files = [f for f in tmp_path.glob("*.jsonl") if f.read_text()]
    assert len(files) == 1 and f"-{os.getpid()}.jsonl" in files[0].name


def test_odd_reply_shapes_never_raise(spans):
    with telemetry.span("x"):
        telemetry.usage({"usage": "n/a"})
        telemetry.usage({"usage": [1]})
        telemetry.usage("text")
    payload = {"tool": "answer", "result": {"agent": {"usage": "n/a", "steps": [{"tool": "read_passage", "args": None}, "odd", None]},
                                              "definitions": "d", "citations": 3}}
    out = telemetry.question_attributes(payload)
    assert out["ask.passages_read"] == [] and out["ask.tools"] == ["read_passage"] and out["ask.model_calls"] is None
    assert telemetry.question_attributes({"result": "text"})["ask.status"] is None
