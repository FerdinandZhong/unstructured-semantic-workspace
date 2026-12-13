"""ST-12 (offline): does the CODE of the stated-terms step keep every benchmark term when the model answers correctly?

Not a recall measurement. The chat is scripted: the reply is what a perfect reader would write for each benchmark row
(tests_v2/fixtures/doc_db_summary/benchmark.json, DS-B1..DS-B8). Text: the Chinese contracts are read with local pypdf from
demo_data/manufacturing/documents_zh/*.pdf; the finance letters from demo_data/finance/documents/markdown/*.md.
Passages: contracts are cut by numbered clause (chunk_index._numbered_clauses, same regex with 條 added, because the
real function only knows 条); finance letters one passage per line (each numbered item is its own passage in the
chunker). The fake lookup maps a written entity to the row's keys, so the entity check covers the plumbing, not the
real lookup. Writes docs/progress/2026-12-10-stated-terms-offline.md.
"""
import functools
import json
import re
from pathlib import Path

import pytest

from semantic_pipeline_v2 import stated_terms as st

ROOT = Path(__file__).resolve().parent.parent
ZH = ROOT / "demo_data/manufacturing/documents_zh"
FIN = ROOT / "demo_data/finance/documents/markdown"
OUT = ROOT / "docs/progress/2026-12-10-stated-terms-offline.md"
BENCH = json.loads((ROOT / "tests_v2/fixtures/doc_db_summary/benchmark.json").read_text(encoding="utf-8"))

ZH_DOCS = ["MFG-ZH-01", "MFG-ZH-02", "MFG-ZH-03", "MFG-ZH-04", "MFG-ZH-05", "MFG-ZH-06", "MFG-ZHTW-01"]
FIN_DOCS = [f"FIN-{n:03d}" for n in range(1, 13)]
RANGE = "4 November 2026 to 6 November 2026"
FIN_RANGE = {"from": "2026-11-04", "to": "2026-11-06"}
Y2024 = {"from": "2024-01-01", "to": "2024-12-31"}
OCT24 = {"from": "2024-10-01", "to": "2024-10-31"}
_CLAUSE = re.compile(r"(?m)^(?=第[一二三四五六七八九十百零\d]+[条條])")


# ---------------------------------------------------------------- documents and passages

@functools.cache
def load(doc):
    if doc.startswith("FIN"):
        text = (FIN / f"{doc}.md").read_text(encoding="utf-8")
        return [{"id": f"P{n}", "text": ln.strip()} for n, ln in enumerate((x for x in text.split("\n") if x.strip()), 1)]
    from pypdf import PdfReader
    text = "\n".join(p.extract_text() for p in PdfReader(ZH / f"{doc}.pdf").pages)
    from semantic_pipeline_v2 import chunk_index
    parts = chunk_index._numbered_clauses(text)
    parts = [u["text"] for u in parts] if parts else [p.strip() for p in _CLAUSE.split(text) if p.strip()]
    return [{"id": f"P{n}", "text": t} for n, t in enumerate(parts, 1)]


def passage_of(doc, loc):
    hits = [p["id"] for p in load(doc) if all(p["text"].startswith(s[1:]) if s[0] == "^" else s in p["text"] for s in loc)]
    assert len(hits) == 1, (doc, loc, hits)
    return hits[0]


# ---------------------------------------------------------------- the benchmark terms (one record per term)
# q: benchmark questions that hold the row. loc: substrings that pick the passage. ent: entity as written in the document.
# key: what the fake lookup returns for it (the row's entity keys). period: as written in the passage ("" when it is not
# written there). want: the parsed period a perfect run gives (None when the passage states none).

def _ent(row):
    return "; ".join(f"{k}={v}" for k, v in row["entity"].items())


def T(tid, q, doc, loc, about, bound, agg, value, unit, ent, key, period="", want=None, replaces=None, row=True):
    return dict(id=tid, q=q, doc=doc, loc=loc, about=about, bound=bound, agg=agg, value=value, unit=unit, ent=ent,
                key=key, period=period, want=want, replaces=replaces, row=row)


