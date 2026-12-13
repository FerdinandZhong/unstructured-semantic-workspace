"""The six read-only tools of the Ask loop, as thin wrappers over the answer path (docs/plans/2026-11-26-v2-ask-agent-loop.md
section 4). Plain Python: no model and no agent framework here. One `Session` per question holds the account's view,
the ids each tool handed out (F facts, K comparisons, P passages) and the trace of every call.

Guards in code: withheld sources are never searched or read; a plan names only definitions that exist and passes
`validate_plan`; a filter value or a period must come from the person's words, from `values_of`, or from a passage that
was read; a measure that needs a business date the person did not state returns the latest date to offer, never a value.
Every call goes through `Session.call`: a repeated call (same tool, same normalised arguments) is answered from a cache
with a note, and an unexpected failure becomes a tool error the model reads, recorded in the trace.
"""
import json
import os
import re
import threading

from .. import answer_path as ap
from .. import ask_trace
from .. import concept_search as cs
from ..chunk_index import visible as chunk_visible
from ..evidence_links import _CHANGE
from .. import ontology_paths as op
from .. import xfa
from ..metric_sql import (ClarificationNeeded, MetricQueryError, SourceWithheld, _batch_and_revision, _check_sources,
                          _latest_batch_hash, _model_columns, _run_rows, record_sql, snapshot_field)
from ..periods import parse_periods
from multimedia_rag.fields import mask_text

MAX_CONCEPTS = 12
MAX_VALUES = 40
MAX_PASSAGES = 8
PASSAGE_CHARS = 4000
INSIDE_DOCS, INSIDE_PASSAGES = 2, 3     # documents that state the record the question names, searched inside (stage 5)
_CJK = re.compile(r"[一-鿿]+")
_QUERY_SYNTAX = re.compile(r"[^\w\s-]")      # quotes, brackets, colons: query syntax of the text index, never meaning
REPEATED = ("already returned: this call repeats an earlier one, whose result is below. Do not repeat it: use the "
            "result, call another tool, or return Answer, Clarify or Refuse.")
# stop rules (stage 3): an exploration call after a fact that covers every condition, a search tool past its cap, and any
# call past the question's budget is answered with what to do instead, never run
EXPLORE = ("find_concepts", "values_of", "search_passages", "query", "lookup", "list_choices", "compare_stated_to_record")
CAPS = "find_concepts=5,search_passages=5,values_of=6"
ANSWER_NOW = ("Every condition of the question is covered by {fid}. Return Answer from the facts and passages you have "
              "(value_from {fid}), or Clarify when the measure needs a choice the user did not make. No more searching.")
CAPPED = ("The limit of {cap} {tool} calls for this question is reached. Use what the tools returned: return Answer, "
          "Clarify or Refuse.")
RECORD_UNREADABLE = "The record could not be read for this comparison."
STEPS = "The limit of {n} steps for this question is reached. Return Answer, Clarify or Refuse now."
# the progress panel's stage of each tool (plan 2026-11-28-v2-ask-progress-steps)
STAGE = {"find_concepts": "plan", "values_of": "plan", "query": "query", "lookup": "query", "compare": "query",
         "search_passages": "read", "read_passage": "read", "read_form": "read",
         "compare_stated_to_record": "query", "list_choices": "plan", "lookup_entity": "plan"}
SPENT = "The tool budget for this question is spent. Return Answer, Clarify or Refuse now."
# stage 5: calls in a row that bring no new candidate (no new concept, value, passage, fact or comparison) end the search
STALLED = ("{n} calls in a row found nothing new. Stop searching: return Answer from what the tools returned, or Refuse "
           "and name what is missing.")
NOT_HELD = ("No field, metric, value or definition of the semantic layer holds the word(s) {words}: the data holds no such "
            "field. Do not search the data for it again. If the question needs a recorded value for it, return Refuse or "
            "an answer that says the data does not hold it. A document may still state it: search_passages.")
# a line of one document that changes another says so beside the other's reference (English and Chinese contract words)
_AMENDS = re.compile(r"(?i)\b(?:amend\w*|addend\w*|supersed\w*|replac(?:es|ed|ing)\b|chang(?:es|ed)\s+from|"
                     r"original\s+(?:contract|agreement|order|schedule|document))|补充协议|原合同|变更|修改|修订|取代|替代")
AMENDED = ("{originals} {verb} amended by {amenders}. Read both (search_passages with document=<source id>). An answer about a "
           "value of the original gives the original and the amended value, each cited.")
WITHHELD = ("A source withheld for this account matches these words better than any readable passage. It cannot be read "
            "or named. Do not search for it again: answer only from readable passages that state the answer, else return "
            "Refuse saying the source that answers is withheld for this account.")


MAX_FORM_FIELDS, MAX_FORMS = 80, 20
# an XFA field line, `xfa:data/...` (the old text block) or `xfa: data/...` (today's cut): path, then the value's opening quote
_XFA_LINE = re.compile(r'^xfa:\s*data/(.+?)\s=\s"(.*)$')
_FORM_OVERLAP = 500         # the largest chunk overlap the chunker accepts (ChunkConfig.overlap, le=500)


def _closes(value):
    """A stored value is closed by a final quote that no backslash escapes."""
    return value.endswith('"') and (len(value) - 1 - len(value[:-1].rstrip("\\"))) % 2 == 0


def _join_cut(head, tail):
    """A value cut across chunks: no space is added (the cut may fall inside a word or an escape) and the text the splitter
    repeated at the cut is removed. ponytail: the longest suffix/prefix match of 3 or more characters, so a real repeat of
    2 characters at the cut would be dropped too; the splitter's own overlap is the case this serves."""
    for n in range(min(len(head), len(tail), _FORM_OVERLAP), 2, -1):
        if head.endswith(tail[:n]):
            return head + tail[n:]
    return head + tail
_FORM_KEY = re.compile(r"(?:Name|Id|ID|Number|RefNum|Date|Type|Amount)$")     # labels read first when a form is cut
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _words(name):
    """`LegalName` -> "Legal name"; an all-capital word ("RI") stays as written."""
    ws = _CAMEL.sub(" ", name).split()
    return " ".join(w if w.isupper() and len(w) > 1 else (w.capitalize() if i == 0 else w.lower()) for i, w in enumerate(ws))


def _form_field(path):
    """(root, group, label, key, depth) of an XFA path `STR[1]/EntityProfile[1]/Entity[2]/LegalName[1]`: a group shows its
    index only above 1 (a repeated group keeps its number); `key` is the raw last name, `depth` the number of groups above it."""
    segs = [re.fullmatch(r"(.*?)(?:\[(\d+)\])?", s) for s in path.strip().removeprefix("data/").split("/")]
    names = [(m[1], int(m[2] or 1)) for m in segs]
    group = " › ".join(_words(n) + (f" {i}" if i > 1 else "") for n, i in names[1:-1])
    return names[0][0], group, _words(names[-1][0]), names[-1][0], len(names) - 2


def _flat(text):
    return " ".join(str(text).split()).casefold().replace(",", "")


def _stems(text):
    return {ap._stem(w) for w in ap._qwords(str(text)) if w not in ap._STOP}


def _same(value):
    """An argument as a repeat is recognised: words as a set of stems (order, case and stop words aside)."""
    if isinstance(value, str):
        return " ".join(sorted(_stems(value) | set(_CJK.findall(value)))) or _flat(value)
    if isinstance(value, dict):
        return {k: _same(v) for k, v in sorted(value.items()) if v not in (None, [], "")}
    if isinstance(value, list):
        return [_same(v) for v in value]
    return value


