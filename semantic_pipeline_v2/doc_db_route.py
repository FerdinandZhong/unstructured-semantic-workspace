"""The summary route of Ask (V2_DOC_DB_SUMMARY, plan 2026-12-09 part B, task B3): gate, plan, document facts, queries, comparison,
summary, and the reply in today's answer shape. Called by `ask_actions._engines` before the single-plan path. It returns the reply,
or None when it declines (gate, plan kind other, an invalid plan, no rows, an error, time): then today's path runs with the time left.
The route has ROUTE_SECONDS; at most two model calls (the plan's one repair included in the plan call's allowance)."""
import inspect
import logging
import re

from . import ask_router, ask_trace, doc_db_summary as ds, stated_terms as st, ui_lang
from .answer_path import MAX_GROUP_ROWS, SOURCE_WITHHELD, _DATA_KINDS, _split_name
from .chunk_index import visible as chunk_visible
from .extracted_fields import mask_extracted
from .metric_sql import SourceWithheld, _check_sources, _list_metric_defs

log = logging.getLogger(__name__)
ROUTE_SECONDS = 60
MAX_COVERAGE_DOCUMENTS = 200
TEXT_LIMIT = 400                   # characters of a passage shown as a citation
PASSAGE_LIMIT = 600                # characters of a passage the summary reads
WITHHELD = "The source that answers this question is withheld for this account."
SOURCE_COVERS = {"en": "This summary covers only the documents this account may read.",
                 "zh-CN": "本汇总仅涵盖此账户有权阅读的文件。 (covers only the documents this account may read)",
                 "zh-TW": "本彙整僅涵蓋此帳戶有權閱讀的文件。 (covers only the documents this account may read)"}
NO_SUMMARY = {"en": "No summary was written.", "zh-CN": "未生成摘要（No summary was written）。", "zh-TW": "未產生摘要（No summary was written）。"}


class _Decline(Exception):
    """The route does not answer; today's path runs."""


class _Late(TimeoutError):
    """The route's seconds are used up. Not a ValueError or RuntimeError, so the query loop never reads it as a bad row."""


class _Withheld(Exception):
    """A query read a data source withheld for this account."""


class _Counted:
    """The chat with the route's clock, the trace's model call count and the seconds left as the call's timeout (at least 5), when the
    client takes one (`MistralChat`, `CachedChat`)."""

    def __init__(self, chat, late, left):
        self.chat, self.late, self.left = chat, late, left
        self.timed = "timeout" in inspect.signature(chat.complete).parameters

    def complete(self, system, user):
        self.late()
        ask_trace.count("modelCalls")
        return self.chat.complete(system, user, **({"timeout": max(5, self.left())} if self.timed else {}))


def _timed(runner, late):
    """The runner of `evaluate` with the clock checked before each query (a query already running is not cut: ponytail, one
    guarded query is milliseconds on the demo); a withheld source ends the route."""
    def run(*args, **kwargs):
        late()
        try:
            return runner(*args, **kwargs)
        except SourceWithheld:
            raise _Withheld from None
    for name in ("needs_period", "exists"):
        if hasattr(runner, name):
            setattr(run, name, getattr(runner, name))
    return run


def _refusal(question, dataset, reason, why):
    return {"status": "refused", "reason": reason, "question": question, "dataset": dataset, "definitions": [], "facts": [],
            "citations": [], "conclusion": None, "summary": reason, "entities": [], "notes": [], "refusalReason": why}


def _entity(ek, keys, workspace):
    """The keys with the record's name; a name is never read from a table a withheld data source holds."""
    out = []
    for key in keys:
        try:
            _check_sources(workspace, {ds._split_key(key)[0].lower()})
            found = ek.row(*ds._split_key(key))
        except (ValueError, KeyError, AttributeError):       # SourceWithheld is a ValueError: no name
            found = None
        name = (found or {}).get("Name")
        out.append(f"{key} ({name})" if name else key)
    return ", ".join(out)


