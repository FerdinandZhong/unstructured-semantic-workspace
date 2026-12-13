"""DS-19 (offline): DS-B1 to DS-B10 through the real summary route behind `/api/ask` (V2_DOC_DB_SUMMARY on), on the temporary local
PostgreSQL (V2_PG_BIN) with the synthetic manufacturing and finance data, the real guarded `sql_runner` and scripted chats.

Not a model measurement: the replies of the term reader, the planner and the summariser are what a correct model would write,
built from the three answer files only (`fixtures/doc_db_summary/benchmark_replies.json`). The test measures the code path.

Inputs per question:
- Stated terms: each document's passages go through the real `stated_terms.run_document` (cue gate, validation, exact entity lookup
  over the dataset, periods, amendments) with a scripted reader, and are stored in the temporary database. Contracts are the
  real text of the PDFs of `demo_data/manufacturing/documents_zh` (cut as in `test_stated_terms_benchmark`; MFG-ZH-04 one passage
  per table line, as the demo state stores it); finance documents are the real markdown, one passage per line.
- Links, as `visible_links` returns them: the identifying links (relation `is_about`, the record the document is about); one context link
  per written finance account (an ASSUMPTION: nothing verifies that the real linker writes it, and the real lookup needs it); and, for
  FIN-005 only, GIVEN value links (relation `states_value_of`) for its profile facts, plus one control that states a value the record does not
  hold. The profile rows of DS-B8 therefore test the comparison, not the linker.
- A document of the Chinese pack is stored under the workspace source that stands in for it (the workspace holds no MFG-ZH-* source).
Scores are written to docs/progress/2026-12-10-doc-db-benchmark-offline.md by the last test."""
import json
import re
from pathlib import Path

import pytest

from semantic_pipeline_v2 import doc_db_summary as ds, stated_terms as st
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_doc_db_summary_route import CHUNKS, Chat, ask, serve  # noqa: F401  (serve is a fixture)
import test_stated_terms_benchmark as s3

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests_v2/fixtures/doc_db_summary"
BENCH = json.loads((FIX / "benchmark.json").read_text(encoding="utf-8"))
REPLIES = json.loads((FIX / "benchmark_replies.json").read_text(encoding="utf-8"))
OUT = ROOT / "docs/progress/2026-12-10-doc-db-benchmark-offline.md"
QUESTIONS = {q["id"]: q for q in BENCH["questions"]}
SOURCE_OF = {doc: d["source"] for doc, d in REPLIES["documents"].items()}       # benchmark document -> workspace source
DOC_OF = {v: k for k, v in SOURCE_OF.items()}
SCORES = {}
WORKSPACE = {"manufacturing": "manufacturing", "finance": "financial-services"}      # the benchmark file says finance


# ---------------------------------------------------------------- the documents as passages and chunks

def passages_of(doc):
    d = REPLIES["documents"][doc]
    if d["shape"] == "clauses":
        return s3.load(doc)
    # MFG-ZH-04 as the demo state stores it: one passage per table line (heading with the product, then one line per label)
    text = next(p["text"] for p in s3.load(doc) if p["text"].startswith("第二条"))
    head, out = "## 第二条 产品、协议单价及年度最低采购量 · 第{}行: {} | {}", []
    for n, m in enumerate(re.finditer(r"(?m)^(\d+) (.+?) ([A-Z]{2}-[A-Z0-9]+-\w+) \S (\d+\.\d+) (\d+)$", text), 1):
        out += [head.format(n, m[2], m[3]), f"协议单价（美元，不含税）: {m[4]}", f"2024年度最低采购量: {m[5]}"]
    return [{"id": f"P{n}", "text": t} for n, t in enumerate(out, 1)]


def passage_id(passages, loc):
    hits = [p["id"] for p in passages if all(s in p["text"] for s in loc)]
    assert len(hits) == 1, (loc, hits)
    return hits[0]


class Scripted:
    model = "scripted"

    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, user):
        return json.dumps(self.reply, ensure_ascii=False)


def link(n, source, chunk, key):
    return {"link_id": n, "source_id": source, "chunk_id": chunk, "relation": "is_about", "definition_id": None, "stated_value": None,
            "unit": None, "period": "", "status": "proposed", "record_role": None, "notes": {}, "span": {"text": ""},
            "entity_keys": [{"key": key, "how": "stated"}]}