OQ, UP, DD, LT, ST = ("Sales_SalesOrderDetail.OrderQty", "Sales_SalesOrderDetail.UnitPrice", "Sales_SalesOrderHeader.DueDate",
                      "Sales_SalesOrderDetail.LineTotal", "Sales_SalesOrderHeader.SubTotal")
FEF = "Efficient Cycling"
TERMS = [
    T("B1-782", ["DS-B1", "DS-B3"], "MFG-ZH-04", ("^第二条",), OQ, "at_least", "sum", "8", "units", "First Department Stores",
      "Sales_Customer.CustomerID=29683", "2024年度", Y2024),
    T("B1-867", ["DS-B1"], "MFG-ZH-04", ("^第二条",), OQ, "at_least", "sum", "10", "units", "First Department Stores",
      "Sales_Customer.CustomerID=29683", "2024年度", Y2024),
    T("B2", ["DS-B2", "DS-B3"], "MFG-ZH-06", ("不合格率", "2.00%"), "Purchasing_PurchaseOrderDetail.RejectedQty", "at_most", "ratio",
      "2.00", "%", "Vista Road Bikes", "Purchasing_Vendor.BusinessEntityID=1538"),
    T("B3-days", ["DS-B3"], "MFG-ZH-03", ("第四条", "不超过3日"), "Production_Product.DaysToManufacture", "at_most", "none", "3", "days",
      "Road-650 Red, 44", "Production_Product.ProductID=762"),
    T("B4-due", ["DS-B3", "DS-B4"], "MFG-ZH-05", ("交货期限变更",), DD, "equals", "none", "2024年10月25日", "date", FEF,
      "Sales_Customer.CustomerID=29863", "2024年10月", OCT24, replaces="2024年10月11日"),
    T("B4-qty", ["DS-B3", "DS-B4"], "MFG-ZH-05", ("数量变更",), OQ, "equals", "none", "3", "units", FEF,
      "Sales_Customer.CustomerID=29863", replaces="2"),
    T("B3-total", ["DS-B3"], "MFG-ZH-05", ("数量变更",), LT, "equals", "none", "4291.326", "USD", FEF,
      "Sales_Customer.CustomerID=29863", replaces="2860.884"),
    T("B4-sub", ["DS-B3", "DS-B4"], "MFG-ZH-05", ("合同总额变更",), ST, "equals", "none", "7303.056", "USD", FEF,
      "Sales_Customer.CustomerID=29863", replaces="5872.614"),
    T("B5", ["DS-B5"], "MFG-ZH-04", ("^第二条",), UP, "equals", "none", "2294.99", "USD", "First Department Stores",
      "Sales_Customer.CustomerID=29683"),
]
for n, (about, val, unit) in enumerate([("Purchasing_PurchaseOrderHeader.SubTotal", "46383.00", "USD"),
                                         ("Purchasing_PurchaseOrderHeader.TaxAmt", "3710.64", "USD"),
                                         ("Purchasing_PurchaseOrderHeader.Freight", "927.66", "USD"),
                                         ("Purchasing_PurchaseOrderHeader.TotalDue", "51021.30", "USD")]):
    TERMS.append(T(f"B6-{n}", ["DS-B6"], "MFG-ZHTW-01", ("第二條", val), about, "equals", "none", val, unit, "Integrated Sport Products",
                   "Purchasing_PurchaseOrderHeader.PurchaseOrderID=4004"))


def fin(tid, q, doc, acct, tail, about, bound, agg, value, unit, key, replaces=None, row=True, loc=()):
    return T(tid, q, doc, (acct, *tail, *loc), about, bound, agg, value, unit, acct, key, RANGE, FIN_RANGE, replaces, row)


