"""Administration pages, plan 2026-12-07 task 2 (cases A4 to A9). Offline: fake clients, fixture span files."""
import json
import time
from pathlib import Path

import pytest

from semantic_pipeline_v2 import admin_status, guardrails, telemetry
from semantic_pipeline_v2.workspace import review_database
from test_original_text import Running
from test_catalog_graph import pg_bin, session

KEY = "sk-very-secret-key-123"
ENV = {"MISTRAL_API_KEY": KEY, "V2_CHAT_BASE_URL": "https://llm.internal.example:8443/v1/hidden/path",
       "V2_TRACE_DIR": "/x", "V2_TRACE_CONTENT": "full", "V2_TRACE_UI_URL": "https://phoenix.example:6006/ui",
       "V2_GUARD_MODEL": "guard-m", "V2_ANSWER_MODEL": "answer-m"}


class Guard:
    model = "guard-m"


def test_a4_status_shape(monkeypatch):
    monkeypatch.setattr(telemetry, "enabled", lambda: True)
    out = admin_status.status({"MISTRAL_API_KEY": KEY, "V2_TRACE_DIR": "/x", "PHOENIX_COLLECTOR_ENDPOINT": "http://h:6006",
                               "V2_TRACE_UI_URL": "http://h:6006", "V2_ANSWER_MODEL": "answer-m"}, Guard())
    assert out["tracing"] == {"enabled": True, "targets": ["phoenix", "folder"], "content": "metadata", "ui_url": "http://h:6006", "collector": None}
    assert out["guardrails"]["active"] is True and out["guardrails"]["model"] == "guard-m" and out["guardrails"]["on_failure"] == "flag"
    assert [c["id"] for c in out["guardrails"]["cards"]] == [c["id"] for c in guardrails.CATALOG]
    assert all(c["applied"] is True for c in out["guardrails"]["cards"])
    assert [m["role"] for m in out["models"]] == ["chat", "ocr", "transcribe", "embed"]
    chat = out["models"][0]
    assert chat["address"] == "Mistral (default)" and chat["key"] == "saved"
    assert {"use": "answer", "model": "answer-m"} in chat["models"]
    assert out["embedding"] == {"model": "mistral-embed", "dimension": 1024}


def test_a4_everything_off():
    out = admin_status.status({}, None)
    assert out["tracing"] == {"enabled": False, "targets": [], "content": "metadata", "ui_url": None, "collector": None}
    assert out["guardrails"]["active"] is False and out["guardrails"]["model"] is None
    assert {m["key"] for m in out["models"]} == {"missing"}


def test_a5_no_secret_and_no_address_detail(monkeypatch):
    out = admin_status.status(ENV, Guard())
    text = json.dumps(out)
    assert KEY not in text and "hidden" not in text and "/v1" not in text
    assert out["models"][0]["address"] == "https://llm.internal.example:8443"
    for bad in ("https://user:pw@h.example/v1", "https://h.example/v1?token=abc"):
        text = json.dumps(admin_status.status({"V2_CHAT_BASE_URL": bad}, None))
        assert "pw" not in text and "abc" not in text and "user" not in text


def span(trace, name, start, end=None, parent=None, status="OK", **attributes):
    return {"name": name, "trace_id": trace, "span_id": name + trace, "parent_id": parent, "start_ns": int(start * 1e9),
            "end_ns": int((end or start + 1) * 1e9), "status": status, "attributes": attributes}