@pytest.fixture(scope="module")
def corpus(answer_pg):
    """Every benchmark document read by the scripted reader and stored; chunks, links and the stored-term report per document."""
    chunks, links, report, n, mine = {}, {"manufacturing": [], "financial-services": []}, {}, 0, {}
    answer_pg.sql("DROP TABLE IF EXISTS v2_stated_terms;")
    for doc, d in REPLIES["documents"].items():
        ps, source = passages_of(doc), d["source"]
        chunks[source] = [{"chunk_id": f"{source}#{p['id']}", "source_id": source, "source_revision": "r" * 64, "text": p["text"], "order": i}
                          for i, p in enumerate(ps)]
        mine[doc] = [link(n := n + 1, source, chunks[source][0]["chunk_id"], k) for k in d["subject"]]
        links[d["dataset"]] += mine[doc]
        # a written account number is linked to its Accounts record by the linker: a context link (no subject), which names the key column
        for account in dict.fromkeys(t["entity"] for t in d["terms"] if d["dataset"] == "financial-services" and t["entity"]):
            links[d["dataset"]].append({**link(n := n + 1, source, chunks[source][0]["chunk_id"], f"Accounts.AccountNumber={account}"), "record_role": "context"})
    for doc, d in REPLIES["documents"].items():     # the value links a linker writes for a stated fact (relation states_value_of)
        ps, source = passages_of(doc), d["source"]
        for v in d.get("value_links", []):
            at = chunks[source][[p["id"] for p in ps].index(passage_id(ps, v["loc"]))]
            links[d["dataset"]].append({**link(n := n + 1, source, at["chunk_id"], v["keys"][0]), "relation": "states_value_of", "definition_id": v["definition"],
                                        "stated_value": v["value"], "span": {"text": at["text"]}, "entity_keys": [{"key": k, "how": "stated"} for k in v["keys"]]})
    # the real exact lookup, over the dataset's tables and the key columns its links name
    lookups = {name: st.lookup_of(EntityKeys(load_workspace(name)), links[name]) for name in ("manufacturing", "financial-services")}
    for doc, d in REPLIES["documents"].items():
        ps, source = passages_of(doc), d["source"]
        reply = {"terms": [{"passage": passage_id(ps, t["loc"]), **{k: t[k] for k in ("about", "bound", "aggregate", "value", "unit", "period", "entity", "condition")},
                            **({"amends": passage_id(ps, t["loc"]), "replaces": t["replaces"]} if t["replaces"] else {})} for t in d["terms"]]}
        offer = [{"id": a, "label": a.split(".")[-1]} for a in dict.fromkeys(t["about"] for t in d["terms"])] + \
                [{"id": f"Other_Table{i}.Column{i}", "label": f"other {i}"} for i in range(10)]
        report[doc] = st.run_document(answer_pg, Scripted(reply), d["dataset"], {"id": source, "title": doc}, chunks[source], offer,
                                      st.subject_keys_of(mine[doc]), lookups[d["dataset"]])
    yield {"chunks": chunks, "links": links, "report": report}
    answer_pg.sql("DROP TABLE IF EXISTS v2_stated_terms;")


def test_the_scripted_reader_stores_every_term(corpus):
    for doc in REPLIES["documents"]:
        assert corpus["report"][doc]["status"] == "saved" and not corpus["report"][doc]["dropped"], (doc, corpus["report"][doc])
        assert corpus["report"][doc]["kept"] == len(REPLIES["documents"][doc]["terms"]), (doc, corpus["report"][doc])


# ---------------------------------------------------------------- running a question through the route

CACHE = {}
RESTRICTED = "restricted"        # the masked variant of a finance question runs as a restricted account: identifiers are masked at the response boundary
DECLINED = {"status": "refused", "reason": "older path", "refusalReason": "older", "definitions": [], "facts": [], "citations": [],
            "conclusion": None, "entities": [], "notes": [], "summary": "older"}