TERMS += [
    fin("B7-002", ["DS-B7"], "FIN-002", "MY-CA-00004-2", ("45,000",), "CASA_Txn.Amount", "at_least", "sum", "45,000", "USD",
        "Customers.CustomerID=CUST00004; Accounts.AccountNumber=MY-CA-00004-2", replaces="40,000"),
    fin("B7-003", ["DS-B7"], "FIN-003", "MY-CA-00028-0", ("no more than 5",), "CASA_Txn.TransactionID", "at_most", "count", "5", "transactions",
        "Customers.CustomerID=CUST00028; Accounts.AccountNumber=MY-CA-00028-0"),
    fin("B7-004", ["DS-B7"], "FIN-004", "MY-Tr-00028-3", ("more than 2",), "Treasury_FX_Txn.TransactionID", "at_most", "count", "2",
        "transactions above USD 40,000", "Customers.CustomerID=CUST00028; Accounts.AccountNumber=MY-Tr-00028-3"),
    fin("B7-005c", ["DS-B7", "DS-B8"], "FIN-005", "HK-CA-00032-1", ("at least 8",), "CASA_Txn.TransactionID", "at_least", "count", "8",
        "credit transactions", "Customers.CustomerID=CUST00032; Accounts.AccountNumber=HK-CA-00032-1"),
    fin("B7-006", ["DS-B7"], "FIN-006", "SG-CA-00048-2", ("at least 4",), "CASA_Txn.TransactionID", "at_least", "count", "4",
        "credit transactions", "Customers.CustomerID=CUST00048; Accounts.AccountNumber=SG-CA-00048-2"),
    fin("B7-007", ["DS-B7"], "FIN-007", "1234567833450073", ("at least 2",), "CreditCard_Txn.TransactionID", "at_least", "count", "2",
        "transactions", "Customers.CustomerID=CUST00032; Accounts.AccountNumber=•••• 0073"),
    fin("B7-008", ["DS-B7"], "FIN-008", "MY-CA-00040-3", ("no more than 4",), "CASA_Txn.TransactionID", "at_most", "count", "4", "transactions",
        "Customers.CustomerID=CUST00040; Accounts.AccountNumber=MY-CA-00040-3"),
    fin("B7-009", ["DS-B7"], "FIN-009", "SG-Tr-00024-1", ("more than 2",), "Treasury_LC_Txn.TransactionID", "at_most", "count", "2",
        "transactions above SGD 40,000", "Customers.CustomerID=CUST00024; Accounts.AccountNumber=SG-Tr-00024-1"),
    fin("B7-012", ["DS-B7"], "FIN-012", "MY-Lo-00040-2", ("at least EUR 60,000",), "Loan_Txn.Amount", "at_least", "sum", "60,000", "EUR",
        "Customers.CustomerID=CUST00040; Accounts.AccountNumber=MY-Lo-00040-2"),
    fin("B8-005s", ["DS-B8"], "FIN-005", "HK-CA-00032-1", ("at least HKD 60,000",), "CASA_Txn.Amount", "at_least", "sum", "60,000", "HKD",
        "Customers.CustomerID=CUST00032; Accounts.AccountNumber=HK-CA-00032-1"),
]
# the replaced values of an amendment are terms too (a perfect reader lists them); not benchmark rows
OLD = {"B4-due": ("2024年10月11日", "2024年10月"), "B4-qty": ("2", ""), "B3-total": ("2860.884", ""), "B4-sub": ("5872.614", ""),
       "B7-002": ("40,000", RANGE)}
for t in list(TERMS):
    if t["id"] in OLD:
        v, p = OLD[t["id"]]
        TERMS.append({**t, "id": t["id"] + "-old", "q": [], "value": v, "replaces": None, "row": False, "period": p,
                      "want": t["want"] if p else None})
BY_ID = {t["id"]: t for t in TERMS}
QUESTIONS = ["DS-B1", "DS-B2", "DS-B3", "DS-B4", "DS-B5", "DS-B6", "DS-B7", "DS-B8"]


