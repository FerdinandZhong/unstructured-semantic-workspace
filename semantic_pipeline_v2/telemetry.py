"""Tracing (plan 2026-12-06 stage 1). Off unless V2_TRACE_DIR or PHOENIX_COLLECTOR_ENDPOINT is set: every helper is
then a no-op and the OpenTelemetry SDK is never imported. Spans carry metadata only; text of questions, passages and
replies is recorded only with V2_TRACE_CONTENT=full. Values of the secret settings are replaced by *** in every attribute."""
import contextlib
import functools
import json
import os
import time
from pathlib import Path

SECRET_ENV = ("MISTRAL_API_KEY", "CDE_TOKEN", "PHOENIX_API_KEY", "OPENAI_API_KEY")
_tracer = _provider = None
_secrets = ()
_collector = None   # {'ok': bool or None} of the last export to the collector; None when no collector is configured


def enabled():
    return _tracer is not None


def full():
    return os.environ.get("V2_TRACE_CONTENT") == "full"


def ui_url(env=os.environ):
    """The address of the tracing UI shown as a link (V2_TRACE_UI_URL), or None. Raises ValueError when it is not a plain
    http or https address."""
    value = (env.get("V2_TRACE_UI_URL") or "").strip()
    if not value:
        return None
    from urllib.parse import urlsplit
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.query or parts.fragment or "@" in parts.netloc or any(c.isspace() for c in value):
        raise ValueError("V2_TRACE_UI_URL must be an http or https address with no credential, query or fragment")
    return value


def trace_id():
    """The id of the running trace as 32 hex characters, or None when tracing is off or no span runs."""
    if _tracer is None:
        return None
    from opentelemetry import trace
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


def setup(env=os.environ, exporter=None):
    """Start tracing when a target is configured (or a test passes an exporter). Returns the provider, or None."""
    global _tracer, _provider, _secrets, _collector
    directory = (env.get("V2_TRACE_DIR") or "").strip()
    endpoint = (env.get("PHOENIX_COLLECTOR_ENDPOINT") or "").strip().rstrip("/")
    if not (directory or endpoint or exporter is not None):
        return None
    if _provider is not None:
        shutdown()
    _collector = None
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    provider = TracerProvider(resource=Resource.create({"service.name": "semantic-workspace"}))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(_safe(exporter)))
    if directory:
        provider.add_span_processor(SimpleSpanProcessor(_safe(_jsonl(Path(directory)))))
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        url = endpoint if endpoint.endswith("/v1/traces") else endpoint + "/v1/traces"
        key = (env.get("PHOENIX_API_KEY") or "").strip()
        otlp = OTLPSpanExporter(endpoint=url, **({"headers": {"authorization": f"Bearer {key}"}} if key else {}))
        _collector = {"ok": None}
        provider.add_span_processor(BatchSpanProcessor(_safe(_watched(otlp, _collector))))
    _secrets = tuple(s for k, v in env.items() if k in SECRET_ENV and (s := (v or "").strip()))
    _provider, _tracer = provider, provider.get_tracer("semantic_pipeline_v2")
    from pydantic_ai import Agent
    from pydantic_ai.models.instrumented import InstrumentationSettings
    Agent.instrument_all(InstrumentationSettings(tracer_provider=provider, include_content=full()))
    return provider


def collector_state():
    """"ok" or "failing" by the last export to the collector, "unknown" before the first, None with no collector."""
    if _collector is None:
        return None
    return "unknown" if _collector["ok"] is None else "ok" if _collector["ok"] else "failing"


def _watched(exporter, state):
    """The exporter, unchanged, with the result of each export remembered in `state` (one writer: the batch thread)."""
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

    class Watched(SpanExporter):
        def export(self, spans):
            try:
                result = exporter.export(spans)
            except Exception:
                state["ok"] = False
                raise
            state["ok"] = result == SpanExportResult.SUCCESS
            return result

        def shutdown(self):
            exporter.shutdown()

        def force_flush(self, timeout_millis=30000):
            return exporter.force_flush(timeout_millis)

    return Watched()


def shutdown():
    global _tracer, _provider, _secrets, _collector
    if _provider is not None:
        from pydantic_ai import Agent
        Agent.instrument_all(False)
        _provider.shutdown()
    _tracer = _provider = _collector = None
    _secrets = ()


def _jsonl(directory):
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.jsonl"

    class Jsonl(SpanExporter):
        def export(self, spans):
            with open(path, "a", encoding="utf-8") as f:
                for s in spans:
                    f.write(json.dumps({
                        "name": s.name, "trace_id": f"{s.context.trace_id:032x}", "span_id": f"{s.context.span_id:016x}",
                        "parent_id": f"{s.parent.span_id:016x}" if s.parent else None, "start_ns": s.start_time,
                        "end_ns": s.end_time, "status": s.status.status_code.name,
                        "attributes": {k: _clean(v) for k, v in dict(s.attributes).items()},
                    }, ensure_ascii=False, default=str) + "\n")
            return SpanExportResult.SUCCESS

    return Jsonl()