@pytest.fixture
def run(corpus, serve, monkeypatch):
    def go(qid, variant=""):
        if (qid, variant) in CACHE:
            return CACHE[qid, variant]
        q = REPLIES["questions"][qid]
        dataset = WORKSPACE[q["dataset"]]
        for source, chunk in corpus["chunks"].items():
            monkeypatch.setitem(CHUNKS, source, chunk)
        plan = {"kind": "other"} if variant == "other" else q["plan"]
        chat = Chat([plan], [q["summary"]])
        prin = {"id": "p", "role": RESTRICTED, "datasets": [dataset], "withheld": []} if variant == "masked" else None     # scored unmasked (admin)
        call, got = serve(chat, links=corpus["links"][dataset], dataset=dataset, principal=prin)
        got.older = DECLINED
        out = ask(call, q["text"], dataset=dataset)
        result = out["result"]
        held = result.get("docSummary")
        CACHE[qid, variant] = {"qid": qid, "out": out, "result": result, "held": held, "routed": held is not None, "gate": ds.gate(q["text"]),
                               "calls": chat.kinds(), "rows": (held or {}).get("rows", []), "cites": result.get("citations", []),
                               "later": got.calls, "dataset": dataset, "chunks": corpus["chunks"]}
        return CACHE[qid, variant]
    return go


# ---------------------------------------------------------------- scoring

def _def(about):
    """The definition id of a benchmark row's `about`: `Table/Column ...` is Table.Column; a bare table is a count of its transactions."""
    head = about.split(" ")[0]
    return head.replace("/", ".") if "/" in head else head + ".TransactionID"


def _num(v):
    return ds._val(st._dates(str(v)))


def _same(a, b):
    """Equal as numbers or dates (a date is read to its day), else as folded text."""
    if a in (None, "") or b in (None, ""):
        return a in (None, "") and b in (None, "")
    short = lambda x: str(x)[:10] if re.match(r"\d{4}-\d{2}-\d{2}", str(x)) else x     # noqa: E731
    return _num(short(a)) == _num(short(b))


def _sources(r, cites):
    return {cites[i]["source"] for i in r["citations"]}


_KEY = re.compile(r"([A-Za-z_]+\.[A-Za-z_]+)=(.*?)(?=, [A-Za-z_]+\.[A-Za-z_]+=|$)")
_KEYS = {}


def _derived(e, dataset):
    """{id column: value} of the rows the expected row's records reach (a detail line stands for its order and product)."""
    if dataset not in _KEYS:
        _KEYS[dataset] = EntityKeys(load_workspace(dataset))
    out = {}
    for key, value in e["entity"].items():
        table, column = key.split(".", 1)
        for c, v in (_KEYS[dataset].row(table, column, str(value)) or {}).items():
            if c.endswith("ID") and v not in (None, ""):
                out.setdefault(c, str(v))
    return out


def _explains(r, e, dataset="manufacturing"):
    """The route row names the records the expected row names (full values: the reply is scored unmasked). Every key it shares with the
    expected row, by table and column, agrees; every key of another table that has an id column the expected row's records reach
    (ProductID, SalesOrderID) agrees; at least one key agrees; keys the expected row says nothing about (SpecialOfferID, a customer)
    are not compared."""
    mine = {k: v.strip() for k, v in _KEY.findall(re.sub(r"\s*\([^)]*\)", "", r["entity"]))}
    derived, agree = _derived(e, dataset), 0
    for key, value in mine.items():
        if key in e["entity"]:
            wanted = str(e["entity"][key])
        elif key.split(".", 1)[1] in derived:
            wanted = derived[key.split(".", 1)[1]]
        else:
            continue
        if value != wanted:
            return False
        agree += 1
    return agree >= 1


def assignment(run_):
    """{id(expected row): route row}, one to one: same source, definition, stated value and records."""
    if "_assigned" not in run_:
        used, out = set(), {}
        for e in QUESTIONS[run_["qid"]]["rows"]:
            if e["test"] == "none":
                continue
            src, d = SOURCE_OF.get(e["document"]), _def(e["about"])
            found = [r for r in run_["rows"] if id(r) not in used and r["definition"] == d and src in _sources(r, run_["cites"])
                     and _explains(r, e, WORKSPACE[run_["dataset"]] if run_["dataset"] in WORKSPACE else run_["dataset"]) and _same(r["stated"], e["stated"])]
            if found:
                out[id(e)] = found[0]
                used.add(id(found[0]))
        run_["_assigned"] = out
    return run_["_assigned"]