def check_benchmark_rows():
    """Every benchmark row of DS-B1..DS-B8 that is a document term is in TERMS; the other rows are listed with the reason."""
    counted, skipped = {q: 0 for q in QUESTIONS}, {q: [] for q in QUESTIONS}
    for t in TERMS:
        for q in t["q"]:
            counted[q] += 1
    for q in BENCH["questions"]:
        if q["id"] in counted:
            skipped[q["id"]] = [r["about"] + " = " + str(r["stated"]) for r in q["rows"] if r["test"] == "equals" and not re.search(r"\d", str(r["stated"]))
                                and r["document"].startswith("FIN")]
    return counted, skipped


# ---------------------------------------------------------------- the run

class Chat:
    def __init__(self, reply):
        self.reply, self.model = reply, "scripted"

    def complete(self, system, user):
        return json.dumps(self.reply)


def reply_for(terms):
    out = []
    for t in terms:
        o = {"passage": passage_of(t["doc"], t["loc"]), "about": t["about"], "bound": t["bound"], "aggregate": t["agg"], "value": t["value"],
             "unit": t["unit"], "period": t["period"], "entity": t["ent"]}
        if t["replaces"]:
            o.update(amends=o["passage"], replaces=t["replaces"])
        out.append(o)
    return {"terms": out}


def offer_of(terms):
    return [{"id": a, "label": a.split(".")[-1]} for a in dict.fromkeys(t["about"] for t in terms)] + \
           [{"id": f"Other_Table{n}.Column{n}", "label": f"other {n}"} for n in range(10)]


LOOKUP = {st._fold(t["ent"]): [{"key": t["key"]}] for t in TERMS}   # fake exact lookup: one hit per written entity


def lookup(name):
    return LOOKUP.get(name, [])


def match(out, t, pid):
    return next((k for k in out["terms"] if k["passage"] == pid and k["about"] == t["about"] and st._plain(k["value"]) == st._plain(t["value"])), None)


@functools.cache
def run_all():
    results, docs = {}, []
    for doc in ZH_DOCS + FIN_DOCS:
        passages = load(doc)
        cand = {c["id"] for c in st.candidates(passages)}
        docs.append((doc, len(passages), len(cand)))
        mine = [t for t in TERMS if t["doc"] == doc]
        if not mine:
            continue
        out = st.read_terms(Chat(reply_for(mine)), doc, passages, offer_of(mine))
        resolved = st.resolve_entities(out["terms"], {}, lookup)
        for t in mine:
            pid = passage_of(doc, t["loc"])
            r = dict(candidate=pid in cand, kept=False, right=False, why="")
            k = next((x for x in resolved if x["passage"] == pid and x["about"] == t["about"] and st._plain(x["value"]) == st._plain(t["value"])), None)
            if not r["candidate"]:
                r["why"] = "passage is not a candidate (cue gate)"
            elif k is None:
                # why: run the single term alone and read the drop reason
                one = st.read_terms(Chat(reply_for([t])), doc, passages, offer_of([t]))
                r["why"] = "dropped: " + (", ".join(one["dropped"]) or "no reason counted; error=%s" % one["error"])
            else:
                r["kept"], problems = True, []
                if k["status"] != "proposed":
                    problems.append(f"status {k['status']}")
                if k["bound"] != t["bound"] or k["aggregate"] != t["agg"]:
                    problems.append("bound/aggregate changed")
                if st._plain(k["value"]) != st._plain(t["value"]) or st._plain(st._plain(passages[int(pid[1:]) - 1]["text"]))[k["span"]["start"]:k["span"]["end"]] != st._plain(t["value"]):
                    problems.append("value span wrong")
                if t["period"]:
                    if k["period"] != t["period"]:
                        problems.append(f"period dropped ({k['period']!r})")
                    elif k["period_parsed"] != t["want"]:
                        problems.append(f"period_parsed {k['period_parsed']} != {t['want']}")
                if t["row"] and (k["entity_status"] != "resolved" or k["entity_keys"] != {t["key"].split(".", 1)[0]: {"key": t["key"]}}):
                    problems.append(f"entity {k['entity_status']} {k['entity_keys']} (written {k['entity']!r})")
                role = "earlier" if t["id"].endswith("-old") else "in_force"
                if k["record_role"] != role:
                    problems.append(f"record_role {k['record_role']}, want {role}")
                if t["replaces"]:
                    o = match(out, BY_ID[t["id"] + "-old"], pid)
                    if o is None or o["record_role"] != "earlier":
                        problems.append("original not marked earlier" + ("" if o else " (original term not kept)"))
                r["right"], r["why"] = not problems, "; ".join(problems)
            results[t["id"]] = r
    return results, docs


