"""Ask as an agent loop (stage 1, behind V2_ASK_AGENT=1). `answer` is called by `ask_actions._ask` for the answer branch and
returns the reply shape the page already reads (status answered / clarify / refused, conclusion, citations, assumed,
hints, plus `agent`: model, usage and the trace of every tool call). Pydantic AI loads only when the switch is on."""
import contextvars
from functools import lru_cache
import os
import uuid

from .. import ask_trace
from ..chunk_index import visible as chunk_visible
from ..extracted_fields import mask_extracted

# What `ask_actions` sets for one request when the older path answers first (V2_ASK_FIRST=planner): {"seconds": the
# time the older path left, "plan": the plan step on or off}. `loop.budget` and `loop.planning` read it; None is as before.
LIMITS = contextvars.ContextVar("ask_agent_limits", default=None)

# The machine code of each refusal the loop builds (`code`; the reply carries it as agent.refusal: present in the API
# response's `agent` object, not shown by the page). A finding:
# the run finished and concluded that no supported answer exists, or an access decision. Not finished: the run stopped
# before it could conclude. ask_actions keeps an older clarification only over a refusal that did not finish.
FINDINGS = frozenset({"out_of_scope", "not_held", "evaluator_gap", "withheld", "refused"})
NOT_FINISHED = frozenset({"not_checked", "budget", "limit", "timeout", "failed"})


def enabled():
    return os.environ.get("V2_ASK_AGENT", "").strip() == "1"


# True inside one rescue run (V2_ASK_RESCUE, `ask_actions._one_path`): the loop then has the one-loop tools, skills and code
# checks without the whole route being the loop's. Set around the one `answer` call, reset after it.
RESCUE = contextvars.ContextVar("ask_agent_rescue", default=False)


def one_loop():
    """V2_ASK_LOOP=1: the one-loop Ask (docs/plans/2026-12-11-v2-ask-one-loop.md). The loop alone answers, with the code
    checks of L5 and the skills. Off: every check, tool and route is as before. A rescue run (RESCUE) has the loop's tools and
    checks too."""
    return os.environ.get("V2_ASK_LOOP", "").strip() == "1" or RESCUE.get()


def whole_loop():
    """V2_ASK_LOOP=1 only: the route itself is the loop (`ask_actions._loop_alone`), not a rescue inside the router."""
    return os.environ.get("V2_ASK_LOOP", "").strip() == "1"


def rescue_enabled():
    """V2_ASK_RESCUE=1 with V2_ASK_ROUTE=one and the agent on (V2_ASK_AGENT=1): a process give-up of the router's direct or summary path runs the loop once."""
    return (os.environ.get("V2_ASK_RESCUE", "").strip() == "1" and os.environ.get("V2_ASK_ROUTE", "").strip().lower() == "one"
            and enabled())


def ontology_of(releases, dataset, release):
    """The ontology stored with catalog release `release` of the dataset (V2_ONTOLOGY, S5-7), or None: the release Ask
    answers from, so an earlier release reads its own."""
    from ..publish import released_ontology
    return released_ontology(releases, dataset, release) if releases is not None and release is not None else None


def foundation_of(dataset, released):
    """The foundation the lookup tool reads (A5): with V2_ASK_ONTOLOGY set, the GIVEN ontology and model mapping of the
    dataset, read without a release (decision D1), with the entity types a release added merged when they have a table
    mapping (`released`: the ontology of the catalog's release, or None). None with the switch unset or no given files."""
    if os.environ.get("V2_ASK_ONTOLOGY", "").strip() in ("", "0"):
        return None
    from .. import foundation as fd
    from ..ontology_paths import with_release
    state = tuple((str(p), p.stat().st_mtime_ns if p.is_file() else None) for p in fd.files(dataset))
    given = _given(dataset, state)
    return with_release(given, released) if given is not None and released else given


@lru_cache(maxsize=4)
def _given(dataset, state):
    """The given foundation of a dataset, read once per file state (paths and modification times), as
    `physical_mapping._model` caches the model file. Never changed by a caller: `with_release` builds a new one."""
    from .. import foundation as fd
    return fd.load(dataset, environ={fd.SWITCH: "1"})


def _ended(out):
    """Mark the decide stage when the run came to a result (an answer, a clarification, a write, or a refusal it
    concluded). A run that stopped before it could conclude (NOT_FINISHED: a timeout, a spent budget or step limit, a
    failure) keeps the stage that was running, so the stored steps say where it stopped (AO-14); a run that reached the
    evaluator marked decide itself."""
    if not (out.get("kind") == "refuse" and out.get("code") in NOT_FINISHED):
        ask_trace.mark("decide")


def _amended(a):
    """One line that states the earlier value and the value in force, in the page language."""
    from .. import ui_lang
    if ui_lang.current() == ui_lang.ZH_TW:
        return f"{a['source']} 將 {a['earlier']} 變更為 {a['in_force']}：現行有效的是 {a['in_force']}，{a['earlier']} 是變更前的值。"
    if ui_lang.current() == ui_lang.ZH:
        return f"{a['source']} 将 {a['earlier']} 变更为 {a['in_force']}：现行有效的是 {a['in_force']}，{a['earlier']} 是变更前的值。"
    return f"{a['source']} changes {a['earlier']} to {a['in_force']}: {a['in_force']} is in force; {a['earlier']} is the earlier value."