def test_a7_runs(tmp_path):
    now = time.time()
    rows = [span("t1", "ask.question", now - 100, now - 98, status="OK", **{"guardrails.input": "ok", "guardrails.output": "blocked", "input.value": "SECRET QUESTION"}),
            span("t1", "provider.chat", now - 99, now - 98.5, parent="x", **{"llm.token_count.total": 14}),
            span("t1", "provider.chat", now - 99, now - 98.5, parent="x", **{"llm.token_count.total": 6}),
            span("t2", "ingest.file", now - 50, now - 49, status="ERROR"),
            span("t3", "ask.question", now - 3 * 86400, now - 3 * 86400 + 1)]          # outside 24 hours
    (tmp_path / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    out = admin_status.runs(tmp_path, now)
    assert out["available"] is True and [r["trace_id"] for r in out["runs"]] == ["t2", "t1"]       # newest first
    ask = out["runs"][1]
    assert ask["kind"] == "ask" and ask["status"] == "ok" and ask["model_calls"] == 2 and ask["duration_ms"] == 2000
    assert ask["guard_input"] == "ok" and ask["guard_output"] == "blocked" and set(ask) == {
        "trace_id", "time", "kind", "status", "duration_ms", "model_calls", "guard_input", "guard_output"}
    assert out["runs"][0]["status"] == "error"
    assert out["totals"] == {"runs": 2, "errors": 1, "avg_duration_ms": 1500, "tokens": 20}
    assert "SECRET QUESTION" not in json.dumps(out)


def test_a7_limit_and_unavailable(tmp_path):
    now = time.time()
    (tmp_path / "a.jsonl").write_text("\n".join(json.dumps(span(f"t{i}", "ask.question", now - 10 - i)) for i in range(60)))
    out = admin_status.runs(tmp_path, now)
    assert len(out["runs"]) == 50 and out["totals"]["runs"] == 60
    assert admin_status.runs(None, now) == {"available": False, "runs": [], "totals": {"runs": 0, "errors": 0, "avg_duration_ms": 0, "tokens": 0}}
    assert admin_status.runs(tmp_path / "missing", now)["available"] is False


def test_a8_test_role():
    def fine():
        pass

    def broken():
        raise ConnectionError("https://h/?key=" + KEY)
    assert admin_status.test_role("chat", {"chat": fine}) == {"role": "chat", "ok": True, "detail": "OK"}
    assert admin_status.test_role("ocr", {"ocr": broken}) == {"role": "ocr", "ok": False, "detail": "ConnectionError"}
    with pytest.raises(ValueError):
        admin_status.test_role("nope", {})


def test_a9_ui_url_validation():
    for bad in ("http://h:6006/?a=1", "http://h:6006/#x"):
        with pytest.raises(ValueError):
            telemetry.ui_url({"V2_TRACE_UI_URL": bad})
    assert telemetry.ui_url({}) is None
    assert telemetry.ui_url({"V2_TRACE_UI_URL": " http://h:6006/ "}) == "http://h:6006/"
    for bad in ("ftp://h", "javascript:alert(1)", "h:6006", "https://u:p@h/"):
        with pytest.raises(ValueError):
            telemetry.ui_url({"V2_TRACE_UI_URL": bad})


def test_a9_ask_reply_carries_the_trace_id():
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from semantic_pipeline_v2 import ask_actions

    class Req:
        def __init__(self):
            self.server, self.sent = type("S", (), {"guard": None})(), []

        def send_json(self, status, value, headers=()):
            self.sent.append(value)

    def handler(req, principal, writer, store, body):
        req.send_json(200, {"tool": "answer", "result": {"status": "answered", "summary": "s"}})
    original = ask_actions._ask_checked
    ask_actions._ask_checked = handler
    try:
        req = Req()
        ask_actions._ask(req, {"datasets": ["d"]}, None, None, {"dataset": "d", "text": "q"})
        assert "trace_id" not in req.sent[0]                       # tracing off: the reply is as before
        telemetry.setup({}, exporter=InMemorySpanExporter())
        try:
            req = Req()
            ask_actions._ask(req, {"datasets": ["d"]}, None, None, {"dataset": "d", "text": "q"})
            assert len(req.sent[0]["trace_id"]) == 32
        finally:
            telemetry.shutdown()
    finally:
        ask_actions._ask_checked = original


def test_a6_endpoints_and_access(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database, Running(database, tmp_path) as run:
        run.server.guard = None
        run.server.admin_clients = {"chat": lambda: None}
        status, out = run.call("GET", "/api/admin/status")
        assert status == 200 and out["guardrails"]["active"] is False and "models" in out
        assert run.call("GET", "/api/admin/runs")[0] == 200
        assert run.call("POST", "/api/admin/models/test", {"role": "chat"})[1] == {"role": "chat", "ok": True, "detail": "OK"}
        assert run.call("POST", "/api/admin/models/test", {"role": "nope"})[0] == 400
        assert run.call("POST", "/api/admin/models/test", {})[0] == 400
        reader = session(run.call, "finance_reader")
        for method, path, body in (("GET", "/api/admin/status", None), ("GET", "/api/admin/runs", None),
                                   ("POST", "/api/admin/models/test", {"role": "chat"})):
            assert run.call(method, path, body, headers=reader)[0] == 403, path
            assert run.call(method, path, body, headers={"Cookie": ""})[0] == 401, path


# ---- review fixes, 7 December 2026 ----
def test_r1_the_check_does_not_follow_a_redirect():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = {"MISTRAL_API_KEY": KEY, "V2_CHAT_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1"}
        out = admin_status.test_role("chat", admin_status.live_clients(env))
    finally:
        server.shutdown()
    assert out["ok"] is False and len(hits) == 1


def test_r2_bad_bytes_and_a_list_trace_id(tmp_path):
    now = time.time()
    good = json.dumps(span("t1", "ask.question", now - 10)).encode()
    cut = json.dumps(span("t2", "ask.question", now - 20, **{"input.value": "é"}), ensure_ascii=False).encode()
    cut = cut[:cut.index("é".encode()) + 1]                       # a line cut inside a two-byte character
    listed = json.dumps({**json.loads(good), "trace_id": ["x"]}).encode()
    (tmp_path / "a.jsonl").write_bytes(good + b"\n" + cut + b"\n" + listed + b"\n")
    out = admin_status.runs(tmp_path, now)
    assert [r["trace_id"] for r in out["runs"]] == ["t1"]


def test_r4_card_titles_in_the_page_and_chinese():
    root = Path(__file__).resolve().parents[1] / "docs/design/v2-workspace"
    page = (root / "app/src/Admin.jsx").read_text(encoding="utf-8")
    chinese = "".join((root / "i18n" / n).read_text(encoding="utf-8") for n in ("zh-CN.pipeline.js", "zh-CN.shell.js"))
    for card in guardrails.CATALOG:
        assert f"{card['id']}: '{card['title']}'" in page, card["id"]
        for field in ("title", "summary", "definition"):
            assert f'"{card[field]}":' in chinese, (card["id"], field)


def test_r9_invalid_address_text_has_chinese():
    root = Path(__file__).resolve().parents[1] / "docs/design/v2-workspace"
    assert admin_status._address("chat", {"V2_CHAT_BASE_URL": "nope"}) == "invalid address setting"
    assert '"invalid address setting":' in (root / "i18n/zh-CN.pipeline.js").read_text(encoding="utf-8")
    assert "'invalid address setting'" in (root / "app/src/Admin.jsx").read_text(encoding="utf-8")


def test_r10_a_bad_dimension_does_not_break_status():
    out = admin_status.status({"V2_EMBED_DIMENSION": "abc"}, None)
    assert out["embedding"]["dimension"] == "invalid setting"


# --- live findings of 7 December 2026 (L1, L3)
def test_l1_status_reports_the_collector_state(monkeypatch):
    monkeypatch.setattr(telemetry, "collector_state", lambda: "failing")
    assert admin_status.status({"PHOENIX_COLLECTOR_ENDPOINT": "http://h:6006"}, None)["tracing"]["collector"] == "failing"


def test_l3_agent_run_counts_every_model_call_and_token_once(tmp_path):
    now = time.time()
    rows = [span("t1", "ask.question", now - 100, now - 98)]
    rows += [span("t1", "provider.chat", now - 99, now - 98.5, parent="x", **{"llm.token_count.total": 10}) for _ in range(4)]
    rows += [span("t1", "chat mistral-large-latest", now - 99, now - 98.5, parent="x",
                  **{"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 30, "gen_ai.usage.output_tokens": 5}),
             span("t1", "invoke_agent understand", now - 99, now - 98.5, parent="x",
                  **{"gen_ai.operation.name": "invoke_agent", "gen_ai.aggregated_usage.input_tokens": 30, "gen_ai.aggregated_usage.output_tokens": 5})]
    (tmp_path / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    out = admin_status.runs(tmp_path, now)
    assert out["runs"][0]["model_calls"] == 5 and out["totals"]["tokens"] == 75