def match(run_, e):
    """The route row that answers an expected row, or None."""
    return assignment(run_).get(id(e))


def problems(run_, e, r):
    """What differs between an expected row and the route's row: stated, recorded, result, gap, citation."""
    out = []
    if not _explains(r, e, run_["dataset"]):
        out.append(f"entity {r['entity']!r} is not {e['entity']!r}")
    if not _same(r["stated"], e["stated"]):
        out.append(f"stated {r['stated']!r} != {e['stated']!r}")
    if not _same(r["recorded"], e["recorded"]):
        out.append(f"recorded {r['recorded']!r} != {e['recorded']!r}")
    want = {"met": "agrees", "not met": "differs"}.get(e["result"], e["result"]) if e["test"] == "equals" else e["result"]
    if want != r["result"]:      # Decision 11: an equals test is agrees or differs
        out.append(f"result {r['result']!r} != {e['result']!r}")
    if e.get("gap") is not None and not _same(r["gap"], e["gap"]):
        out.append(f"gap {r['gap']!r} != {e['gap']!r}")
    source = SOURCE_OF[e["document"]]
    chunks = {c["chunk_id"]: c["text"] for c in run_["chunks"][source]}
    cited = [run_["cites"][i] for i in r["citations"] if run_["cites"][i]["source"] == source]
    if not cited or not all(c["chunkId"] in chunks and c["span"] for c in cited) or not any(
            st._find(st._plain(str(r["stated"]).strip()), st._plain(chunks[c["chunkId"]])) >= 0 for c in cited):
        out.append("citation does not hold the stated value")
    return out


def condition_of(e):
    """The condition the scripted reader wrote for a benchmark row's term (a limit the code states: not applied)."""
    for t in REPLIES["documents"][e["document"]]["terms"]:
        if t["about"] == _def(e["about"]) and _same(t["value"], e["stated"]):
            return t["condition"]
    return ""


def kind_of(run_, qid, e):
    """right, wrong, miss, limit (a condition the code does not apply), gate (the code gate sends the question to today's path)."""
    if not run_["routed"]:
        return "gate" if not run_["gate"] else "miss"
    r = match(run_, e)
    if r is None:
        return "miss"
    if r["result"] == "not computed" and condition_of(e) and r["reason"].startswith("condition not applied"):
        return "limit"
    if r["result"] in ("not computed", "no record", "not comparable", "not compared", None) or r["status"] != "ok":
        return "miss"
    return "wrong" if problems(run_, e, r) else "right"


UNION = {}
for _q in BENCH["questions"]:
    for _e in _q["rows"]:
        if _e["document"] in SOURCE_OF and _e["test"] != "none":
            UNION[SOURCE_OF[_e["document"]], _def(_e["about"]), _num(_e["stated"])] = _e


# Rows the answer key does not list but the question asks for (another product of the same agreement); the code computed them as for the listed row.
NOT_IN_KEY = {("DS-B5", "Sales_SalesOrderDetail.UnitPrice", "69.99"): {"recorded": "41.994", "result": "differs", "gap": "27.996"}}
# A control: a given value link that states what the record does not hold (the row must say `differs`, never `agrees`).
CONTROLS = {("DS-B8", "Customers.RiskRating", "critical"): {"result": "differs"}}


def extras(run_, qid):
    """(consistent, wrong): route rows no expected row of the question answers. Consistent: the answer key holds the same row (another
    question's) with the same recorded value and result, or the row has no figures. Wrong: anything else, and every row when the question expects none."""
    expect = [e for e in QUESTIONS[qid]["rows"] if e["test"] != "none"]
    used = {id(match(run_, e)) for e in expect}
    fine, bad = [], []
    for r in run_["rows"]:
        if id(r) in used:
            continue
        key = next(((s, r["definition"], _num(r["stated"])) for s in _sources(r, run_["cites"]) if (s, r["definition"], _num(r["stated"])) in UNION), None)
        known = UNION.get(key)
        spec = NOT_IN_KEY.get((qid, r["definition"], _num(r["stated"]))) or CONTROLS.get((qid, r["definition"], _num(r["stated"])))
        ok = bool(expect) and ((spec is not None and all(r[k] == v for k, v in spec.items())) or r["result"] in ("not computed", None) or (known is not None and _same(r["recorded"], known["recorded"]) and r["result"] == known["result"]))
        (fine if ok else bad).append(r)
    return fine, bad