def _labels(defs, plan):
    """{definition: [label and synonyms]} of the asked definitions, for the coverage check."""
    out = {}
    for d in defs:
        if d.get("kind") != "field":
            continue
        table, column = d["source_id"].split("/")[-2:]
        meta = (d.get("source_metadata") or {}).get("ai_context") or {}
        out[f"{table}.{column}"] = [x for x in (d.get("label"), " ".join(_split_name(column)), *(meta.get("synonyms") or [])) if x]
    return {k: v for k, v in out.items() if k in {ds._norm_def(i) for i in plan["document_definitions"]}}


def _cut(text, n):
    return text if len(text) <= n else text[:n]


def route(req, principal, writer, dataset, body, question, clock):
    """(reply, calls): the reply of the summary route, or None when it declines (today's path runs on a clean trace), and the
    model calls the route made."""
    if not (ask_router.one() or ds.gate(question) or ds.gate(body.get("text") or "")):      # under the router, it decided
        return None, 0
    server = req.server
    chat = getattr(server.interpreter, "chat", None)
    if chat is None or server.review_store is None or server.evidence_links is None or server.workspaces.get(dataset) is None:
        return None, 0
    ask_trace.add_step("summary", "Write the summary")
    deadline = clock() + ROUTE_SECONDS

    def late():
        if clock() > deadline:
            raise _Late

    try:
        reply = _run(req, principal, dataset, question, server.workspaces[dataset], _Counted(chat, late, lambda: deadline - clock()), late)
    except Exception as error:      # noqa: BLE001 - any failure of the route leaves today's path the question
        calls = ask_trace.total("modelCalls")
        if not isinstance(error, (_Decline, _Late)):
            log.exception("the summary route failed")
        ask_trace.again(summaryRoute={"declined": str(error) if isinstance(error, _Decline) else "time" if isinstance(error, _Late)
                                      else type(error).__name__, "modelCalls": calls})
        ask_trace.drop_step("summary")
        return None, calls
    held = server.answer_details.register(reply, dataset, principal)
    for fact in held.get("facts") or []:
        if fact.get("detail"):
            writer.remember_question(fact["detail"]["id"], question)
    held["agent"] = {"usage": {"first": "doc_db_summary", "modelCalls": ask_trace.total("modelCalls")}}
    return mask_extracted(held), 0


STOP = {"the", "and", "of", "for", "to", "a", "an"}