# ---------------------------------------------------------------- tests

ROWS = [t for t in TERMS if t["row"]]
# Known code misses go here once seen: term id -> reason (xfail strict; the controller decides the fix).
XFAIL = {}


@pytest.mark.parametrize("t", [pytest.param(t, id=t["id"], marks=pytest.mark.xfail(strict=True, reason=XFAIL[t["id"]]) if t["id"] in XFAIL else ())
                               for t in ROWS])
def test_row(t):
    r = run_all()[0][t["id"]]
    assert r["candidate"], r["why"]
    assert r["kept"], r["why"]
    assert r["right"], r["why"]


def test_due_date_without_wrap():
    """The same MFG-ZH-05 amendment with the PDF line break removed: both dates are kept and the original is `earlier`."""
    passages = [{"id": "P1", "text": p["text"].replace("月\n11日", "月11日")} for p in load("MFG-ZH-05") if "交货期限变更" in p["text"]]
    t, old = BY_ID["B4-due"], BY_ID["B4-due-old"]
    out = st.read_terms(Chat(reply_for_one(passages, [t, old])), "MFG-ZH-05", passages, offer_of([t]))
    assert {k["value"]: k["record_role"] for k in out["terms"]} == {"2024年10月25日": "in_force", "2024年10月11日": "earlier"}


def reply_for_one(passages, terms):
    return {"terms": [{"passage": "P1", "about": x["about"], "bound": "equals", "aggregate": "none", "value": x["value"], "unit": "date",
                       "period": x["period"], "entity": x["ent"], **({"amends": "P1", "replaces": x["replaces"]} if x["replaces"] else {})}
                      for x in terms]}


def test_rows_counted():
    counted, _ = check_benchmark_rows()
    expected = {"DS-B1": 2, "DS-B2": 1, "DS-B3": 7, "DS-B4": 3, "DS-B5": 1, "DS-B6": 4, "DS-B7": 9, "DS-B8": 2}
    assert counted == expected