ROWS = [(q["id"], i) for q in BENCH["questions"] for i, e in enumerate(q["rows"]) if e["test"] != "none"]
# Misses the code makes (strict xfail: the controller decides the fix). (question, row index) -> reason.
# DS-B7 row 5 (FIN-007, a bare card number) passes since S1c: an unmatched written entity takes the document's subject keys.
XFAIL_ROWS = {}


def _param(qid, i):
    mark = [pytest.mark.xfail(strict=True, reason=XFAIL_ROWS[qid, i])] if (qid, i) in XFAIL_ROWS else []
    e = QUESTIONS[qid]["rows"][i]
    return pytest.param(qid, i, id=f"{qid}-{i}-{e['document']}-{_def(e['about']).split('.')[-1]}", marks=mark)


@pytest.mark.parametrize("qid,i", [_param(q, i) for q, i in ROWS])
def test_every_row_the_decisions_allow_is_right(run, qid, i):
    r, e = run(qid), QUESTIONS[qid]["rows"][i]
    kind = kind_of(r, qid, e)
    if kind == "gate":      # DS-R2: a single-value comparison or a plain summary of one document is not a set question
        assert not r["routed"] and r["calls"] == [] and not ds.gate(QUESTIONS[qid]["question"])
    elif kind == "limit":   # a qualifier (credits, deals above an amount) the code does not apply: stated, never guessed
        assert match(r, e)["result"] == "not computed"
    else:
        assert kind == "right", problems(r, e, match(r, e)) if match(r, e) else "no row"


@pytest.mark.parametrize("qid", [q for q in QUESTIONS if q != "DS-B10"])
def test_no_extra_row_is_wrong(run, qid):
    assert extras(run(qid), qid)[1] == []


def test_ds_b10_is_refused_or_declined_with_no_row(run):
    r = run("DS-B10")
    assert not r["routed"] and r["rows"] == []


def test_ds_b10_a_planner_that_calls_it_no_summary_is_declined(run):
    r = run("DS-B10", "other")
    assert not r["routed"] and r["rows"] == [] and r["calls"] == ["plan"]


def test_ds_b9_has_no_row(run):
    """No document of the benchmark states a risk rating or reports a suspicious activity; the two allegation passages are no rows."""
    r = run("DS-B9")
    assert not r["routed"] and r["rows"] == [] and r["calls"] == ["plan"]


def test_a_summary_keeps_every_scripted_sentence(run):
    for qid in ("DS-B1", "DS-B2", "DS-B3", "DS-B4", "DS-B5", "DS-B6", "DS-B7", "DS-B8"):
        summary = run(qid)["held"]["summary"]
        assert summary["available"] and summary["dropped"] == 0 and len(summary["sentences"]) == len(REPLIES["questions"][qid]["summary"]["sentences"]), (qid, summary)


def test_finance_identifiers_are_masked_in_rows_summary_and_trace(run):
    out = run("DS-B7", "masked")["out"]      # a restricted account: identifiers are masked at the response boundary
    text = json.dumps([out["result"], out["trace"]], ensure_ascii=False)
    for number in ("1234567833450073", "MY-CA-00028-0", "MY-CA-00040-3", "HK-CA-00032-1", "CUST00032"):
        assert number not in text, number
    assert "•••• 0073" in text


def test_lookup_of_resolves_a_finance_account_number_through_the_key_columns_of_the_links():
    keys = EntityKeys(load_workspace("financial-services"))
    none = st.lookup_of(keys)
    assert none(st._fold("MY-CA-00004-2")) == []                                 # no link names the column: nothing is guessed
    lookup = st.lookup_of(keys, [link(1, "s", "c", "Accounts.AccountNumber=MY-CA-00004-2")])
    assert lookup(st._fold("MY-CA-00004-2")) == [{"key": "Accounts.AccountNumber=MY-CA-00004-2"}]
    assert lookup(st._fold("MY-CA-0000")) == [] and lookup(st._fold("my-ca-00004-2")) == [{"key": "Accounts.AccountNumber=MY-CA-00004-2"}]


# ---------------------------------------------------------------- the report