def _reply(out, text, dataset, considered=()):
    base = {"question": text, "dataset": dataset, "definitions": [], "facts": [], "citations": [], "conclusion": None,
            "entities": [], "notes": []}
    if out["kind"] == "answer":
        return {**base, "status": "answered", "reason": None, "definitions": out["definitions"], "facts": out["facts"],
                "citations": out["citations"], "conclusion": out["conclusion"], "summary": out["sentence"],
                "comparison": out["comparison"], "plan": out["plan"], "checked": True,
                **({"amendment": out["amendment"], "caveats": [_amended(out["amendment"])]} if out.get("amendment") else {}),
                **({"groups": out["groups"]} if out.get("groups") else {}), **({"assumed": out["assumed"]} if out["assumed"] else {}),
                "notes": [f"Not found in the readable sources: {n}" for n in out.get("not_found") or ()]}
    if out["kind"] == "write":      # the write itself is the router's and the writer's: a click sends the request to the preview
        from . import loop
        said, label = loop._say("This asks to write data. Preview the write first; nothing is written before you confirm.",
                                "这是写入数据的请求。请先预览写入；确认之前不会写入任何内容。",
                                "這是寫入資料的請求。請先預覽寫入；確認之前不會寫入任何內容。"), \
            loop._say("Preview the write", "预览写入", "預覽寫入")
        return {**base, "status": "clarify", "reason": said, "summary": said, "hintKind": "choice",
                "hints": [{"label": label, "text": out["request"]}]}
    if out["kind"] == "clarify":
        hints = [{"label": c["label"], "text": c["reply"], **({"definition": c["definition"]} if c.get("definition") else {})}
                 for c in out["choices"]]
        # the definitions the clarification is about: those of its choices and of the plans the loop tried
        named = [c.get("definition") for c in out["choices"]] + list(considered) + list(out.get("definitions") or ())
        return {**base, "status": "clarify", "reason": out["question"], "summary": out["question"], "hints": hints[:6],
                "hintKind": "choice", "definitions": list(dict.fromkeys(d for d in named if d)),
                **({"clarifiedBy": "code"} if out.get("clarifiedBy") == "code" else {})}
    return {**base, "status": "refused", "reason": out["reason"], "summary": out["reason"], "refusalReason": "agent"}


def answer(req, principal, writer, dataset, text, history, conversation=None):
    """The reply to one question (and the earlier turns the browser sent), for the signed-in account. With a
    conversation id whose paused run this account stored, the run continues from the table and the browser's turns
    are not used (plan A6); the reply names the conversation id to send with the next turn."""
    from .. import answer_path
    from ..ask_actions import _Refusal
    from ..workspace_server import entity_keys_of
    from . import descriptors, loop, runs
    from .tools import Session
    server = req.server
    db = server.review_store
    stored = runs.take(db, conversation, principal["id"], dataset) if conversation and db is not None else None
    if stored is not None:
        history = stored["turns"]
    ask_trace.mark("understand")
    workspace = next((w for w in req.workspace_payload(principal, include_corrections=False)["datasets"] if w["id"] == dataset), None)
    if workspace is None:
        raise _Refusal(403, "Dataset access withheld for this account")
    catalog = answer_path.published_catalog(getattr(server, "releases", None), workspace["id"],
                                            lambda source: chunk_visible(workspace, principal, source))
    ontology = None
    if all(os.environ.get(k, "").strip() not in ("", "0") for k in ("V2_ONTOLOGY", "V2_ASK_ONTOLOGY")):   # the ontology released with that catalog (S5-7); Ask has its own switch (28 Nov 2026)
        ontology = ontology_of(getattr(server, "releases", None), dataset, ((catalog or {}).get("release") or {}).get("version"))
    found = None
    if descriptors.enabled() and server.chunk_index is not None:      # V2.5 concept search for find_concepts
        whole = server.workspaces[dataset]
        catalog = answer_path.published_catalog(getattr(server, "releases", None), dataset, lambda source: True) or {}
        found = descriptors.load(server.chunk_index.root.parent / "descriptor-index" / dataset, whole,
                                 catalog.get("concepts") or [], entity_keys_of(server, whole),
                                 space=server.chunk_index.space, live=server.chunk_embedder, revision=catalog.get("release"))
    s = Session(text, workspace, principal, database=server.review_store, chunks=server.chunk_index,
                links=(lambda: req.visible_links(workspace, principal)) if server.evidence_links is not None else None,
                entity_keys=entity_keys_of(server, workspace), embedder=server.chunk_embedder, history=history,
                catalog=catalog, descriptors=found, ontology=ontology, foundation=foundation_of(dataset, ontology),
                masked=req.masked)
    out = loop.run(s, text, history, resume=stored)
    conversation = conversation or uuid.uuid4().hex
    paused = out.pop("paused", None)
    if paused is not None and db is not None:
        runs.save(db, conversation, principal["id"], dataset, paused)
    _ended(out)
    for c in out.get("choices") or ():     # a choice whose value is a definition id names that definition
        d = s.ctx.by_short.get(c.get("value") or "")
        c.setdefault("definition", d["id"] if d else None)
    reply = {**_reply(out, text, dataset, s.considered), "conversation": conversation, "agent": {"model": loop.model_name(), "usage": out["usage"],
                                                      "understood": getattr(s, "understood", None), "steps": s.trace,
                                                      "checks": s.checks, "rejected": s.rejected,
                                                      **({"refusal": out.get("code")} if out["kind"] == "refuse" else {}),
                                                      **({"ontology": {"release": ontology.get("release"),
                                                                       "sha256": ontology.get("sha256")}} if ontology else {})}}
    held = server.answer_details.register(reply, dataset, principal)
    for fact in held.get("facts") or []:
        if fact.get("detail"):
            writer.remember_question(fact["detail"]["id"], text)
    return mask_extracted(held)