def test_write_table():
    results, docs = run_all()
    lines = ["| Question | Rows expected | Candidate | Kept | Right |", "| --- | --- | --- | --- | --- |"]
    tot = [0, 0, 0, 0]
    for q in QUESTIONS:
        rows = [t for t in ROWS if q in t["q"]]
        c = [sum(results[t["id"]][k] for t in rows) for k in ("candidate", "kept", "right")]
        lines.append(f"| {q} | {len(rows)} | {c[0]} | {c[1]} | {c[2]} |")
    uniq = ROWS
    u = [len(uniq)] + [sum(results[t["id"]][k] for t in uniq) for k in ("candidate", "kept", "right")]
    lines.append(f"| Distinct terms (a term shared by two questions counts once) | {u[0]} | {u[1]} | {u[2]} | {u[3]} |")
    table = "\n".join(lines)
    misses = [f"- `{t['id']}` ({t['doc']}, {'/'.join(t['q'])}, value {t['value']}): {results[t['id']]['why']}"
              for t in ROWS if not results[t['id']]['right']]
    olds = [f"- `{t['id']}`: {results[t['id']]['why']}" for t in TERMS if not t["row"] and not results[t["id"]]["right"]]
    dtab = "\n".join(["| Document | Passages | Candidates |", "| --- | --- | --- |"] + [f"| {d} | {n} | {c} |" for d, n, c in docs])
    _, skipped = check_benchmark_rows()
    text = f"""# Stated terms, offline benchmark (ST-12), 10 December 2026

Code side only: the scripted chat answers as a perfect reader would. This is not a model-recall measurement.
Test: `tests_v2/test_stated_terms_benchmark.py`. Date: 2026-12-10.

Source: Chinese contracts from `demo_data/manufacturing/documents_zh/*.pdf` (local pypdf text, hard line wraps kept);
finance letters from `demo_data/finance/documents/markdown/*.md`. Splitter: contracts by numbered clause
(`chunk_index._numbered_clauses`, with a copy of its regex that also accepts 條 for MFG-ZHTW-01); finance letters one
passage per line. Offer: the `about` ids of the document plus 10 distractor ids. Entity lookup is a fake exact lookup
that returns the written party's key (the customer or vendor named in the text; the row's order and product ids are not in
the text), so the entity column checks the plumbing only.

Excluded from the rows: DS-B8 entity attributes (CustomerType, Segment, Industry, Country, Risk, RM, account type,
currency and status: facts, not terms) and the non-numeric FIN-005 status row. DS-B9 and DS-B10 expect no term.

{table}

Candidate: the cue gate keeps the passage. Kept: the term survives validation with the right passage, definition and
value. Right: also status `proposed`, bound, value span, period, entity, and the replaced original marked `earlier`.

## Documents

{dtab}

## Misses

{chr(10).join(misses) or "None."}

## Misses among replaced originals (not benchmark rows)

{chr(10).join(olds) or "None."}
"""
    OUT.write_text(text, encoding="utf-8")
    print("\n" + table + "\n\nMISSES\n" + ("\n".join(misses) or "none") + "\n" + ("\n".join(olds) or ""))


def test_db_b1_with_the_demo_state_passage_shape():
    """MFG-ZH-04 as the demo stores it: one passage per line. The product is only in the line before the minimum take."""
    head = "## 第二条 产品、协议单价及年度最低采购量 · 第{}行: {} | {}"
    passages = [{"id": "P1", "text": head.format(1, "Mountain-200 Black, 38", "BK-M68B-38")},
                {"id": "P2", "text": "2024年度最低采购量: 8"},
                {"id": "P3", "text": head.format(2, "Women's Mountain Shorts, S", "SH-W890-S")},
                {"id": "P4", "text": "2024年度最低采购量: 10"}]
    reply = {"terms": [dict(passage=p, about=OQ, bound="at_least", aggregate="sum", value=v, unit="units", period="2024年度", entity=e)
                       for p, v, e in (("P2", "8", "Mountain-200 Black, 38"), ("P4", "10", "Women's Mountain Shorts, S"))]}
    keys = {st._fold("Mountain-200 Black, 38"): [{"key": "Production_Product.ProductID=782"}],
            st._fold("Women's Mountain Shorts, S"): [{"key": "Production_Product.ProductID=867"}]}
    subject = {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}
    chat = Chat(reply)
    out = st.read_terms(chat, "产品采购框架协议", passages, offer_of([BY_ID["B1-782"]]))
    got = st.resolve_entities(out["terms"], subject, lambda name: keys.get(name, []))
    assert [(t["value"], t["bound"], t["aggregate"], t["period_parsed"], t["entity_status"], t["entity_keys"]) for t in got] == [
        ("8", "at_least", "sum", Y2024, "resolved", {**subject, "Production_Product": {"key": "Production_Product.ProductID=782"}}),
        ("10", "at_least", "sum", Y2024, "resolved", {**subject, "Production_Product": {"key": "Production_Product.ProductID=867"}})]