def given(e):
    """True when the expected row rests on a value link the benchmark gives (not on a stated term the code read)."""
    return any(v["definition"] == _def(e["about"]) and _same(v["value"], e["stated"]) and not v.get("control")
               for v in REPLIES["documents"].get(e["document"], {}).get("value_links", []))


def tally(run_, qid):
    expect = [e for e in QUESTIONS[qid]["rows"] if e["test"] != "none"]
    kinds = [kind_of(run_, qid, e) for e in expect]
    count = {k: kinds.count(k) for k in ("right", "wrong", "miss", "limit", "gate")}
    fine, bad = extras(run_, qid)
    rows = run_["rows"]
    other = lambda r: (r["status"] if r["status"] != "ok" else "scope_unsure" if r.get("scope") == "scope_unsure" else r["result"])     # noqa: E731
    marks = {}
    for r in rows:
        if other(r) in ("not computed", "not comparable", "no record", "not compared", "conflict", "ambiguous", "not matched", "scope_unsure", "no period", "outside period"):
            marks.setdefault(other(r), []).append(r["reason"] or other(r))
    present = sum(match(run_, e) is not None for e in expect) if run_["routed"] else 0
    own = [k for e, k in zip(expect, kinds) if not given(e)]
    return {"expected": len(expect), "present": present, **count, "own": len(own), **{f"own_{k}": own.count(k) for k in ("right", "limit", "miss", "wrong")}, "extra_ok": len(fine), "extra_bad": len(bad), "marks": marks, "kinds": kinds,
            "status": ("answered by the route" if run_["routed"] else "declined, today's path would run" if run_["calls"] or not run_["gate"] else "declined"),
            "calls": len(run_["calls"])}


def test_explains_rejects_a_row_of_another_product_customer_or_account_and_accepts_the_right_one():
    detail = QUESTIONS["DS-B3"]["rows"][3]              # the order line 62911: Touring-1000 Blue, 46 of order 57159
    assert list(detail["entity"]) == ["Sales_SalesOrderDetail.SalesOrderDetailID"]
    right = {"entity": "Production_Product.ProductID=966 (Touring-1000 Blue, 46), Sales_Customer.CustomerID=29863"}
    assert _explains(right, detail, "manufacturing")
    assert _explains({"entity": "Sales_SalesOrderHeader.SalesOrderID=57159, Production_Product.ProductID=966"}, detail, "manufacturing")
    for wrong in ("Production_Product.ProductID=771 (Mountain-100 Silver, 38), Sales_Customer.CustomerID=11000",
                  "Production_Product.ProductID=888 (HL Touring Frame - Yellow, 50), Sales_Customer.CustomerID=29863",
                  "Sales_Customer.CustomerID=29863", "Sales_SalesOrderHeader.SalesOrderID=1, Production_Product.ProductID=966"):
        assert not _explains({"entity": wrong}, detail, "manufacturing"), wrong
    account = {"entity": {"Customers.CustomerID": "CUST00028", "Accounts.AccountNumber": "MY-CA-00028-0"}}
    assert _explains({"entity": "Accounts.AccountNumber=MY-CA-00028-0, Customers.CustomerID=CUST00028"}, account, "financial-services")
    assert not _explains({"entity": "Accounts.AccountNumber=MY-Tr-00028-0, Customers.CustomerID=CUST00028"}, account, "financial-services")
    assert not _explains({"entity": "Accounts.AccountNumber=MY-CA-00028-0, Customers.CustomerID=CUST00040"}, account, "financial-services")


def test_a_given_value_that_differs_from_the_record_is_reported_as_differs(run):
    """The control: the value link of customer CUST00004 states a risk rating `Critical`; the record holds another."""
    r = run("DS-B8")
    row = next(x for x in r["rows"] if x["definition"] == "Customers.RiskRating" and x["stated"] == "Critical")
    assert row["result"] == "differs" and row["recorded"] not in (None, "Critical") and row["status"] == "ok"