def _pick(items, text, title):
    """The items whose title the plan's `documents` text names: the title itself, else every title that the text contains or whose
    folded words include every word of 3 or more characters of the text (a Latin word as a whole word; stop words are not compared).
    Nothing matches: nothing (no shared-word or all-items fallback). No text: all items."""
    text = " ".join(str(text or "").casefold().split())
    if not text:
        return items
    folded = [(i, " ".join(title(i).casefold().split())) for i in items]
    exact = [i for i, t in folded if t == text]
    if exact:
        return exact
    words = [w for w in text.split() if len(w) >= 3 and w not in STOP]
    holds = lambda w, t: bool(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", t)) if w.isascii() else w in t      # noqa: E731
    return [i for i, t in folded if t and (t in text or (words and all(holds(w, t) for w in words)))]


def _run(req, principal, dataset, question, raw, chat, late):
    from .workspace_server import entity_keys_of
    server, lang = req.server, ui_lang.current()
    ask_trace.mark("understand")
    workspace = next((w for w in req.workspace_payload(principal, include_corrections=False)["datasets"] if w["id"] == dataset), None)
    if workspace is None:
        raise _Decline("no workspace")
    visible = lambda s: chunk_visible(workspace, principal, s)      # noqa: E731
    sources = {s["id"]: s for s in raw["sources"] if visible(s["id"])}
    links = [k for k in req.visible_links(workspace, principal) if k["source_id"] in sources]
    terms = st.terms_for(server.review_store, dataset, visible, sources=set(sources))
    offer = ds.build_offer(links, terms)
    if not offer:       # nothing readable states a definition: today's path applies its own source-withheld rule
        raise _Decline("no definition is stated by a readable document")
    defs = _list_metric_defs(server.review_store, dataset)
    plan = ds.plan(chat, question, offer, ds.measure_list(defs, {o["id"] for o in offer}),
                   routed=ask_router.one())
    if plan == ds.FALLBACK:
        raise _Decline("the question is no summary, or the plan was invalid twice")
    late()
    ask_trace.note(plan={"definitions": plan["document_definitions"], "period": plan.get("period"), "documents": plan.get("documents")})

    ask_trace.mark("read")
    rows, dropped = ds.document_facts(links, terms, plan)
    if not rows:
        raise _Decline("no document fact")
    titles = {i: s.get("title") or i for i, s in sources.items()}
    rows = _pick(rows, plan.get("documents"), lambda r: " ".join(titles.get(c["source_id"], "") for c in r["citations"])) \
        if plan.get("documents") else rows       # M2: a narrowed question keeps the rows of the documents it names
    if not rows:
        raise _Decline("no document the plan names holds a fact")
    by_link, by_term = {k["link_id"]: k for k in links}, {t["term_id"]: t for t in terms}
    ask_trace.note(rows=[{"id": f"R{n}", "links": [c["id"] for c in r["citations"] if c["kind"] == "link"],
                          "terms": [c["id"] for c in r["citations"] if c["kind"] == "term"], "status": r["status"]}
                         for n, r in enumerate(rows, 1)], droppedEarlier=dropped)
    late()

    ek = entity_keys_of(server, workspace)
    chunks = {}

    def passages_of(source):
        if source not in chunks:
            chunks[source] = {c["chunk_id"]: c["text"] for c in server.chunk_index.read(dataset, source)} if server.chunk_index is not None else {}
        return chunks[source]
    for source in {c["source_id"] for r in rows for c in r["citations"]}:
        passages_of(source)
    flat = {cid: text for per in chunks.values() for cid, text in per.items()}
    ask_trace.mark("query")
    try:
        ev = ds.evaluate(rows, plan, _timed(ds.sql_runner(workspace, server.review_store, ek), late),
                         passages=flat.get if server.chunk_index is not None else None, entity_keys=ek)
    except _Withheld:       # nothing of the withheld source reaches the reply or the trace: today's refusal
        return _refusal(question, dataset, WITHHELD, SOURCE_WITHHELD)
    if ev["clarification"]:
        return _clarify(question, dataset, ev["clarification"], rows, titles)
    ask_trace.note(rows=[{"id": f"R{n}", "sql": r["detail"].get("sql", []), "result": r["result"]} for n, r in enumerate(ev["rows"], 1)])

    ask_trace.mark("decide")
    shown, more = ev["rows"][:MAX_GROUP_ROWS], max(0, len(ev["rows"]) - MAX_GROUP_ROWS)
    cites, facts, table = [], [], []
    for n, r in enumerate(shown, 1):
        mine = []
        for c in r["citations"]:
            source = by_link.get(c["id"]) if c["kind"] == "link" else by_term.get(c["id"])
            text = ds._passage(source) if c["kind"] == "link" and source else ""
            text = flat.get(c["chunk_id"]) or text
            at = next((i for i, x in enumerate(cites) if (x["source"], x["chunkId"]) == (c["source_id"], c["chunk_id"])), None)
            if at is None:
                at = len(cites)
                cites.append({"source": c["source_id"], "title": titles.get(c["source_id"]), "path": None, "chunkId": c["chunk_id"],
                              "span": _cut(text, TEXT_LIMIT), "role": "stated"})
            mine.append(at)
        mine = list(dict.fromkeys(mine))
        sql = [s for s in r["detail"].get("sql", []) if s]
        parts = r["detail"].get("parts")
        for s, label, value in zip(sql, ("numerator", "denominator") if parts else (None,), list(parts.values()) if parts else [r["recorded"]]):
            facts.append({"definition": r["definition"], "definitionId": r["definition"], "label": f"R{n} " + (label or "recorded"),
                          "value": value, "sql": s, "kind": "metric", "filters": {}, "batchHash": "", "modelRevision": "", "row": f"R{n}"})
        table.append({
            "id": f"R{n}", "document": ", ".join(dict.fromkeys(cites[i]["title"] or "" for i in mine)), "clause": cites[mine[0]]["span"] if mine else "",
            "entity": _entity(ek, r["entity_keys"], workspace), "period": ds._period_text(r["queried_period"] or r["period"]), "definition": r["definition"],
            "stated": r["stated"], "unit": r["unit"], "bound": r["bound"], "recorded": r["recorded"], "test": r["test"], "result": r["result"],
            "gap": r["gap"], "gapUnit": r["gap_unit"], "gapDirection": r["gap_direction"], "status": r["status"], "scope": r.get("scope", "stated"),
            "reason": r["reason"], "note": r["note"], "assumption": r["assumption"], "amendedFrom": r["amended_from"],
            "reviewed": bool(r["reviewed"]), "reviewLabel": "reviewed" if r["reviewed"] else "not reviewed", "citations": mine,
            "detail": {"links": [c["id"] for c in r["citations"] if c["kind"] == "link"],
                       "terms": [c["id"] for c in r["citations"] if c["kind"] == "term"], "sql": sql}})
    wanted = _pick([i for i, s in sources.items() if s.get("kind") not in _DATA_KINDS], plan.get("documents"), titles.get)[:MAX_COVERAGE_DOCUMENTS]
    readable, complete = [], True
    try:
        for i in wanted:
            late()
            readable.append({"source_id": i, "title": titles[i], "passages": list(passages_of(i).values())})
    except _Late:       # a document read the clock cut: the check covers the documents read so far, and says so
        complete = False
    covered = ds.coverage(plan, ev["rows"], readable, _labels(defs, plan))
    code = ds.conclusion(ev["rows"], lang)

    ask_trace.mark("summary")
    cited = [{"id": f"P{n}", "source": titles.get(c["source"]), "text": _cut(flat.get(c["chunkId"]) or c["span"], PASSAGE_LIMIT)} for n, c in enumerate(cites, 1)]
    try:
        late()
        summary = ds.summarize(chat, question, table, cited, lang)
    except _Late:
        summary = {"available": False, "sentences": [], "dropped": 0, "reason": "The route's time was used up, so no summary was written."}
    ask_trace.note(sentences=len(summary["sentences"]), dropped=summary["dropped"], available=summary["available"])
    summary_text = " ".join(s["text"] for s in summary["sentences"]) if summary["available"] else f"{code} {NO_SUMMARY.get(lang, NO_SUMMARY['en'])}"
    hidden = any(not visible(s["id"]) for s in raw["sources"])
    assumed = list(dict.fromkeys(a for r in ev["rows"] for a in (r["assumption"],) if a))
    notes = ([SOURCE_COVERS.get(lang, SOURCE_COVERS["en"])] if hidden else []) + ([f"{more} more rows are not shown."] if more else [])
    return {"status": "answered", "reason": None, "question": question, "dataset": dataset,
            "definitions": [ds._norm_def(d) for d in plan["document_definitions"]], "facts": facts, "citations": cites,
            "conclusion": code, "summary": summary_text, "entities": [], "notes": notes, "checked": True,
            **({"assumed": assumed} if assumed else {}),
            "docSummary": {"rows": table, "shown": len(table), "more": more, "total": len(ev["rows"]), "conclusion": code, "summary": summary,
                           "coverage": covered, "coverageComplete": complete, "unstated": ev["unstated"], "assumptions": assumed, "droppedEarlier": dropped}}


def _clarify(question, dataset, reason, rows, titles):
    """The over-the-limit clarification in today's shape, with the documents (their titles, never their ids) as choices."""
    for source, title in titles.items():
        reason = reason.replace(source, title)
    docs = list(dict.fromkeys(titles.get(c["source_id"]) or c["source_id"] for r in rows for c in r["citations"]))[:6]
    return {"status": "clarify", "reason": reason, "summary": reason, "question": question, "dataset": dataset, "definitions": [],
            "facts": [], "citations": [], "conclusion": None, "entities": [], "notes": [],
            "hints": [{"label": d, "text": f"{question} Only the document {d}."} for d in docs], "hintKind": "choice"}