def _whole(value):
    """Tool arguments with every whole-number float written as its integer (4004.0 -> 4004), in dicts and lists: the
    model's JSON number is the value the person typed. A fraction (4004.5), a bool and a text ("4004.0") stay (A11)."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _whole(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_whole(v) for v in value]
    return value


REFUSED_REPEATS = 3     # the same call refused this many times before it ran is not run again (A11): REFUSED_AGAIN
REFUSED_AGAIN = ("This same call was refused {n} times before it ran. Change its arguments, use another tool, or return "
                 "Answer, Clarify or Refuse.")


def _caps():
    """Calls per question of each search tool: V2_ASK_AGENT_CAPS, "tool=n,tool=n"."""
    out = {"read_form": 3}          # no tool of that name exists unless V2_ASK_READ_FORM is on
    for part in (os.environ.get("V2_ASK_AGENT_CAPS") or CAPS).split(","):
        name, _, n = part.partition("=")
        if name.strip() and n.strip().isdigit():
            out[name.strip()] = int(n)
    return out


def _stall():
    """Calls in a row with no new candidate after which the search tools stop (V2_ASK_AGENT_STALL)."""
    return int(os.environ.get("V2_ASK_AGENT_STALL", "4"))


def _candidates(tool, out):
    """What a result offers that the run can use: concept and definition ids, values, passages, facts, comparisons."""
    if "error" in out:
        return set()
    found = {(tool, c["id"]) for c in out.get("concepts") or ()} | {(tool, str(v)) for v in out.get("values") or ()}
    found |= {("passage", p["id"]) for p in out.get("passages") or ()}
    found |= {("lookup", f"{x['entity']}.{p}") for x in out.get("lookups") or () for p in x.get("paths") or ()}
    found |= {("fact", f["id"]) for f in out.get("facts") or ()} | ({("fact", out["id"])} if out.get("id") else set())
    found |= {("fact", out["comparison"]["id"])} if out.get("comparison") else set()
    found |= {("choice", str(c.get("value"))) for c in out.get("choices") or ()}      # list_choices (V2_ASK_LOOP)
    found |= {("fact", c["id"]) for c in out.get("comparisons") or () if c.get("id")} | (
        {("lookup", f"{out['entity']}.{p}") for p in out.get("paths") or ()} if out.get("entity") else set())
    if out.get("needs"):    # a measure that needs a date: the date to offer is what it brings
        found.add(("needs", str(out.get("latest"))))
    return found


def _within(v, text):
    """True when the flat value `v` stands in the flat text as a whole word (a Chinese value: as a substring)."""
    bound = rf"(?<![0-9a-z]){re.escape(v)}(?![0-9a-z])" if v.isascii() else re.escape(v)
    return re.search(bound, text) is not None


def _refs(ctx, text):
    """Identifiers a text states that no table holds (a document, report or contract reference)."""
    return {t.rstrip("./") for t in ap._id_tokens(ctx, text)}


def _names(ref, line):
    """True when the line states the reference, compared without case or punctuation (the old path's `_states`)."""
    core = re.sub(r"[\W_]", "", ref)
    return bool(core) and re.search(r"(?<![A-Za-z0-9])" + r"[\W_]*".join(map(re.escape, core)) + r"(?![A-Za-z0-9])",
                                    line, re.I) is not None


_PAGE = re.compile(r"\bpage\s*\d+(?:\s*(?:of|/)\s*\d+)?|第\s*\d+\s*页|共\s*\d+\s*页")
_PAGE_LINE = re.compile(r"-\s*\d+\s*-|\d+\s*/\s*\d+")      # a line that is only a page number: "- 3 -", "3/7"


def _line(text):
    """A line as repeats are counted: whitespace collapsed, case folded, and page numbers folded ("Page 2 of 6",
    "第2页 共6页", a line "- 2 -" or "2/6"). Every other digit stays, so lines that differ in an amount, a date or an
    order line number are different lines."""
    t = _PAGE.sub(lambda m: re.sub(r"\d+", "#", m[0]), " ".join(str(text).split()).casefold())
    return "#" if _PAGE_LINE.fullmatch(t) else t


WITHHELD_DATA = "The data needed for this is withheld for this account."
SHARED_NAME = "This name belongs to more than one record. The user is asked which one they mean; the run ends here."


class Clarified(Exception):
    """Raised by the loop's query tool after `Session.clarified` is set: the run ends with that clarification (N1 S3)."""
# the lookup tool (V2_ASK_ONTOLOGY): what the model is told. Fixed sentences only, each with a Chinese entry in
# docs/design/v2-workspace/i18n/zh-CN.server.js; a refusal of `ontology_paths` is told by its code, its full reason (which
# names tables) goes to the trace only, and only for an account with nothing withheld.
LOOKUP_REFUSED = {
    "no_table": "This kind of record is not kept in a table, so lookup cannot read it. Search the documents instead.",
    "not_relationship": "This attribute is not part of the ontology of this kind of record.",
    "computed": "This attribute is computed in the model mapping, so lookup cannot read it. Use query instead.",
    "other_table": "This attribute is kept with another kind of record that no link of the ontology reaches. Use query instead.",
    "not_column": "This attribute is derived in the semantic model, so lookup cannot read it. Use query instead.",
    "not_many_to_one": "The ontology does not state this link as many-to-one, so lookup cannot follow it.",
    "target_no_table": "The record this link points to is not kept in a table, so lookup cannot follow it.",
    "cycle": "This path returns to a kind of record already on it, so lookup does not follow it.",
    "no_join": "The semantic model declares no join for this link, so lookup cannot follow it.",
    "depth": "This path follows more than two links, so lookup does not follow it. Look up the linked record itself."}
LOOKUP_ENTITY = "{entity} is not a kind of record lookup can read. Use an entity that find_concepts listed under lookups."
LOOKUP_PATH = "{path} is not a lookup path of {entity}. Use a path that find_concepts listed under lookups."
LOOKUP_KEY = "Give one key value for each part of the identity of {entity}: {parts}."
LOOKUP_NO_PATH = "Name at least one attribute path to look up."
LOOKUP_NOT_STATED = ("The key value {value} was not stated by the user, returned by a tool or read in a passage. Ask the "
                     "user for the record they mean.")
LOOKUP_DATE = "The date {value} was not stated by the user as one day. Ask the user for the business date."
LOOKUP_ROUTE = "These attributes reach one kind of record through different links. Look them up in separate calls."
LOOKUP_FAILED = "The data could not be queried with this lookup."
LOOKUP_NONE = ap.NONE_KEY
LOOKUP_NONE_LATEST = ap.NONE_LATEST
LOOKUP_NONE_ON = "The data holds no record of {entity} with this key on {day}."
LOOKUP_NOT_ONE = ("The key does not identify one record: the data holds more than one row for it. Ask the user which "
                  "record they mean.")
_MIDNIGHT_TEXT = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?$")


def _failed(e):
    """The tool error of a plan that failed validation or SQL (the order of the checks is the query tool's)."""
    if isinstance(e, ap.PlanError):
        return str(e)
    if isinstance(e, SourceWithheld):
        return WITHHELD_DATA
    if isinstance(e, ClarificationNeeded):
        return f"{e} Fix the plan, or ask the user."
    if isinstance(e, MetricQueryError):
        return "The data could not be queried with this plan."
    return str(e)


_CJK_OR_WIDE = r"[\u3000-\u9fff\uff00-\uffef]"
_BOUNDARY = re.compile(rf"(?<={_CJK_OR_WIDE})\s+(?=\d)|(?<=\d)\s+(?={_CJK_OR_WIDE})")


def _span(value, text):
    """The span of `text` that writes `value`, as `text` writes it, or None: case aside, any run of spaces matches any
    run, and spaces between a CJK character and a digit are optional on both sides."""
    v, t = _BOUNDARY.sub("", ap._norm(str(value)).strip()), ap._norm(str(text))
    if not v:
        return None
    parts = []
    for i, ch in enumerate(v):
        if ch.isspace():
            if parts and parts[-1] != r"\s+":
                parts.append(r"\s+")
            continue
        prev = v[i - 1] if i else ""
        if prev and not prev.isspace() and ((re.match(_CJK_OR_WIDE, prev) and ch.isdigit()) or (prev.isdigit() and re.match(_CJK_OR_WIDE, ch))):
            parts.append(r"\s*")
        parts.append(re.escape(ch))
    m = re.search("".join(parts), t, re.I)
    return t[m.start():m.end()] if m else None


def _split(name):
    """An id or a camel-case name as words: "field/Customers/CustomerSegment" -> "field Customers Customer Segment"."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"[_/.:-]", " ", str(name)))


class _Withheld(Exception):
    """A query reached a withheld source: its message names tables and the workbook, so it is dropped."""


class _Quiet:
    """The runner of `evaluate` that turns the compiler's SourceWithheld into _Withheld (like `doc_db_route._timed`)."""

    def __init__(self, runner):
        self.runner = runner
        for name in ("needs_period", "exists"):
            if hasattr(runner, name):
                setattr(self, name, self._guarded(getattr(runner, name)))

    @staticmethod
    def _guarded(call):
        """The call with a withheld source ended (_Withheld) and any other compiler or database error replaced by a fixed
        text: a compiler message names tables and joins, and `evaluate` would carry it into the reason and the trace."""
        def run(*args, **kwargs):
            try:
                return call(*args, **kwargs)
            except SourceWithheld:
                raise _Withheld from None
            except (ValueError, RuntimeError, KeyError, TypeError, ArithmeticError, LookupError):
                raise ValueError(RECORD_UNREADABLE) from None
        return run

    def __call__(self, *args, **kwargs):
        return self._guarded(self.runner)(*args, **kwargs)


class Session:
    def __init__(self, question, workspace, principal, *, database=None, chunks=None, links=None, entity_keys=None,
                 embedder=None, catalog=None, history=(), descriptors=None, ontology=None, foundation=None, masked=None):
        self.ctx = ap._Ctx(question, workspace, principal, database, chunks, links, entity_keys, None, embedder, catalog)
        self.ws, self.principal = workspace, principal
        self.heard = [question, *(t.get("text") or "" for t in history)]     # what the person typed, this turn and before
        last = list(history)[-1] if history else {}
        # a clarification the last turn asked, which this turn answers: `answer_path.record_conflict` treats it as settled
        self.ctx.settled = [last["said"]] if last.get("status") == "clarify" and last.get("said") else []
        self.offered = set()          # values values_of returned (exact)
        self.read = []                # texts of passages read
        self.said = []                # the plan step only: the understand step's conditions {text, english} (`translated`)
        self.outputs = []             # every tool result, as JSON: what a choice or a number may be copied from
        self.facts, self.comparisons, self.passages = {}, {}, {}
        self.considered = []          # full ids of the measures of plans that passed validation: a clarification names them
        self.trace = []
        self.checks = []              # the evaluator's verdicts on proposed answers
        self.rejected = []            # why the code checks sent a proposed result back
        self.first = {}               # what the gate looked up: handed to the loop's first message
        self._cache, self._withheld = {}, False
        self._forms = {}              # source id -> its parsed form fields (None: no form), see _parse_form
        self._secret = None           # names the live action log must not echo (see _hidden_names)
        self.scores = {}              # passage id -> score of its best clause, for the last search (the gate reads it)
        self._card = None
        self.understood = None        # the understand step's result: its conditions are what a fact must cover
        self.max_calls = None         # the question's tool budget, set by the loop
        self.spent = 0                # search and query calls that ran (EXPLORE): what the budget counts
        self.max_steps = None         # the question's cap on all steps (V2_ASK_AGENT_MAX_STEPS), set by the loop
        self.steps_run = 0            # steps that ran, whatever the tool
        self.covered_by = None        # id of the first fact whose plan covers every condition
        self._after, self._used = 0, {}
        self.candidates = []          # metric and field items find_concepts returned, in order: a clarification names them
        self._vocabulary, self._amenders = None, None
        self._headers = {}            # source id -> its repeated lines (a page header or footer), see _repeated
        self._registered = {s["id"] for s in workspace["sources"]}     # the sources of this account's view
        self.descriptors = descriptors  # the descriptor table (V2_CONCEPT_SEARCH): find_concepts searches it when given
        self._seen, self._stale = set(), 0   # candidates any call returned; calls in a row that ran and returned none
        self._refused = {}            # call key -> times its checks refused it before it ran (A11: REFUSED_REPEATS)
        self._ran = False             # the current call got past its checks and read data (A10/A11 fix round)
        self.fixed = set()            # filter values code matched to a condition the person stated, this turn or before
        self.ontology = ontology      # the ontology released with the catalog this session reads (V2_ONTOLOGY), or None
        self.foundation = foundation  # the given foundation with released additions (V2_ASK_ONTOLOGY): lookup reads it, or None
        self._paths = {}              # entity type -> ontology_paths.paths
        self.alone = False            # the run has the one loop's checks (V2_ASK_LOOP or a rescue); set by `loop.run` in the main thread
        self.searched = set()         # source ids a search named with `document` (V2_ASK_LOOP's named-document check)
        self._alias = None            # the name the trace shows for the call that runs (`call(_as=)`)
        self.stated_terms = None      # tests: the stored terms compare_stated_to_record reads (None: read the store)
        self.runner = None            # tests: the database runner it uses (None: the guarded compiler, `doc_db_summary.sql_runner`)
        self.clarified = None         # (reason, hints) of a clarification code built (N1 S3): the run ends with it
        self.masked = masked          # the reader's masking of identifiers (`WorkspaceRequest.masked`), or None: none
        self._lock = threading.RLock()  # one tool call at a time: ids and counters are assigned in call order (N1 S4)

    # ------------------------------------------------------------ bookkeeping

    def call(self, tool, _as=None, **args):
        """One tool call of the gate or the loop. Never raises. Calls run one at a time (`_lock`). `_as`: the name the
        trace shows (the one loop's tool names, V2_ASK_LOOP); the tool that runs, its cache and its caps are `tool`'s."""
        with self._lock:
            before, self._alias = self._alias, _as          # a tool that calls tools restores its own name afterwards
            try:
                return self._call(tool, **args)
            finally:
                self._alias = before

    def _call(self, tool, **args):
        args = _whole(args)         # A11: one place for every tool, so 4004.0 is checked and written as 4004
        self._ran = False           # set by a tool at the point it starts reading data (`_running`)
        used = self._used[tool] = self._used.get(tool, 0) + 1
        key = json.dumps([tool, _same(args)], ensure_ascii=False, default=str)
        cap = _caps().get(tool)
        stop = None
        if self.max_steps is not None and self.steps_run >= self.max_steps:
            stop = STEPS.format(n=self.max_steps)
        elif self.max_calls is not None and tool in EXPLORE and self.spent >= self.max_calls:
            stop = SPENT
        elif cap is not None and used > cap:
            stop = CAPPED.format(cap=cap, tool=tool)
        elif self.covered_by and tool in EXPLORE:
            self._after += 1
            if self._after > int(os.environ.get("V2_ASK_AGENT_AFTER_COVERED", "3")):
                stop = ANSWER_NOW.format(fid=self.covered_by)
        if not stop and tool in EXPLORE and self._stale >= _stall():
            stop = STALLED.format(n=self._stale)
        if not stop and self._refused.get(key, 0) >= REFUSED_REPEATS:
            stop = REFUSED_AGAIN.format(n=self._refused[key])
        if stop:
            ask_trace.stopped_call(tool, *self._shown(tool, args))
            return self._log(tool, args, {"error": stop})
        self.steps_run += 1
        act = ask_trace.tool_call(tool, STAGE.get(tool), self.max_steps, *self._shown(tool, args))
        if key in self._cache:
            self._stale += tool in EXPLORE
            self.spent += tool in EXPLORE       # a repeated search still counts: the budget bounds exploration
            return self._left(tool, self._counted(act, tool, self._log(tool, args, {"note": REPEATED, **self._cache[key]})))
        try:
            out = getattr(self, tool)(**args)
        except Exception as e:  # noqa: BLE001 - any failure of a tool is a tool error the model can act on
            self._stale += tool in EXPLORE
            ask_trace.action_done(act)
            return self._log(tool, args, {"error": f"{tool} failed ({type(e).__name__}). Change the call, use another "
                                                   "tool, or return Clarify or Refuse."})
        if "error" not in out:      # an error may pass later (a value looked up since), so it is never cached
            self._cache[key] = out
            self.spent += tool in EXPLORE       # the budget counts searches and queries that ran, never reads or errors
        elif not self._ran:     # A11: refused by its checks before it read anything: no stall count, no reset
            self._refused[key] = self._refused.get(key, 0) + 1
        if tool in EXPLORE and ("error" not in out or self._ran):   # a call that ran and failed counts, as before A11
            new = _candidates(tool, out) - self._seen
            self._seen |= new
            self._stale = 0 if new else self._stale + 1
        return self._left(tool, self._counted(act, tool, out))

    def _hidden_names(self):
        """Lower-case names an account that has withheld sources must not see echoed in the live log: the titles of its
        withheld sources and the labels and ids of the metrics and fields of tables it may not read."""
        if self._secret is None:
            names = {_flat(s.get("title") or "") for s in self.ws["sources"] if s["id"] in self.principal["withheld"]}
            card = ap._card(self.ctx, hidden=True)
            for m in card["metrics"]:
                if not ap._readable(self.ctx, m["table"]):
                    names |= {_flat(m["label"]), _flat(m["id"]), _flat(ap._short(m["id"]).split("/")[-1])}
            for t in card["tables"]:
                if not ap._readable(self.ctx, t["table"]):
                    names |= {_flat(x) for row in t["fields"] for x in (row[1], ap._short(row[0]).split("/")[-1])}
            # ponytail: a one-word Latin name under 8 characters ("amount", "level") is too common to hide; raise or drop the
            # floor when a short secret label matters more than a readable log. A non-Latin name of 2 characters or more is
            # specific enough ("加工合同") and is always hidden.
            self._secret = {n for n in names if " " in n or len(n) >= 8 or (not n.isascii() and len(n) >= 2)}
        return self._secret

    def _shown(self, tool, args):
        """(words, document) the live action log may show for a call: the agent's own words (unless they echo the name of
        something this account may not read), a readable field's own name, and a document title only when this account
        may read that source."""
        try:
            words = None
            if tool in ("find_concepts", "search_passages") and args.get("words"):
                words = args["words"]
                if self.principal["withheld"] and any(n in _flat(words) if not n.isascii() else re.search(rf"(?<!\w){re.escape(n)}(?!\w)", _flat(words))
                           for n in self._hidden_names()):
                    words = None
            elif tool == "lookup":      # the entity type only, when its table is readable; never a key value
                got = self.lookup_paths(args.get("entity"))
                if got and got["table"] and ap._readable(self.ctx, got["table"]):
                    words = args["entity"]
            elif tool == "values_of":
                d = self.ctx.by_short.get(ap._canonical_id(self.ctx, args.get("field")) or "")
                if (d or {}).get("kind") == "field" and ap._readable(self.ctx, d["source_id"].split("/")[-2]):
                    words = ap._short(d["id"]).split("/")[-1]
            source = None
            if tool == "read_passage":
                source = self.passages.get(args.get("passage_id"), (None,))[0]
            elif tool == "search_passages" and args.get("document"):
                name = _flat(args["document"])
                source = next((s["id"] for s in self.ws["sources"] if s["id"] == args["document"] or _flat(s.get("title") or "") == name), None)
            return words, (self._title(source) if source and self.visible(source) else None)
        except Exception:  # noqa: BLE001 - the log is a view; a call is never held up by it
            return None, None

    @staticmethod
    def _counted(action, tool, out):
        """Close `action` with the count the live log shows; returns `out`. Never raises."""
        count = None
        try:
            if "error" not in out:
                if tool in ("find_concepts", "values_of", "search_passages"):
                    count = len(out.get({"find_concepts": "concepts", "values_of": "values", "search_passages": "passages"}[tool]) or ())
                elif tool == "query" and "needs" not in out:
                    count = len(out["facts"]) if "facts" in out else 1 if "value" in out else None
                elif tool == "lookup" and "facts" in out:
                    count = len(out["facts"])
        except Exception:  # noqa: BLE001 - the log is a view
            count = None
        ask_trace.action_done(action, count)
        return out

    def _left(self, tool, out):
        cap = _caps().get(tool)
        if cap is not None:
            out["calls_left"] = max(0, cap - self._used[tool])
        return out

    def _log(self, tool, args, result):
        text = json.dumps(result, ensure_ascii=False, default=str)
        self.outputs.append(text)
        self.trace.append({"tool": self._alias or tool, "args": args, "result": text[:800]})
        return result

    def stated(self, value):
        """True when the value is the person's words, a value values_of returned, or words of a passage read."""
        v = _flat(value)
        if not v:
            return False
        if any(v == _flat(x) for x in self.offered):
            return True
        return any(_within(v, _flat(t)) for t in [*self.heard, *self.read])

    def returned(self, value):
        """True when a fact a tool of this session returned holds exactly this value (a filter value only). Only a
        recorded value of one record counts (a lookup fact, or a field read with aggregate value): never a count, a
        total or a metric, whose number is no id of anything."""
        v = _flat(value)
        return bool(v) and any(v == _flat(f.get("value")) for f in self.facts.values() if f.get("value") is not None and (
            f.get("lookup") or (f.get("kind") == "field" and (f.get("plan") or {}).get("aggregate") == "value")))

    def translated(self, field, value):
        """True when a filter value is the person's own words in another language (plan step only): a listed value of
        that field in this account's card, written in the English the understand step gave a condition the person did not
        write in English. Never a number, a date or a period; never anything when `said` is empty (the loop)."""
        if not self.said or not isinstance(value, str) or not re.search(r"[^\W\d_]", value) or parse_periods(value)[0]:
            return False
        d = self.ctx.by_short.get(ap._canonical_id(self.ctx, field) or "") if isinstance(field, str) else None
        if d is None or d.get("kind") != "field":
            return False
        short, v = ap._short(d["id"]), _flat(value)
        listed = {_flat(x) for t in self.card()["tables"] for row in t["fields"] if row[0] == short and len(row) > 3
                  for x in row[3] or ()}
        return v in listed and any(not c["text"].isascii() and _flat(c["text"]) != _flat(c["english"])
                                   and _within(v, _flat(c["english"])) for c in self.said)

    def named(self, name):
        """Ids of the readable documents a name stands for: by title or file name, or a title the name holds or is held in."""
        n = _flat(name)
        return set(ap._named_documents(self.ctx, name)) | {
            s["id"] for s in self.ws["sources"] if s.get("kind") not in ap._DATA_KINDS and self.visible(s["id"])
            and len(_flat(s.get("title") or "")) >= 4 and (n in _flat(s.get("title")) or _flat(s.get("title")) in n)}

    def visible(self, source_id):
        """Readable: not withheld, and a source registered in this account's view of the workspace (a chunk of the
        passage index whose source is not registered is never searched, read or cited)."""
        return (source_id not in self.principal["withheld"] and source_id in self._registered
                and chunk_visible(self.ws, self.principal, source_id))

    # ------------------------------------------------------------ find_concepts

    def card(self):
        if self._card is None:
            self._card = ap._card(self.ctx)     # a withheld table lists no values (`ap._card`, one rule for both paths)
        return self._card

    def _concept_item(self, c):
        return {"id": c["id"], "kind": "concept", "label": c.get("label"), "synonyms": c.get("synonyms") or [],
                "meaning": ap._first_sentence(c.get("definition") or "", 240),
                "definitions": sorted(ap._short(k["definition_id"]) for k in c.get("links") or ()
                                      if k.get("definition_id") and k.get("status") != "rejected")}

    @staticmethod
    def _metric_item(m):
        return {"id": m["id"], "kind": "metric", "label": m["label"], "meaning": m["definition"], "table": m["table"],
                "dated_by": m["dated_by"], "needs": m["needs"], "can_filter_by": m["can_filter_by"], "unit": m["unit"],
                "synonyms": m["synonyms"]}

    def _field_item(self, t, row):
        ident, label, datatype = row[:3]
        item = {"id": ident, "kind": "field", "label": label, "table": t["table"], "datatype": datatype, "table_about": t["about"]}
        meaning = ap._first_sentence((self.ctx.by_short.get(ident) or {}).get("definition") or "", 160)
        if meaning:     # what the semantic model says the field holds: tells sibling measures apart (before or after tax)
            item["meaning"] = meaning
        if len(row) > 3:
            item["values"] = row[3]
        if len(row) > 4:
            item["value_meanings"] = row[4]
        return item

    def find_concepts(self, words):
        self._ran = True            # a search over the semantic layer: it always runs
        if self.descriptors is not None:
            return self._searched(words)
        asked, cjk = _stems(words), _CJK.findall(str(words))

        def score(names, meaning=""):
            text = " ".join(str(n) for n in names)
            got = 2 * len(asked & (_stems(text) | _stems(text.replace("_", " ").replace("/", " "))))
            got += len(asked & _stems(meaning)) + 2 * sum(1 for c in cjk if c in text)
            return got
        found = []
        for c in (self.ctx.catalog or {}).get("concepts") or ():
            s = score([c.get("label"), *(c.get("synonyms") or [])], c.get("definition") or "")
            if s:
                found.append((s + 1, self._concept_item(c)))
        card = self.card()
        for m in card["metrics"]:
            s = score([m["label"], m["id"], *m["synonyms"]], m["definition"])
            if s:
                found.append((s, self._metric_item(m)))
        for t in card["tables"]:
            for row in t["fields"]:
                s = score([row[1], row[0]], t["about"]) if asked or cjk else 0
                if s:
                    found.append((s, self._field_item(t, row)))
        found.sort(key=lambda x: -x[0])
        return self._found(words, [item for _, item in found[:MAX_CONCEPTS]])

    def _found(self, words, items):
        out = {"concepts": items}
        self.candidates += [i for i in out["concepts"] if i["kind"] in ("metric", "field") and i not in self.candidates]
        missing = self.not_held(words)
        if missing:
            out["not_held"] = {"words": missing, "fact": NOT_HELD.format(words=", ".join(repr(w) for w in missing))}
        if self.ontology:
            found = self._ontology_items(words)
            if found:
                out["ontology"] = found
        if self.foundation is not None:
            found = self._lookup_items(words, items, out.get("ontology") or ())
            if found:
                out["lookups"] = found
        return self._log("find_concepts", {"words": words}, out)

    # ------------------------------------------------------------ lookup (V2_ASK_ONTOLOGY)

    def _model(self):
        return {"datasets": [d.get("source_metadata") or {} for d in self.ctx.defs if d.get("kind") == "dataset"]}

    def lookup_paths(self, entity):
        """ontology_paths.paths of an entity type of the foundation, or None."""
        if self.foundation is None or entity not in self.foundation.entities:
            return None
        if entity not in self._paths:
            self._paths[entity] = op.paths(self.foundation, self.ctx.defs, entity)
        return self._paths[entity]

    def lookup_entity(self, entity):
        """The lookup paths of one entity type for this reader (V2_ASK_LOOP `search_model(entity=)`): the same entities and
        paths `find_concepts` offers (`_lookup_items`), never one of a withheld table or a path that touches one."""
        args = {"entity": entity}
        got = self.lookup_paths(entity)
        if not got or not got["table"] or not ap._readable(self.ctx, got["table"]):
            return self._log("lookup_entity", args, {"error": f"No lookup paths are offered for {entity!r}."})
        paths = [p for p, a in got["attributes"].items() if all(ap._readable(self.ctx, t) for t in self._tables_of(got, a))]
        if not paths:
            return self._log("lookup_entity", args, {"error": f"No lookup paths are offered for {entity!r}."})
        self._ran = True
        return self._log("lookup_entity", args, {"entity": entity, "identify_by": self.foundation.entities[entity]["identify_by"],
                                                 "paths": paths})

    def identity(self, fact):
        """True for a lookup fact that reads the identity of an entity type: the start record's own key, or the key of
        a record a link reaches (`from_vendor.nr`). The attribute's entity type and field come from `ontology_paths`;
        its identity is what the foundation declares (`bound[entity]["identity"]`). A8 refinement."""
        got = self.lookup_paths(fact.get("entity")) if fact.get("lookup") else None
        attr = ((got or {}).get("attributes") or {}).get(fact.get("path"))
        if not attr:
            return False
        ident = (self.foundation.bound.get(attr["entity"]) or {}).get("identity") or ()
        return attr["field"].lower() in {str(f).lower() for f in ident}

    @staticmethod
    def _tables_of(got, attr):
        return {got["table"].lower(), attr["field"].split(".")[0].lower(), *(str(j[1]).lower() for j in attr["joins"])}

    def _lookup_items(self, words, items, onto):
        """The entity types find_concepts offers lookup paths for: those whose table a returned metric or field reads,
        those the ontology part returned, and those whose name or synonyms share a word with the words. Names only;
        an entity type of a withheld table, and a path that touches one, are left out. At most three."""
        asked, cjk = _stems(_split(words)) - ap._GENERIC, _CJK.findall(str(words))
        model, said, score = self._model(), self.foundation.words(), {}
        for i in items:
            e = self.foundation.entity_of_table(i.get("table"), model) if i.get("table") else None
            if e:
                score[e] = score.get(e, 0) + 1
        for x in onto:
            score[x["concept"]] = score.get(x["concept"], 0) + 1
        for e, terms in said.items():
            got = len(asked & _stems(" ".join([_split(e), *terms]))) + sum(1 for c in cjk for t in terms if c in t or t in c)
            if got:
                score[e] = score.get(e, 0) + 2 * got
        out = []
        for e in sorted(score, key=lambda x: -score[x]):
            got = self.lookup_paths(e)
            if not got or not got["table"] or not ap._readable(self.ctx, got["table"]):
                continue
            paths = [p for p, a in got["attributes"].items() if all(ap._readable(self.ctx, t) for t in self._tables_of(got, a))]
            if paths:
                out.append({"entity": e, "identify_by": self.foundation.entities[e]["identify_by"], "paths": paths})
            if len(out) == 3:
                break
        return out

    def _day(self, date):
        """The one day `date` states when the person stated it (as `checked` reads a period), else None."""
        periods, _ = parse_periods(str(date or ""))
        if len(periods) != 1 or periods[0]["from"] != periods[0]["to"]:
            return None
        said = {(p["from"], p["to"]) for t in [*self.heard, *self.read] for p in parse_periods(str(t))[0]}
        return periods[0]["from"] if self.stated(date) or (periods[0]["from"], periods[0]["to"]) in said else None

    def lookup(self, entity, key_values, attributes, date=None):
        """Attributes of one record and of the records it links to, in one guarded statement (`metric_sql.record_sql`)
        along the ontology's paths. The guards of `query`: every key value stated or returned by a fact, the sources of
        every table checked before anything runs, a record kept per business date needs a date the person stated. One
        fact per attribute, shaped like the facts `query` records."""
        args = {"entity": entity, "key_values": key_values, "attributes": attributes, **({"date": date} if date else {})}

        def error(text, detail=None):
            out = self._log("lookup", args, {"error": text})
            if detail and not self.principal["withheld"]:     # the full reason names tables: never for a restricted account
                self.trace[-1]["detail"] = detail
            return out
        got = self.lookup_paths(entity)
        if got is None:
            return error(LOOKUP_ENTITY.format(entity=entity))
        if not got["table"]:
            return error(LOOKUP_REFUSED["no_table"], got["refused"][0]["reason"])
        if not ap._readable(self.ctx, got["table"]):
            return error(WITHHELD_DATA)
        keys = list(key_values) if isinstance(key_values, (list, tuple)) else [key_values]
        if len(keys) != len(got["identity"]):
            return error(LOOKUP_KEY.format(entity=entity, parts=", ".join(self.foundation.entities[entity]["identify_by"])))
        for v in keys:
            if v in (None, "") or not (self.stated(v) or self.returned(v)):
                return error(LOOKUP_NOT_STATED.format(value=repr(v)))
        refused = {r["path"]: r for r in got["refused"]}
        wanted = []
        for p in attributes or ():
            if p in got["attributes"]:
                wanted.append(got["attributes"][p])
            elif any(p == r or p.startswith(r + ".") for r in refused):     # the path or a link on it was refused
                r = refused[next(r for r in refused if p == r or p.startswith(r + "."))]
                return error(LOOKUP_REFUSED[r["code"]], r["reason"])
            else:
                return error(LOOKUP_PATH.format(path=p, entity=entity))
        if not wanted:
            return error(LOOKUP_NO_PATH)
        table, defs, db = got["table"], self.ctx.defs, self.ctx.db
        try:
            _check_sources(self.ws, set().union(*(self._tables_of(got, a) for a in wanted)))
        except SourceWithheld:
            return error(WITHHELD_DATA)
        key = {f.split(".", 1)[1]: str(v) for f, v in zip(got["identity"], keys)}
        columns = _model_columns(defs)
        self._assumed = None
        day = self._snapshot_day(table, key, date)
        if isinstance(day, dict):
            return error(day["error"])
        batch, revision = _batch_and_revision(self.ws)
        if batch:            # the workspace's batch, as `query_field` filters it; a joined table not joined on it too
            if "sourcebatch" in columns.get(table.lower(), set()):
                key["SourceBatch"] = batch
            for a in wanted:
                for _, to, pairs in a["joins"]:
                    if "sourcebatch" in columns.get(str(to).lower(), set()) and not any(
                            str(b).lower() == "sourcebatch" for _, b in pairs):
                        key[f"{to}.SourceBatch"] = batch
        self._ran = True            # the statement is built and run from here
        try:
            compiled = record_sql(self.ctx.dataset, table, key, wanted, defs)
            rows = _run_rows(db, compiled["sql"])
        except ClarificationNeeded as e:
            return error(LOOKUP_ROUTE, str(e))
        except (MetricQueryError, ValueError) as e:
            return error(LOOKUP_FAILED, str(e))
        if not rows:        # on a snapshot table the record is absent on the date used, not from the data
            own = self._assumed and self._assumed[1] != ap.NOTE_LATEST.format(day=ap._spoken(day))   # the record's own date
            if not day or (self._assumed and getattr(self.ctx, "record_held", True) is None):   # the key on no date at all
                return error(LOOKUP_NONE.format(entity=entity))
            return error((LOOKUP_NONE_LATEST if self._assumed and not own else LOOKUP_NONE_ON).format(entity=entity, day=day))
        if len(rows) > 1:
            return error(LOOKUP_NOT_ONE)
        try:
            batch_hash = _latest_batch_hash(db, self.ctx.dataset, table)
        except Exception:  # noqa: BLE001 - the batch hash labels the fact; its lookup never fails the answer
            batch_hash = ""
        shown = {c: v for c, v in key.items() if c.lower() != "sourcebatch" and "." not in c}
        used = [d["id"] for c in shown for d in [self.ctx.fields.get((table.lower(), c.lower()))] if d]
        out = {"entity": entity, "facts": []}
        for alias, path in compiled["columns"].items():
            t, c = got["attributes"][path]["field"].split(".")
            d = self.ctx.fields.get((t.lower(), c.lower())) or {"id": f"field/{t}/{c}"}
            value = rows[0].get(alias)
            if isinstance(value, float) and value == int(value):
                value = int(value)
            elif isinstance(value, str) and _MIDNIGHT_TEXT.match(value):
                value = _MIDNIGHT_TEXT.match(value).group(1)
            fid = f"F{len(self.facts) + 1}"
            fact = {"definition": d["id"], "label": d.get("label") or c, "value": value, "sql": compiled["sql"],
                    "kind": "field", "batchHash": batch_hash, "modelRevision": revision, "filters": dict(shown),
                    "usedDefinitions": used, "lookup": True, "path": path, "entity": entity}
            if self._assumed:       # the latest snapshot date, not asked: marked on the fact and said under Assumed
                fact["assumed"], fact["assumedNote"] = self._assumed
            self.facts[fid] = {**fact, "plan": {"lookup": args}}
            out["facts"].append({"id": fid, "path": path, "label": fact["label"], "value": value, "filters": fact["filters"],
                                 "definition": ap._short(d["id"])})
        if (self.understood or {}).get("conditions") is not None:    # the stop rule of `query`: what the key restricts
            fields = [ap._short(f["id"]) for c in shown for f in [self.ctx.fields.get((table.lower(), c.lower()))] if f]
            covers = self._covers({"filters": [{"field": f, "value": shown[f.split("/")[-1]]} for f in fields
                                               if f.split("/")[-1] in shown]},
                                  {"D1": {"from": day, "to": day}} if date and day else {})
            open_ = [c["text"] for c in self.understood["conditions"] if c["text"] not in covers]
            out.update(covers=covers, open_conditions=open_)
            if not open_:
                self.covered_by = self.covered_by or out["facts"][0]["id"]
                out["next"] = ANSWER_NOW.format(fid=out["facts"][0]["id"])
        return self._log("lookup", args, out)

    def _snapshot_day(self, table, key, date):
        """A record of a table kept per business date, as the model DECLARES it: its primary key holds the table's
        snapshot field (`metric_sql.snapshot_field`, the one test of every engine). The date the person stated filters
        it; with none, on a table whose records repeat across dates (`answer_path._kept_per_date`, fix round 3), the
        latest snapshot date is read and said under Assumed, exactly as the older path and `query` do
        (`answer_path._latest_snapshot`, NOTE_LATEST); the key gains the date. An event table with no stated date is
        read as before K2. Returns the day used, None when no date applies, or {"error": text}."""
        snap = snapshot_field(self.ctx.defs, table)
        if not snap or snap in key or (not date and not ap._kept_per_date(self.ctx, table)):
            return None
        if date:
            day = self._day(date)
            if day is None:
                return {"error": LOOKUP_DATE.format(value=repr(date))}
            key[snap] = day
            return day
        self.ctx.assumed, self.ctx.assumed_filters = [], set()
        # the workspace's batch, and the record's own latest date when it is absent on the latest one, as every engine
        record = {c: v for c, v in key.items() if c.lower() == str(ap.table_key(self.ctx.defs, table) or "").lower()}
        latest = ap._latest_snapshot(self.ctx, table, snap, record or None)
        if not latest:
            return {"error": LOOKUP_FAILED}
        key[snap] = str(latest)[:10]
        self._assumed = {snap: key[snap]}, self.ctx.assumed[-1]
        return key[snap]

    def _ontology_items(self, words):
        """Entity types of the released ontology (S5-7) whose name, description or synonyms, or one of whose
        relationships, share a word with the words; with the matching relationships and the values the documents state
        for them (evidence mapping). Best first, at most five."""
        asked = _stems(_split(words)) - ap._GENERIC
        onto = self.ontology.get("ontology") or {}
        said = onto.get("ai_context") or {}
        rows = (self.ontology.get("evidence_mapping") or {}).get("evidence_mappings") or []
        if self.ctx.catalog is not None:    # the values documents state, for concepts of the reader's catalog only
            mine = {c.get("id") for c in self.ctx.catalog.get("concepts") or ()}
            rows = [x for x in rows if x.get("concept") in mine]
        found = []
        for e in onto.get("ontology") or ():
            if e.get("type") != "EntityType":
                continue
            name = e.get("concept") or ""
            rels = [r for r in e.get("relationships") or () if asked & _stems(" ".join(
                [_split(r.get("name") or ""), r.get("description") or "",
                 *map(str, (said.get("relationship_synonyms") or {}).get(f"{name}.{r.get('name')}") or ())]))]
            own = asked & _stems(" ".join([_split(name), e.get("description") or "",
                                           *map(str, (said.get("concept_synonyms") or {}).get(name) or ())]))
            if not own and not rels:
                continue
            names = {f"{name}.{r.get('name')}" for r in rels}
            found.append((len(own) + len(rels), {
                "concept": name, "kind": "entity", "description": e.get("description"), "identify_by": e.get("identify_by") or [],
                "relationships": [{"name": r.get("name"), "description": r.get("description")} for r in rels],
                "evidence": [{k: x[k] for k in ("relationship", "concept", "stated", "unit") if x.get(k) is not None}
                             for x in rows if x.get("relationship") in names],
                "release": self.ontology.get("release")}))
        found.sort(key=lambda x: -x[0])
        return [item for _, item in found[:5]]

    def _searched(self, words):
        """find_concepts on the descriptor table (V2.5 search, keyword and meaning legs) plus the declared closure. The
        account's withheld sources are excluded inside the search; a metric or field of a table whose workbook is
        withheld and a concept the session's catalog left out are never shown either. Items keep the old fields; a value
        found adds `value`, an item the closure added names the definition it is `needed_for`."""
        d, ctx = self.descriptors, self.ctx
        vector = None
        if d.get("embedder") is not None:
            try:
                with d["lock"]:
                    vector = ap.query_vector(d["embedder"], str(words))     # one embedding per text (N1 S4)
            except Exception:  # noqa: BLE001 - no question vector costs the meaning leg only
                vector = None
        found = cs.search_descriptors(d["index"], str(words), [ctx.dataset], limit=MAX_CONCEPTS, vector=vector,
                                      exclude_sources=sorted(self.principal["withheld"]))["candidates"]
        # the meaning leg always returns its nearest rows: one it alone found counts only above the plan's floor
        found = [c for c in found if "keyword" in c["legs"] or c.get("stated") or (c.get("similarity") or 0) >= cs.FLOOR]
        card = self.card()
        items = {m["id"]: self._metric_item(m) for m in card["metrics"]}
        items.update({row[0]: self._field_item(t, row) for t in card["tables"] for row in t["fields"]})
        concepts = {f"{ctx.dataset}:concept:{c['id']}": c for c in (ctx.catalog or {}).get("concepts") or ()}

        def item(ident):
            if ident in concepts:
                return self._concept_item(concepts[ident])
            short = ap._short(ident)
            if short not in items:
                return None
            table = items[short]["table"]
            try:
                _check_sources(self.ws, {str(table).lower()} if table else set())
            except SourceWithheld:
                return None
            return dict(items[short])
        out = {}
        for c in found:
            for ident in (c["resolves_to"][:1] if c["kind"] == "value" else c["resolves_to"] or [c["id"]]):
                got = item(ident)
                if got is None or got["id"] in out or len(out) >= MAX_CONCEPTS:
                    continue
                if c["kind"] == "value":
                    got["value"] = c["label_en"] or c["label_zh"]
                out[got["id"]] = got
        for a in cs.closure(found, d["graph"])["added"]:
            got = item(a["id"])
            if got is not None and got["id"] not in out:
                out[got["id"]] = {**got, "needed_for": ap._short(a["for"]) if ":definition:" in a["for"] else a["for"]}
        return self._found(words, list(out.values()))

    def not_held(self, words):
        """The content words (stems) that no label, id, synonym, value, meaning or table description of the semantic layer
        holds: a definite negative. Words such as total or number say how to measure, not what; Chinese is not stemmed, so
        it is never declared missing."""
        if self._vocabulary is None:
            card, texts = ap._card(self.ctx, hidden=True), []    # a withheld table's values count as held, never shown
            for c in (self.ctx.catalog or {}).get("concepts") or ():
                texts += [c.get("label"), *(c.get("synonyms") or []), c.get("definition"), c.get("id")]
            for m in card["metrics"]:
                texts += [m["label"], m["id"], *m["synonyms"], m["definition"], m["table"], m["unit"]]
            for t in card["tables"]:
                texts += [t["table"], t["about"]]
                texts += [json.dumps(row, ensure_ascii=False, default=str) for row in t["fields"]]
            self._vocabulary = _stems(" ".join(_split(x) for x in texts if x))
        return sorted(w for w in _stems(_split(words)) - self._vocabulary if w not in ap._GENERIC and not w.isdigit())

    # ------------------------------------------------------------ values_of

    def values_of(self, field, like=None):
        d = self.ctx.by_short.get(ap._canonical_id(self.ctx, field))
        if (d or {}).get("kind") != "field":
            return self._log("values_of", {"field": field, "like": like},
                             {"error": f"{field!r} is not a field id; use an id find_concepts returned."})
        table, column = d["source_id"].split("/")[-2:]
        if not ap._readable(self.ctx, table):
            return self._log("values_of", {"field": field, "like": like},
                             {"error": "The data this field reads is withheld for this account."})
        self._ran = True            # the field's values are read from here
        values = set(self.ctx.ek.values(table, column)) if self.ctx.ek is not None else set()
        if not values and self.ctx.db is not None:
            try:
                values = ap._list_distinct_values(self.ctx.db, self.ctx.dataset, table, column)
            except MetricQueryError:
                values = set()
        if like:
            want = _flat(like)
            values = {v for v in values if want in _flat(v) or _stems(like) & _stems(v)}
        shown = sorted(values)[:MAX_VALUES]
        self.offered |= set(shown)
        out = {"field": ap._short(d["id"]), "values": shown, "count": len(values)}
        meanings = ap._helios(d.get("source_metadata") or {}).get("values")
        if meanings:
            out["meanings"] = meanings
        return self._log("values_of", {"field": field, "like": like}, out)

    # ------------------------------------------------------------ query

    def checked(self, plan):
        """What `query` checks before any SQL: every filter value and the period stated (`stated`), the fewest filters
        (`_fewest`), every id in the semantic model (`ap.validate_plan`), a measure. Returns {"error": text}, or the
        checked plan with what running it needs: {"plan", "raw", "asked", "dates", "offers", "notes"}. Logs nothing."""
        plan = _whole(plan)         # also when the plan step checks a plan outside `call` (A11)
        for f in plan.get("filters") or ():
            for v in (f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]):
                if not self.stated(v) and not self.returned(v) and not self.translated(f.get("field"), v):
                    return {"error": f"The filter value {v!r} was not stated by the user, returned by values_of or read in "
                                     f"a passage. Call values_of({f.get('field')!r}) and use one of its values, or ask the user."}
        dates = {}
        if plan.get("time"):
            periods, _ = parse_periods(str(plan["time"]))
            if not periods:
                return {"error": f"{plan['time']!r} is no period code can read. Give a day, a month and year, a quarter "
                                 "and year, a year, or two of them to compare."}
            said = {(p["from"], p["to"]) for t in [*self.heard, *self.read] for p in parse_periods(str(t))[0]}
            if not self.stated(plan["time"]) and not {(p["from"], p["to"]) for p in periods} <= said:
                return {"error": f"The period {plan['time']!r} was not stated by the user. Ask the user for the period."}
            dates = {f"D{i}": {k: p[k] for k in ("text", "kind", "from", "to")} for i, p in enumerate(periods, 1)}
        asked = [{"field": f.get("field"), "op": f.get("op") or "=", "value": f.get("value")} for f in plan.get("filters") or ()]
        kept, left_out = self._fewest(asked, plan.get("measure"))
        raw = {"measure": plan.get("measure"), "aggregate": plan.get("aggregate"), "filters": kept,
               "time": list(dates), "time_field": plan.get("time_field"), "group_by": plan.get("group_by"),
               "order": plan.get("order"), "limit": plan.get("limit")}
        offers = {"entities": [], "dates": dates, "numbers": {}, "unresolved": []}
        ctx = self.ctx
        ctx.notes, ctx.caveats, ctx.assumed, ctx.assumed_filters = [], [], [], set()
        try:
            checked = ap.validate_plan(json.dumps(raw), ctx, offers)
        except (ap.PlanError, SourceWithheld, ClarificationNeeded, MetricQueryError, LookupError) as e:
            return {"error": _failed(e)}
        if not checked["measure"]:
            return {"error": "A query needs a measure: a metric or field id from find_concepts."}
        return {"plan": checked, "raw": raw, "asked": asked, "dates": dates, "offers": offers, "notes": left_out}

    def query(self, plan):
        args = {"plan": plan}

        def error(text):
            return self._log("query", args, {"error": text})
        got = self.checked(plan)
        if "error" in got:
            return error(got["error"])
        checked, raw, asked, dates, offers, left_out = (got[k] for k in ("plan", "raw", "asked", "dates", "offers", "notes"))
        ctx = self.ctx
        shared = self._shared_name(checked)
        if shared:          # N1 S3: the older path's question with its choices; the model never picks a record
            self.clarified = shared
            return error(SHARED_NAME)
        self.considered.append(ctx.by_short[checked["measure"]]["id"])
        self._ran = True            # SQL starts here: an error from now on is a call that ran
        try:
            facts = ap._all_facts(ctx, checked, offers)
        except (ap.PlanError, SourceWithheld, ClarificationNeeded, MetricQueryError, LookupError) as e:
            return error(_failed(e))
        if ctx.assumed and not dates and checked["aggregate"] not in ("value", "min", "max", "avg"):   # a measure's date: asked
            if (self.understood or {}).get("conditions"):    # what the filters stand for is fixed, though no value came
                self._covers({**raw, "filters": asked}, dates)
            latest = sorted(v for _, v in ctx.assumed_filters)[-1]
            return self._log("query", args, {"needs": "business date", "latest": latest, "message": (
                "This measure is defined per business date and the user stated none. Ask the user which date; offer the "
                f"latest date in the data ({latest}) as a choice. Do not answer for a date the user did not pick.")})
        out = {"facts": [], "notes": list(ctx.notes) + left_out}
        for f in facts:
            fid = f"F{len(self.facts) + 1}"
            fact = {k: v for k, v in f.items() if k not in ("rows", "aggregate")}
            added = {k: v for k, v in (fact.get("filters") or {}).items()
                     if (k.rpartition(".")[2].lower(), str(v)[:10]) in ctx.assumed_filters}
            if added and ctx.assumed:   # the model's declared date rule, not asked: marked and said under Assumed (K2)
                fact["assumed"], fact["assumedNote"] = added, ctx.assumed[-1]
            if f.get("rows") is not None:
                groups, sentence, fact["value"] = ap._grouped(ctx, checked, f)
                fact["groups"], fact["sentence"] = groups, sentence
            self.facts[fid] = {**fact, "plan": checked}
            out["facts"].append({"id": fid, "label": fact["label"], "value": fact["value"], "filters": fact["filters"],
                                 "definition": ap._short(fact["definition"]),
                                 **({"groups": fact["groups"]["rows"], "cut": fact["groups"]["cut"]} if "groups" in fact else {})})
        if ctx.combined:
            kid = f"K{len(self.comparisons) + 1}"
            self.comparisons[kid] = dict(ctx.combined)
            out["comparison"] = {"id": kid, **{k: v for k, v in ctx.combined.items() if k != "sentence"}}
        if out["facts"] and (self.understood or {}).get("conditions") is not None:
            covers = self._covers({**raw, "filters": asked}, dates)     # a filter left out is covered by what replaced it
            open_ = [c["text"] for c in self.understood["conditions"] if c["text"] not in covers]
            out.update(covers=covers, open_conditions=open_)
            if not open_:
                self.covered_by = self.covered_by or out["facts"][0]["id"]
                out["next"] = ANSWER_NOW.format(fid=out["facts"][0]["id"])
        if len(out["facts"]) == 1:      # one fact: its fields at the top, as the model reads them first
            out.update(out.pop("facts")[0])
        return self._log("query", args, out)

    def unmasked(self, hints):
        """The hints this reader's masking leaves unchanged (`ask_actions._shown_hints`): only those are real choices."""
        return [h for h in hints if self.masked is None or self.masked(h) == h]

    def _shared_name(self, checked):
        """(reason, hints) when an "=" filter of the checked plan is a name that two or more records of one readable
        table hold (the older path's ambiguous entity, `answer_path._entities`), built by `answer_path.shared_name`
        and `_entity_hints`; None otherwise, and when fewer than two choices can be written."""
        ctx = self.ctx
        if ctx.ek is None:
            return None
        names = {(t, c): k for t, k, c in ap.identifying_names(ctx)}    # a record's only name column; readable tables
        equal = []          # (table, column, value) of every "=" filter of the plan
        for f in checked.get("filters") or ():
            d = ctx.by_short.get(ap._canonical_id(ctx, f.get("field")) or "") if isinstance(f, dict) else None
            if d is not None and f.get("op", "=") == "=" and not isinstance(f.get("value"), list):
                equal.append((*d["source_id"].split("/")[-2:], str(f["value"]).strip().casefold()))
        for table, column, want in equal:
            key = names.get((table, column))
            # the rows that match EVERY "=" filter of the plan on this table: a key or another filter beside the name
            # that leaves one record is no second reading (fix round 1, I3)
            mine = [(c, v) for t, c, v in equal if t == table]
            rows = [r for r in ctx.rows(table) if all(str(r.get(c) or "").strip().casefold() == v for c, v in mine)] if key else []
            keys = sorted({r[key] for r in rows})
            if len(keys) < 2:
                continue
            said = next(str(f["value"]) for f in checked["filters"] if isinstance(f, dict) and str(f.get("value")).strip().casefold() == want)
            entity = {"table": table, "column": key, "value": None, "how": "named", "text": rows[0][column],
                      "span": said, "ambiguous": keys[:10], "count": len(keys)}
            exc = ap.shared_name(entity)
            hints = ap._entity_hints(ctx, exc, entity).get("hints") or []
            if len(self.unmasked(hints)) >= 2:
                return str(exc), hints
        return None

    def _fewest(self, filters, measure):
        """(filters to run, notes): the plan's filters without those that add nothing. When one value per column of a
        declared key of the measure's table (primary or unique, its batch and date columns aside) identifies the record,
        every other filter is left out. A filter whose value the measure's own label or table name states, or whose
        declared meaning names the measure's table, restates the definition and is left out. A filter the measure
        requires is always kept."""
        ctx = self.ctx
        d = ctx.by_short.get(ap._canonical_id(ctx, measure) or "") if isinstance(measure, str) else None
        if d is None:
            return filters, []
        h = ap._helios(d.get("source_metadata") or {})
        table = h.get("dataset") if d.get("kind") == "metric" else d["source_id"].split("/")[-2]
        if not table:
            return filters, []

        def place(f):
            fd = ctx.by_short.get(ap._canonical_id(ctx, f.get("field")) or "")
            return (fd, *fd["source_id"].split("/")[-2:]) if fd else (None, None, None)

        def role(column):
            return ap._helios((ctx.fields.get((table.lower(), column.lower())) or {}).get("source_metadata") or {}).get("role")
        required = {c for c in h.get("required_filters") or {}}
        fixed = [f for f in filters if place(f)[1] == table and place(f)[2] in required]
        kept, notes = list(filters), []
        one = {place(f)[2]: f for f in filters if place(f)[1] == table and f["op"] == "=" and not isinstance(f["value"], list)}
        meta = next((x.get("source_metadata") or {} for x in ctx.defs if x.get("kind") == "dataset"
                     and x["source_id"].split("/")[-1] == table), {})
        for key in [meta.get("primary_key") or [], *(meta.get("unique_keys") or [])]:
            own = [c for c in key if role(c) not in ("audit", "time")]
            if own and all(c in one for c in own):
                gone = [f for f in kept if f not in fixed and not (place(f)[1] == table and place(f)[2] in key)]
                if gone:
                    notes.append(f"{', '.join(own)} identifies one record of {table}; the filter(s) on "
                                 f"{', '.join(str(place(f)[2]) for f in gone)} add nothing and were left out.")
                kept = [f for f in kept if f not in gone]
                break
        said = _flat(" ".join([h.get("label") or d.get("label") or "", _split(table)]))
        for f in list(kept):
            fd, _, column = place(f)
            values = f["value"] if isinstance(f["value"], list) else [f["value"]]
            meanings = ap._helios((fd or {}).get("source_metadata") or {}).get("values") or {}
            meanings = meanings if isinstance(meanings, dict) else {}
            if fd is None or f in fixed or not all(re.search(r"[^\W\d_]", str(v)) for v in values):
                continue
            if all(_within(_flat(v), said) or re.search(rf"\b{re.escape(table)}\b", str(meanings.get(str(v), "")))
                   for v in values):
                kept.remove(f)
                notes.append(f"{h.get('label') or d.get('label')} already restricts to {', '.join(map(str, values))}; the "
                             f"filter on {column} restates it and was left out.")
        return kept, notes

    def _covers(self, plan, dates):
        """The texts of the understand step's conditions that the plan restricts the answer to: a filter value written in
        the condition (or whose words or recorded meaning share a word with it), or the condition's period. A filter value
        that matches a condition is kept in `fixed`: it stands for the person's words, so it is no choice made for them."""
        values = []
        for f in plan["filters"]:
            for v in (f["value"] if isinstance(f["value"], list) else [f["value"]]):
                d = self.ctx.by_short.get(ap._canonical_id(self.ctx, f["field"]) or "")
                meanings = ap._helios((d or {}).get("source_metadata") or {}).get("values") or {}
                meaning = meanings.get(str(v), "") if isinstance(meanings, dict) else ""
                values.append((v, _flat(v), _stems(_split(v)) | _stems(meaning)))
        spans = {(p["from"], p["to"]) for p in dates.values()}
        out = []
        for c in self.understood["conditions"]:
            text = " ".join([c["text"], c.get("english") or ""])
            flat, stems = _flat(text), _stems(text) - ap._GENERIC
            period = {(p["from"], p["to"]) for p in parse_periods(text)[0]}
            matched = [raw for raw, v, s in values if v and _within(v, flat) or s & stems]
            self.fixed |= {str(raw) for raw in matched}
            if matched or (period and period <= spans):
                out.append(c["text"])
        return out

    # ------------------------------------------------------------ passages

    def _pid(self, source_id, chunk_id):
        for pid, (s, c) in self.passages.items():
            if (s, c) == (source_id, chunk_id):
                return pid
        pid = f"P{len(self.passages) + 1}"
        self.passages[pid] = (source_id, chunk_id)
        return pid

    def _title(self, source_id):
        return next((s.get("title") or s["id"] for s in self.ws["sources"] if s["id"] == source_id), source_id)

    def search_passages(self, words, document=None, concept=None):
        args = {"words": words, "document": document, "concept": concept}
        ctx = self.ctx
        scope = None
        if document:
            scope = [document] if any(s["id"] == document for s in self.ws["sources"]) and self.visible(document) else None
            scope = scope or ap._named_documents(ctx, document) or [
                s["id"] for s in self.ws["sources"] if self.visible(s["id"]) and _flat(document) in _flat(s.get("title") or "")]
            if not scope:
                titles = sorted(self._title(s["id"]) for s in self.ws["sources"]
                                if s.get("kind") not in ap._DATA_KINDS and self.visible(s["id"]))
                return self._log("search_passages", args, {"error": f"No readable document is named {document!r}.",
                                                           "documents": titles[:30]})
        self._ran = True                # the passages are searched from here (a document name nobody reads is refused above)
        self.searched |= set(scope or ())
        picked = []                     # (source id, chunk id, matched clause texts)
        if concept:
            c = next((c for c in (ctx.catalog or {}).get("concepts") or () if _flat(c.get("label")) == _flat(concept)
                      or c.get("id") == concept), None)
            if c is None:
                return self._log("search_passages", args, {"error": f"No concept is labelled {concept!r}; use a label find_concepts returned."})
            refs = (c.get("evidence") or {}).get("refs") or ()
            linked = {k.get("definition_id") for k in c.get("links") or ()}
            pairs = [(r["sourceId"], r["chunkId"]) for r in refs if isinstance(r, dict)]
            pairs += [(k["source_id"], k["chunk_id"]) for k in (ctx.links() if ctx.links else [])
                      if k.get("definition_id") in linked and k.get("relation") != "none" and k.get("status") != "rejected"]
            picked = [(s, ch, []) for s, ch in dict.fromkeys(pairs) if not scope or s in scope]
        try:
            clauses, hidden = ap._clauses(ctx, str(words), [], scope=scope)   # a withheld clause is only scored, never shown
        except ValueError:      # the text index rejects query syntax (a quoted phrase): the words are searched as words
            clauses, hidden = ap._clauses(ctx, _QUERY_SYNTAX.sub(" ", str(words)), [], scope=scope)
        # an identifier the words give (a report or contract reference) finds the passages that state it verbatim, first
        idents = [w for w in ap._TOKEN.findall(str(words)) if len(w) >= 5 and re.search(r"\d", w) and re.search(r"[A-Za-z]", w)]
        if idents:
            try:
                rows = ap._search(ctx, " ".join(idents), limit=40, only=scope)[0]
            except ValueError:
                rows = []
            for row in rows:
                lines = [ln.strip() for ln in row["text"].splitlines() if any(i in ln for i in idents)]
                if lines and not any(p[:2] == (row["source_id"], row["chunk_id"]) for p in picked):
                    picked.append((row["source_id"], row["chunk_id"], lines[:3]))
        for cl in clauses:
            hit = next((p for p in picked if p[:2] == (cl["source_id"], cl["chunk_id"])), None)
            if hit is None:
                hit = (cl["source_id"], cl["chunk_id"], [])
                picked.append(hit)
            hit[2].append(cl["text"])
        out, headed = [], set()
        for source_id, chunk_id, matches in picked:
            if not self.visible(source_id) or len(out) >= MAX_PASSAGES:
                continue
            row = ap._row(ctx, source_id, chunk_id)
            if row is None:
                continue
            if matches and all(_line(m) in self._repeated(source_id) for m in matches):    # header-only: once per source
                if source_id in headed:
                    continue
                headed.add(source_id)
            out.append({"id": self._pid(source_id, chunk_id), "source": source_id, "title": self._title(source_id),
                        "matches": matches[:3], "text": row["text"][:700]})
        if not document and not concept:
            out += self._inside(str(words), out)
        self.read.extend(p["text"] for p in out)      # what a search shows is a passage's words, as a read is
        result = {"passages": out}
        flagged = {}
        for p in out:
            by = [{"source": a, "title": self._title(a)} for a in self.amenders(p["source"])]
            if by:
                p["amended_by"] = by
                flagged[p["title"]] = by
            of = [{"source": o, "title": self._title(o)} for o in (self._changing if self._changing.get(p["source"]) else ())
                  if p["source"] in self.amenders(o)]
            if of:
                p["amends"] = of
        if flagged:
            result["amended"] = AMENDED.format(originals=", ".join(flagged), verb="is" if len(flagged) == 1 else "are",
                                               amenders=", ".join(dict.fromkeys(f"{a['title']} ({a['source']})"
                                                                                for by in flagged.values() for a in by)))
        best = next((c for c in clauses if self.visible(c["source_id"])), None)    # the best readable clause
        if hidden and (best is None or hidden["score"] > best["score"] or (
                hidden["score"] == best["score"] and hidden["covered"] - best["covered"])):   # the old path's rule
            result["withheld"] = "as reported before: not readable" if self._withheld else WITHHELD
            self._withheld = True
        self.scores = {p["id"]: next((c["score"] for c in clauses if c["chunk_id"] == self.passages[p["id"]][1]), 0)
                       for p in out}
        return self._log("search_passages", args, result)

    # ------------------------------------------------------------ forms

    def _form_rows(self, source_id):
        rows = self.ctx.chunks.read(self.ctx.dataset, source_id) if self.ctx.chunks is not None else []
        return sorted(rows, key=lambda r: r.get("order", 0))

    def _parse_form(self, source_id):
        """The populated fields of an XFA form source, in stored order, or None when it is no form. Reads three stored
        shapes: `xfa:data/...` lines in one text block, `xfa: data/...` lines (one per chunk), and a readable passage
        (`V2_XFA_PASSAGES`: a context line, `label: value` and the original line). A value is stored JSON-escaped and
        is decoded; one cut across chunks is joined first."""
        if source_id in self._forms:
            return self._forms[source_id]
        fields, open_ = [], None            # open_: the field whose quoted value has not closed yet
        for r in self._form_rows(source_id):
            text = r["text"]
            readable = xfa.is_readable(text)
            lines = [xfa.original_line(text)] if readable else [x.strip() for x in text.splitlines()]
            found = [(m[1], m[2], _closes(m[2])) for m in map(_XFA_LINE.match, (x for x in lines if x)) if m]
            if readable and not found:      # a summary passage: no field
                continue
            if not found and open_ is not None:
                value = _join_cut(open_["value"], text.strip("\r\n"))
                closed = _closes(value)
                open_["value"] = value.removesuffix('"') if closed else value
                open_ = None if closed else open_
                continue
            for path, value, closed in found:
                root, group, label, key, depth = _form_field(path)
                fields.append({"root": root, "group": group, "label": label, "key": key, "depth": depth,
                               "value": value.removesuffix('"') if closed else value, "chunk": r["chunk_id"]})
                open_ = None if closed else fields[-1]
        for f in fields:
            try:
                f["value"] = json.loads('"' + f["value"] + '"')
            except ValueError:              # not valid JSON text (a plain-text line): keep it as stored
                pass
            f["value"] = f["value"].strip()
        fields = [f for f in fields if f["value"]]
        self._forms[source_id] = fields or None
        return self._forms[source_id]

    def _mask_form(self, text):
        text = mask_text(text)
        return self.masked(text) if self.masked is not None else text

    def _form_item(self, source_id, f, register=True):
        return {"group": f["group"], "label": f["label"], "value": self._mask_form(f["value"]),
                "id": self._pid(source_id, f["chunk"]) if register else None}

    def read_form(self, document=None, quiet=False):
        """`quiet`: the understand step's look at the list; nothing is logged and no call is counted."""
        args = {"document": document}
        log = (lambda tool, a, result: result) if quiet else self._log
        forms = {s["id"]: s for s in self.ws["sources"]
                 if s.get("kind") not in ap._DATA_KINDS and self.visible(s["id"]) and self._parse_form(s["id"])}
        if document is None:
            out = []
            for source_id, s in list(forms.items())[:MAX_FORMS]:
                fields = self._forms[source_id]
                head = [self._form_item(source_id, f, register=not quiet) for f in fields if f["depth"] <= 1 and _FORM_KEY.search(f["key"])][:8]
                out.append({"document": source_id, "title": s.get("title") or source_id, "form": fields[0]["root"], "header": head})
            return log("read_form", args, {"forms": out} if out else {"error": "No readable form is stored for this account."})
        name = _flat(document)
        source_id = document if document in forms else next((i for i, s in forms.items() if _flat(s.get("title") or "") == name), None)
        if source_id is None:
            return self._log("read_form", args, {"error": f"No readable form is named {document!r}.",
                                                 "forms": [{"document": i, "title": s.get("title") or i} for i, s in forms.items()][:MAX_FORMS]})
        self._ran = True
        fields = self._forms[source_id]
        by_key = sorted(range(len(fields)), key=lambda i: not _FORM_KEY.search(fields[i]["key"]))     # stable: stored order within each
        keep = sorted(by_key[:MAX_FORM_FIELDS])
        shown = [self._form_item(source_id, fields[i]) for i in keep]
        self.read.extend(f"{f['label']}: {f['value']}" for f in shown)
        out = {"document": source_id, "title": forms[source_id].get("title") or source_id, "form": fields[0]["root"], "fields": shown}
        if len(fields) > MAX_FORM_FIELDS:
            out["cut"] = (f"Only {MAX_FORM_FIELDS} of {len(fields)} populated fields are shown (labels ending in Name, Id, Number, "
                          "RefNum, Date, Type or Amount first). Search the form's passages for another field.")
        return self._log("read_form", args, out)

    def _inside(self, words, shown):
        """Passages of a document that states, word for word, a record the question names (a condition of the
        understand step), found by the search's other words inside that document: the global search reaches such a
        document through the record's line, and a clause in the document's own language only through a search kept to
        it (stage 5). At most INSIDE_DOCS documents and INSIDE_PASSAGES new passages each; each says which record."""
        records = [c["text"] for c in (self.understood or {}).get("conditions") or () if len(_flat(c["text"])) >= 4]
        rest = " ".join(w for w in words.split() if not any(_within(_flat(w).strip(",.;:"), _flat(r)) for r in records))
        if not records or not rest.strip():
            return []
        docs = {}
        for p in shown:
            text = _flat(self.passage_text(p["id"]) or "")
            hit = next((r for r in records if _within(_flat(r), text)), None)
            if hit and p["source"] not in docs:
                docs[p["source"]] = hit
        have, out = {self.passages[p["id"]] for p in shown}, []
        for source_id, record in list(docs.items())[:INSIDE_DOCS]:
            try:
                clauses, _ = ap._clauses(self.ctx, rest, [], scope=[source_id])
            except ValueError:
                clauses, _ = ap._clauses(self.ctx, _QUERY_SYNTAX.sub(" ", rest), [], scope=[source_id])
            added = {}
            for cl in clauses:
                pair = (cl["source_id"], cl["chunk_id"])
                if pair in added:
                    added[pair]["matches"] = added[pair]["matches"][:2] + [cl["text"]]
                    continue
                row = ap._row(self.ctx, *pair) if pair not in have and len(added) < INSIDE_PASSAGES else None
                if row is not None:
                    added[pair] = {"id": self._pid(*pair), "source": source_id, "title": self._title(source_id),
                                   "matches": [cl["text"]], "text": row["text"][:700], "states_record": record}
            have |= set(added)
            out += added.values()
        return out

    def _repeated(self, source_id):
        """The repeated lines of a source (a page header or footer), as `_line` writes them: lines at least 3 chunks and
        at least half of its chunks hold. A source of fewer than 3 chunks has none. Read once per source per session.
        ponytail: the thresholds (3 chunks, half) are untested on a real paged report's chunking. A search's matches are
        identifier lines and clause windows (sentences, label/value pairs), not lines, so the rule fires only on a
        matched whole line; a window that joins a header to body text is content and is kept. Tune them on the live
        AR-A7 check."""
        if source_id not in self._headers:
            rows = self.ctx.chunks.read(self.ctx.dataset, source_id) if self.ctx.chunks is not None else []
            count = {}
            for r in rows:
                for ln in {_line(x) for x in r["text"].splitlines()} - {""}:
                    count[ln] = count.get(ln, 0) + 1
            self._headers[source_id] = {ln for ln, n in count.items() if n >= 3 and 2 * n >= len(rows)}
        return self._headers[source_id]

    def _lines(self, source_id):
        src = next((s for s in self.ws["sources"] if s["id"] == source_id), {})
        path = os.path.splitext(os.path.basename((src.get("citation") or {}).get("path") or ""))[0]
        rows = self.ctx.chunks.read(self.ctx.dataset, source_id) if self.ctx.chunks is not None else []
        return [src.get("title") or "", path, *(ln for r in rows for ln in r["text"].splitlines())]

    def amenders(self, source_id):
        """Readable documents that amend this one: a line of theirs states a reference of this document (an identifier
        it states that no table holds) beside a word that changes, amends or supersedes. Their own file name does not
        count as this document's reference."""
        if self._amenders is None:
            docs = [s["id"] for s in self.ws["sources"] if s.get("kind") not in ap._DATA_KINDS and self.visible(s["id"])]
            self._changing = {d: [ln for ln in self._lines(d) if _AMENDS.search(ln)] for d in docs}
            self._own = {d: set(_refs(self.ctx, self._lines(d)[1])) for d in docs}     # its file name (a title may name the original)
            self._amenders = {}
        if source_id not in self._amenders:
            refs = set(_refs(self.ctx, " ".join(self._lines(source_id)))) if source_id in self._changing else set()
            self._amenders[source_id] = [a for a, lines in self._changing.items() if a != source_id and any(
                _names(r, ln) for r in refs - self._own[a] for ln in lines)]
        return self._amenders[source_id]

    def amendment(self, cited, conclusion):
        """The earlier value and the value in force, when a cited passage changes the value the answer gives:
        {"earlier", "in_force", "source"}; else None. First the record roles of the links on the cited passages (an
        `earlier` link beside a link of the same definition), else a change a passage of an amending document states
        ("由 A 变更为 B", "from A to B"). Only a change whose earlier or new value the conclusion states counts."""
        said = _flat(conclusion)

        def stated(*values):
            return any(v not in (None, "") and _within(_flat(v), said) for v in values)
        links = self.ctx.links() if self.ctx.links else []
        for k in links:
            pair = (k.get("source_id"), k.get("chunk_id"))
            if pair not in cited or k.get("record_role") != "earlier" or k.get("stated_value") in (None, ""):
                continue
            now = next((x for x in links if x is not k and (x.get("source_id"), x.get("chunk_id")) == pair
                        and x.get("definition_id") == k.get("definition_id") and x.get("record_role") != "earlier"
                        and x.get("stated_value") not in (None, "")), None)
            if now and stated(k["stated_value"], now["stated_value"]):
                return {"earlier": str(k["stated_value"]), "in_force": str(now["stated_value"]), "source": self._title(pair[0])}
        for source, chunk in cited:
            self.amenders(source)       # reads which documents change another
            if not any(source in self.amenders(o) for o in self._changing if o != source):
                continue
            row = ap._row(self.ctx, source, chunk)
            for m in _CHANGE.finditer(row["text"] if row else ""):
                old, new = m[1] or m[3], m[2] or m[4]
                if stated(old, new):
                    return {"earlier": old, "in_force": new, "source": self._title(source)}
        return None

    def passage_text(self, pid):
        """The full text of a passage this session handed out and the account may read, else None."""
        if pid not in self.passages or not self.visible(self.passages[pid][0]):
            return None
        row = ap._row(self.ctx, *self.passages[pid])
        return row["text"] if row else None

    def read_passage(self, passage_id, value=None):
        args = {"passage_id": passage_id, "value": value}
        text = self.passage_text(passage_id)
        if text is None:
            return self._log("read_passage", args, {"error": f"{passage_id!r} is not a passage id search_passages returned."})
        self.read.append(text)
        out = {"id": passage_id, "title": self._title(self.passages[passage_id][0]), "text": text[:PASSAGE_CHARS]}
        if value is not None:
            copied = self.copied(passage_id, value)
            out.update({"copied": copied} if copied else {"error": f"{value!r} is not written word for word in {passage_id}."})
        return self._log("read_passage", args, out)

    def copied(self, pid, value):
        """The passage's own span that writes the value (case aside; spaces between a CJK character and a digit do not
        count, so "18 個月" finds "18個月"), or None. Never a part picked out of the value: a value that is not one span
        of the passage has no copy (A7; the older path's `_as_written` takes a first number and is not used here)."""
        text = self.passage_text(pid)
        if text is None or value in (None, ""):
            return None
        return _span(value, text)

    def picked(self, pid, value):
        """True when the read step's copy check of the older path accepts the value: the value as written, or its first
        number standing alone in the passage (`answer_path._as_written`). The loop keeps that check, so an answer it
        passed is still never sent back, but takes no figure from it."""
        text = self.passage_text(pid)
        if text is None or value in (None, ""):
            return False
        got = ap._as_written("number" if re.search(r"\d", str(value)) else "text", str(value), ap._norm(text))
        return ap._norm(got).casefold() in ap._norm(text).casefold()

    # ------------------------------------------------------------ compare

    # ------------------------------------------------------------ V2_ASK_LOOP: compare and choices

    def compare_stated_to_record(self, definition, record=None, period=None):
        """What visible documents state for a field, set against the recorded value (V2_ASK_LOOP). It reuses the document and
        database evaluation of `doc_db_summary` (record keys, periods, amendments, conflicts, conditions, currency, the
        guarded compiler); Decimal arithmetic stays in that module. A currency mismatch is refused, never converted."""
        from .. import doc_db_summary as ds
        from .. import stated_terms as st
        args = {"definition": definition, "record": record, "period": period}

        def error(text):
            return self._log("compare_stated_to_record", args, {"error": text})
        d = self.ctx.by_short.get(ap._canonical_id(self.ctx, definition))
        if (d or {}).get("kind") != "field":
            return error(f"{definition!r} is not a field id; use an id search_model returned.")
        table, column = d["source_id"].split("/")[-2:]
        if not ap._readable(self.ctx, table):
            return error(WITHHELD_DATA)
        norm = f"{table}.{column}"
        links = [k for k in (self.ctx.links() if self.ctx.links else []) if self.visible(k.get("source_id"))]
        terms = self.stated_terms
        if terms is None:
            try:
                terms = st.terms_for(self.ctx.db, self.ctx.dataset, self.visible, sources={s["id"] for s in self.ws["sources"]}) \
                    if self.ctx.db is not None else []
            except Exception:       # noqa: BLE001 - no stored terms is no terms; the links still answer
                terms = []
        terms = [x for x in terms if self.visible(x.get("source_id"))]
        plan = {"document_definitions": [norm], "measures": {}, "period": period}
        rows = ds.document_facts(links, terms, plan)[0]
        if record:
            rows = [r for r in rows if any(_flat(record) == _flat(k) for k in r["entity_keys"])]
        if not rows:
            return error(f"No readable document states a value of {norm}" + (f" for the record {record!r}" if record else "") + ".")
        if any(not ap._readable(self.ctx, ds._split_key(k)[0]) for r in rows for k in r["entity_keys"]):
            return error(WITHHELD_DATA)     # a record key of a withheld table: no name of it, and no sign whether the record exists
        self._ran = True
        runner = _Quiet(self.runner or ds.sql_runner(self.ws, self.ctx.db, self.ctx.ek))
        try:
            done = ds.evaluate(rows, plan, runner, entity_keys=self.ctx.ek)["rows"]
        except _Withheld:                   # the compiler's message names tables and the workbook: never returned or traced
            return error(WITHHELD_DATA)
        quotes = {(("link" if "link_id" in k else "term"), k.get("link_id", k.get("term_id"))): ds._passage(k) for k in links}
        shown = []
        for r in done:
            cites = [{"document": self._title(c["source_id"]), "passage": self._pid(c["source_id"], c["chunk_id"]), "kind": c["kind"]}
                     for c in r["citations"] if c.get("source_id") and self.visible(c["source_id"])]
            effective = [m for c in r["citations"] for m in re.findall(
                r"effective(?:\s+(?:from|on|as of))?\s+(\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4})", quotes.get((c["kind"], c["id"]), ""))]
            out = {"record": r["entity_keys"], "period": ds._period_text(r["queried_period"] or r["period"]), "stated": r["stated"],
                   "unit": r["unit"], "currency": ds._currency(r["unit"], r["stated"])[0], "recorded": r["recorded"], "result": r["result"],
                   "status": r["status"], "gap": r["gap"], "gap_unit": r["gap_unit"], "gap_direction": r["gap_direction"],
                   "reason": r["reason"] or r["assumption"], "note": r["note"], "amended_from": r["amended_from"],
                   "condition": r["condition"], "citations": cites, "effective": effective,
                   "passage": cites[0]["passage"] if cites else None, **({"conflicting": r["conflicting"]} if r.get("conflicting") else {})}
            if r["result"] in ds._COUNTED:      # only a verdict is a comparison the answer may take its value from (K1)
                kid = f"K{len(self.comparisons) + 1}"
                self.comparisons[kid] = {"op": "==", "left": {"from": None, "value": r["stated"]},
                                         "right": {"from": None, "value": r["recorded"]}, "value": r["result"],
                                         "passages": [c["passage"] for c in cites]}     # the answer cites one of them
                out["id"] = kid
            shown.append(out)
        return self._log("compare_stated_to_record", args, {"definition": norm, "comparisons": shown})

    def list_choices(self, kind, words=None, field=None):
        """Real choices for a question back (V2_ASK_LOOP), built by code from the model (kind measure), the values of a
        field (value) or the readable documents that match the words (document), and only those this reader's masking
        leaves unchanged. Fewer than two real choices: none, with the note."""
        args = {"kind": kind, "words": words, "field": field}
        question, items = self.heard[0], []
        if kind == "measure":
            got = self.call("find_concepts", words=words or question)
            for h in got.get("concepts") or ():
                d = self.ctx.by_short.get(h["id"]) if h["kind"] in ("metric", "field") else None
                if d is not None:
                    items.append({"label": ap._name(self.ctx, d), "value": h["id"], "reply": f"{ap._what(self.ctx, d)}?"})
        elif kind == "value":
            got = self.call("values_of", field=field or "")
            items = [{"label": str(v), "value": str(v), "reply": f"{question} ({v})"} for v in got.get("values") or ()]
        elif kind == "document":
            got = self.call("search_passages", words=words or question)
            items = [{"label": t, "value": t, "reply": f"{question} (in {t})"}
                     for t in dict.fromkeys(p["title"] for p in got.get("passages") or ())]
        else:
            return self._log("list_choices", args, {"error": "kind is measure, value or document.", "choices": []})
        self._ran = True
        real = [c for c in items if self.unmasked(list(c.values())) == list(c.values())][:6]
        if len(real) < 2:
            why = got.get("error") if isinstance(got, dict) and not items else None     # a cap or a refusal of an inner call
            return self._log("list_choices", args, {"choices": [], "note": why or "fewer than two real choices this reader can see: "
                                                    "answer, refuse, or ask without choices from another source."})
        return self._log("list_choices", args, {"choices": real})

    def compare(self, a, b, op):
        args = {"a": a, "b": b, "op": op}

        def operand(x):
            if x in self.facts:
                return self.facts[x]["value"]
            if x in self.comparisons:
                return self.comparisons[x]["value"]
            if self.stated(x):      # a quantity the passage writes ("40 units") compares as its one number
                nums = re.findall(r"-?\d[\d,]*(?:\.\d+)?", str(x))
                return nums[0].replace(",", "") if len(nums) == 1 else x
            raise ValueError(f"{x!r} is not a fact id, a comparison id, or a value the user stated or a passage read.")
        try:
            left, right = operand(a), operand(b)
            if op == "ratio":
                value = round(ap._as_number(left) / ap._as_number(right), 6)
            elif op in (">=", ">", "<=", "<", "==", "difference"):
                value = ap.compute(op, left, right)
            else:
                raise ValueError(f"op {op!r} is not one of difference, ratio, >, >=, <, <=, ==.")
        except (TypeError, ValueError, ZeroDivisionError) as e:
            return self._log("compare", args, {"error": str(e)})
        kid = f"K{len(self.comparisons) + 1}"
        self.comparisons[kid] = {"op": op, "left": {"from": a, "value": left}, "right": {"from": b, "value": right}, "value": value}
        return self._log("compare", args, {"id": kid, "value": value})