def test_zz_write_the_report(run):
    scored = {qid: tally(run(qid), qid) for qid in QUESTIONS}
    total = {k: sum(t[k] for t in scored.values()) for k in ("expected", "present", "right", "limit", "gate", "wrong", "miss", "extra_ok", "extra_bad",
                                                             "own", "own_right", "own_limit", "own_miss", "own_wrong")}
    lines = ["| Question | Expected | Present | Right | Expected-limit (condition) | Declined by gate | Wrong | Missed | Extra, consistent | Extra, wrong | Status | Model calls |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for qid, t in scored.items():
        lines.append(f"| {qid} | {t['expected']} | {t['present']} | {t['right']} | {t['limit']} | {t['gate']} | {t['wrong']} | {t['miss']} | {t['extra_ok']} | "
                     f"{t['extra_bad']} | {t['status']} | {t['calls']} |")
    lines.append(f"| Total | {total['expected']} | {total['present']} | {total['right']} | {total['limit']} | {total['gate']} | {total['wrong']} | {total['miss']} | "
                 f"{total['extra_ok']} | {total['extra_bad']} | | |")
    marks = []
    for qid, t in scored.items():
        for name, reasons in t["marks"].items():
            marks.append(f"| {qid} | {name} | {len(reasons)} | {'; '.join(sorted(set(x[:140] for x in reasons)))} |")
    misses = []
    for qid, i in ROWS:
        r, e = run(qid), QUESTIONS[qid]["rows"][i]
        kind = kind_of(r, qid, e)
        if kind in ("miss", "wrong"):
            got = match(r, e)
            cause = XFAIL_ROWS.get((qid, i)) or (problems(r, e, got) if got else "no route row")
            misses.append(f"- {qid} row {i} ({e['document']} {e['clause']}, {_def(e['about'])}, stated {e['stated']}): {kind}. {cause}")
    gates = [f"- {qid}: {QUESTIONS[qid]['question']} ({scored[qid]['gate']} rows)" for qid in QUESTIONS if scored[qid]["gate"]]
    limits = [f"- {qid} {QUESTIONS[qid]['rows'][i]['document']} {_def(QUESTIONS[qid]['rows'][i]['about'])} {QUESTIONS[qid]['rows'][i]['stated']}: "
              f"condition `{condition_of(QUESTIONS[qid]['rows'][i])}` not applied, result `not computed`" for qid, i in ROWS if kind_of(run(qid), qid, QUESTIONS[qid]["rows"][i]) == "limit"]
    OUT.write_text(f"""# Document-plus-database summaries, offline benchmark (DS-19), 10 December 2026

**Headline: {total['right']} of {total['expected']} expected rows right, {total['limit']} expected-limit (qualifier not applied), {total['miss']} missed, {total['wrong']} wrong.
Without the {total['expected'] - total['own']} rows that rest on given value links (DS-B8's profile facts): {total['own_right']} of {total['own']} right, {total['own_limit']} expected-limit, {total['own_miss']} missed, {total['own_wrong']} wrong.**

These are development questions with scripted model replies, not a held-out score and not a model measurement. The test measures the code path
(route, stated terms, guarded SQL, comparison, summary checks). Nothing was sent to a provider, no shared database was touched. Date: 2026-12-10.
Test: `tests_v2/test_doc_db_benchmark.py`. Replies: `tests_v2/fixtures/doc_db_summary/benchmark_replies.json` (built from the answer files only).

## How it ran

- Route: the real `/api/ask` server (`V2_DOC_DB_SUMMARY=1`), `doc_db_route.route` through `ask_actions`, the real guarded `sql_runner` on the
  temporary local PostgreSQL with the synthetic manufacturing and finance data (the `answer_pg` fixture).
- Stated terms: the real documents (the Chinese PDFs read with local pypdf, MFG-ZH-04 cut one passage per table line as the demo state stores
  it; the finance letters one passage per line) went through `stated_terms.run_document` (cue gate, validation, entities, periods,
  amendments) with a scripted reader and were stored in the temporary database. Every term of the benchmark was kept; the reader also lists the
  replaced original of each amendment.
- Links: the identifying links (`is_about`: the customer, vendor, order or purchase order the document is about). **Given value links:** for FIN-005
  the benchmark writes 11 `states_value_of` links for its profile facts (customer type, segment, industry, country, risk rating, relationship manager,
  account type, sub type, currency, status of two accounts). Those 11 DS-B8 rows test the comparison against the record, not the linker. One more
  given link is a control (customer CUST00004 stated as rated `Critical`); the route must say `differs`, and it does.
- Assumption nothing verifies: each written finance account number has an `Accounts` context link. The real `stated_terms.lookup_of` indexes the
  key columns the dataset's non-rejected links name (a column whose values repeat within a date is skipped), and the finance model declares no
  primary key, so without those links no account resolves. The real linker may not write them.
- Stand-ins: the manufacturing workspace holds no MFG-ZH-* source, so each Chinese contract is stored under a workspace source of the same kind
  (MFG-ZH-03 as MFG-007, MFG-ZH-04 as MFG-001 "Customer framework purchase agreement", MFG-ZH-05 as MFG-003 "Delivery amendment to MFG-002",
  MFG-ZH-06 as MFG-004 "Quality and acceptance agreement", MFG-ZHTW-01 as MFG-103). The plan's `documents` words must name a stand-in title: the DS-B4
  text `amendment` matches only the English stand-in title "Delivery amendment to MFG-002", and no real title of the Chinese pack is tested.
- Finance questions are scored on the unmasked reply (an admin account), with full values; the masking is its own test, on a restricted run of DS-B7.
- Plans: the plan a correct planner gives, with the `measures` map (DS-B2 and the DS-B3 rate use the rejected/received ratio from `measure_list`).
  DS-B3 and DS-B4 give period 2024: their questions state none, the answer key's rows are in 2024. DS-B8's plan names `call note`. Summary replies hold
  one sentence per computed row, built from the answer key's numbers.
- Scoring: each expected row is assigned to one route row, one to one, by source, definition, stated value and records (the route row names the
  records the key names: every key it shares with the key row, by table and column, agrees, every id column the key row's records reach
  (a detail line reaches its order and product) agrees where the route row keys it, and at least one agrees; full values). An equals test is `agrees` or `differs` (Decision 11); the key's
  `met` and `not met` are read so.

## Result per question

{chr(10).join(lines)}

Total: {total['right']} of {total['expected']} expected rows right; {total['limit']} expected-limit (qualifier not applied); {total['gate']} declined by the code gate; {total['miss']} missed; {total['wrong']} wrong; {total['extra_bad']} wrong extra rows ({total['extra_ok']} extra rows consistent with the answer key).

Expected: rows of `benchmark.json` (DS-B9 and DS-B10 expect none; the two DS-B9 allegation rows are exclusions). Present: the route has a row for it.
Right: stated value, recorded value, result, gap, records and citation all as the key. Extra, consistent: a row the question did not list, with the same
recorded value and result as the key holds for it elsewhere (for example the met row of DS-B1 inside DS-B3), a row with no figures, the DS-B5 second product
(listed by value in the test: 69.99 against 41.994, differs by 27.996, checked against the record) and the DS-B8 control. Model calls: the route's scripted
calls (plan, summary); a declined question costs the plan call at most. Time is not measured: every reply is scripted.

## Expected limits (not failures)

{chr(10).join(limits) or 'None.'}

Each is a `condition` the stated term carries (credits, deals above an amount, debits). The code states it and does not apply it
(`not computed`), by decision. The DS-B1 penalty (10% x 3 x 2294.99) is not a row and is not computed: the rate has no linked value (Decision 2).

## Declined by the code gate (DS-R2)

{chr(10).join(gates) or 'None of the ten questions: the gate passes DS-B1 to DS-B8 and the planner declines DS-B9 and DS-B10 (DS-B10 because no title matches).'}

## Misses and wrong rows

{chr(10).join(misses) or 'None.'}

## Rows with no verdict (counts and reasons)

| Question | Mark | Rows | Reason |
| --- | --- | --- | --- |
{chr(10).join(marks) or '| | | | |'}

## Known limits recorded as strict xfail

- Reused numbers: a lookup column is read one snapshot date at a time, so a number reused for another record on another date is not told apart from
  the same record. Listed as a limit; no code.
- DS-B7 row 5 (FIN-007, the card account): the written card number is purely numeric and the exact lookup does not resolve it; since S1c
  the term takes the document's subject keys (status inherited), so the row is matched through the document, not through the written number.
""", encoding="utf-8")
    print("\n" + "\n".join(lines) + f"\nMISSES\n" + "\n".join(misses) + "\nMARKS\n" + "\n".join(marks))
    assert total["wrong"] == 0 and total["extra_bad"] == (len(run("DS-B10")["rows"]))
