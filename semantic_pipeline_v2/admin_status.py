"""What the administration pages show (plan 2026-12-07): tracing state, guard cards, provider addresses and models, and
recent runs read from the trace folder. Read-only. Nothing here returns a key, a header, an address path or a question."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import guardrails, providers, telemetry
from .ocr import NoRedirects

DAY = 86400
ROOTS = {"ask.question": "ask", "ingest.file": "ingest"}
MAX_RUNS = 50
EMPTY = {"runs": 0, "errors": 0, "avg_duration_ms": 0, "tokens": 0}


def _address(role, env):
    """Scheme and host only, or the word for the default; never a path, query or user part."""
    try:
        base = providers.base_url(role, env)
    except ValueError:
        return "invalid address setting"
    if base == providers.DEFAULT_BASE:
        return "Mistral (default)"
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}"


def _chat_models(env):
    from .answer_path import DEFAULT_ANSWER_MODEL
    from .ask_agent.loop import DEFAULT_MODEL as AGENT
    from .ask_verify import MODEL as VERIFY
    from .interpreter import DEFAULT_MODEL as INTERPRETER

    def named(var, default):
        return (env.get(var) or "").strip() or default
    return [{"use": use, "model": model} for use, model in (
        ("interpreter", named("V2_INTERPRETER_MODEL", INTERPRETER)), ("shortlist", named("V2_SHORTLIST_MODEL", "default")),
        ("decision", named("V2_DECISION_MODEL", "default")), ("answer", named("V2_ANSWER_MODEL", DEFAULT_ANSWER_MODEL)),
        ("ask verify", named("V2_ASK_VERIFY_MODEL", VERIFY)), ("ask agent", named("V2_ASK_AGENT_MODEL", AGENT)),
        ("guard", named("V2_GUARD_MODEL", "not set")))]


def status(env=os.environ, guard=None, choices=None):
    targets = [name for name, var in (("phoenix", "PHOENIX_COLLECTOR_ENDPOINT"), ("folder", "V2_TRACE_DIR"))
               if (env.get(var) or "").strip()]
    try:
        ui = telemetry.ui_url(env)
    except ValueError:
        ui = None
    key = "saved" if (env.get("MISTRAL_API_KEY") or "").strip() else "missing"
    try:
        dimension = providers.embed_dimension(env)
    except ValueError:
        dimension = "invalid setting"
    embed = {"model": providers.embed_model(env), "dimension": dimension}
    models = {"chat": _chat_models(env),
              "ocr": [{"use": "ocr", "model": (env.get("MISTRAL_OCR_MODEL") or "").strip() or "default"}],
              "transcribe": [{"use": "transcription", "model": (env.get("MISTRAL_AUDIO_MODEL") or "").strip() or "default"}],
              "embed": [{"use": "embeddings", "model": embed["model"]}]}
    unreadable = getattr(choices, "unavailable", False)      # guard_cards.Unavailable: the stored choices could not be read
    off, unknown = guardrails.cards_off(env, choices)
    setting = guardrails.cards_off(env)[0]
    choices = choices or {}

    def card(c):
        made = choices.get(c["id"])
        return {**c, "applied": c["id"] not in off, "state": "off" if c["id"] in off else "on",
                "source": "admin" if made else "setting" if c["id"] in setting else "default",
                **({"changedBy": made.get("by"), "changedAt": made.get("at")} if made else {})}
    return {"tracing": {"enabled": telemetry.enabled(), "targets": targets,
                        "content": "full" if env.get("V2_TRACE_CONTENT") == "full" else "metadata", "ui_url": ui,
                        "collector": telemetry.collector_state()},
            "guardrails": {"active": guard is not None, "model": getattr(guard, "model", None) if guard is not None else None,
                           "cards": [card(c) for c in guardrails.CATALOG],
                           "unknown_cards": unknown, "on_failure": "flag", **({"choicesUnavailable": True} if unreadable else {})},
            "models": [{"role": role, "address": _address(role, env), "models": models[role], "key": key}
                       for role in providers.ROLES],
            "embedding": embed}


def _spans(directory, since):
    for path in sorted(Path(directory).glob("*.jsonl")):
        try:
            if path.stat().st_mtime < since:
                continue
            # ponytail: the whole history is parsed on each request; add a size cap or an index if trace folders grow
            with open(path, encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and isinstance(row.get("attributes"), dict) and isinstance(row.get("trace_id"), str):
                        yield row
        except OSError:
            continue


def runs(directory, now=None):
    """The runs of the last 24 hours, newest first (at most 50), with totals over all of them."""
    now = time.time() if now is None else now
    if not directory or not Path(directory).is_dir():
        return {"available": False, "runs": [], "totals": dict(EMPTY)}
    since = now - DAY
    roots, calls, tokens = {}, {}, {}
    for row in _spans(directory, since):
        trace, name, attributes = row.get("trace_id"), str(row.get("name", "")), row["attributes"]
        if name in ROOTS and isinstance(row.get("start_ns"), int) and row["start_ns"] / 1e9 >= since:
            roots[trace] = row
        chat = attributes.get("gen_ai.operation.name") == "chat"
        if name.startswith("provider.") or chat:
            calls[trace] = calls.get(trace, 0) + 1
        count = attributes.get("llm.token_count.total")
        if not isinstance(count, int) and chat:     # a span of the agent library; its parent span repeats these, so only chat counts
            parts = [attributes.get(f"gen_ai.usage.{k}_tokens") for k in ("input", "output")]
            count = sum(parts) if all(isinstance(p, int) for p in parts) else None
        if isinstance(count, int):
            tokens[trace] = tokens.get(trace, 0) + count
    found = []
    for trace, row in roots.items():
        attributes = row["attributes"]
        end = row.get("end_ns") if isinstance(row.get("end_ns"), int) else row["start_ns"]
        found.append({"trace_id": trace, "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(row["start_ns"] / 1e9)),
                      "kind": ROOTS[row["name"]], "status": "error" if row.get("status") == "ERROR" else "ok",
                      "duration_ms": round((end - row["start_ns"]) / 1e6), "model_calls": calls.get(trace, 0),
                      "guard_input": attributes.get("guardrails.input"), "guard_output": attributes.get("guardrails.output")})
    found.sort(key=lambda r: r["time"], reverse=True)
    totals = {"runs": len(found), "errors": sum(r["status"] == "error" for r in found),
              "avg_duration_ms": round(sum(r["duration_ms"] for r in found) / len(found)) if found else 0,
              "tokens": sum(tokens.get(r["trace_id"], 0) for r in found)}
    return {"available": True, "runs": found[:MAX_RUNS], "totals": totals}


def live_clients(env=os.environ):
    """One zero-argument check per role: a GET of the provider's model list with the saved key. No model is called."""
    def check(role):
        def run():
            key = (env.get("MISTRAL_API_KEY") or "").strip()
            if not key:
                raise PermissionError("no key")
            request = Request(providers.base_url(role, env) + "/models", headers={"Authorization": f"Bearer {key}"})
            with build_opener(NoRedirects()).open(request, timeout=8) as reply:
                reply.read(1)
        return run
    return {role: check(role) for role in providers.ROLES}


def test_role(role, clients):
    """{role, ok, detail}: detail is "OK" or the name of the error type, never its text."""
    if role not in providers.ROLES:
        raise ValueError("Unknown role")
    try:
        clients[role]()
    except Exception as error:  # noqa: BLE001 - any failure of the check is a result, not a crash
        return {"role": role, "ok": False, "detail": type(error).__name__}
    return {"role": role, "ok": True, "detail": "OK"}