def _safe(exporter):
    """Every exporter sits behind this filter, so the spans of any library pass it: attributes are cleaned, and the
    events and the status text are dropped (an exception's message and stack may hold a key, provider text or a
    passage); the exception's type is kept as `error.type`."""
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExporter
    from opentelemetry.trace import Status

    def safe(s):
        attributes = {k: _clean(v) for k, v in dict(s.attributes or {}).items()}
        kind = next((e.attributes.get("exception.type") for e in s.events if e.name == "exception" and e.attributes), None)
        if kind:
            attributes.setdefault("error.type", str(kind).rsplit(".", 1)[-1])
        return ReadableSpan(name=s.name, context=s.context, parent=s.parent, resource=s.resource, attributes=attributes,
                            links=s.links, kind=s.kind, status=Status(s.status.status_code), start_time=s.start_time,
                            end_time=s.end_time, instrumentation_scope=s.instrumentation_scope)

    class Safe(SpanExporter):
        def export(self, spans):
            return exporter.export([safe(s) for s in spans])

        def shutdown(self):
            exporter.shutdown()

        def force_flush(self, timeout_millis=30000):
            return exporter.force_flush(timeout_millis)

    return Safe()


MAX_TEXT = 4000     # characters of one attribute value


def _clean(value):
    if isinstance(value, str):
        for secret in _secrets:
            value = value.replace(secret, "***")
        return value[:MAX_TEXT]
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (list, tuple)) and all(isinstance(v, (str, bool, int, float)) for v in value):
        return [_clean(v) for v in value]
    return _clean(json.dumps(value, ensure_ascii=False, default=str))


def note(**attributes):
    """Set attributes on the running span. A no-op when tracing is off or no span runs."""
    if _tracer is None:
        return
    from opentelemetry import trace
    current = trace.get_current_span()
    for key, value in attributes.items():
        if value is not None:
            current.set_attribute(key, _clean(value))


def content(**attributes):
    """Like `note`, for text of questions, passages and replies: recorded only with V2_TRACE_CONTENT=full."""
    if full():
        note(**attributes)


def usage(reply):
    """The token counts of a chat reply body, when the provider sent them."""
    counts = reply.get("usage") if isinstance(reply, dict) else None
    if not isinstance(counts, dict):
        return
    note(**{f"llm.token_count.{short}": counts.get(f"{short}_tokens") for short in ("prompt", "completion", "total")})


@contextlib.contextmanager
def span(name, kind="CHAIN", **attributes):
    if _tracer is None:
        yield None
        return
    with _tracer.start_as_current_span(name) as current:
        current.set_attribute("openinference.span.kind", kind)
        note(**attributes)
        yield current


def carry(fn):
    """`fn` for a worker thread, run under the caller's running span, so its spans stay in the caller's trace.
    `fn` itself when tracing is off."""
    if _tracer is None:
        return fn
    from opentelemetry import context
    current = context.get_current()

    def inner(*args, **kwargs):
        token = context.attach(current)
        try:
            return fn(*args, **kwargs)
        finally:
            context.detach(token)
    return inner


def traced(name, kind="CHAIN"):
    """A span around a method; the model name is read from `self.model` when the object has one."""
    def wrap(method):
        @functools.wraps(method)
        def inner(self, *args, **kwargs):
            if _tracer is None:
                return method(self, *args, **kwargs)
            with span(name, kind, **{"llm.model_name": getattr(self, "model", None)}):
                return method(self, *args, **kwargs)
        return inner
    return wrap


def question_attributes(payload):
    """What one Ask reply says about usage, for the question span: ids and counts only, never text."""
    def of(value, kind):
        return value if isinstance(value, kind) else kind()
    result = of(payload.get("result"), dict)
    agent = of(result.get("agent"), dict)
    steps = [s for s in of(agent.get("steps"), list) if isinstance(s, dict)]
    read = [of(s.get("args"), dict).get("passage_id") for s in steps if s.get("tool") == "read_passage"]
    out = {"ask.tool": payload.get("tool"), "ask.status": result.get("status"), "ask.dataset": result.get("dataset"),
           "ask.definitions": of(result.get("definitions"), list), "ask.citations": len(of(result.get("citations"), list)),
           "ask.tools": [s.get("tool") for s in steps], "ask.passages_read": list(dict.fromkeys(p for p in read if p)),
           "ask.model_calls": of(agent.get("usage"), dict).get("modelCalls")}
    return out
