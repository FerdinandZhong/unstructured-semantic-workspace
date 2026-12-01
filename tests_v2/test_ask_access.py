"""T1 review fixes (28 November 2026): a restricted account never reads a value, a date range or a record of a table
whose source is withheld, on the agent path and on the old planner path; near-identical passages fold only page
numbers. Fake models, real SQL. A withheld workbook here is the finance workbook, as `access.project_workspace` marks it."""
import json
from copy import deepcopy

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import FIN, MFG, Index, Script, plan
from test_ask_agent_loop import ONTOLOGY, Chunked

WORKBOOK = "financial-services:source:workbook"
CUSTOMERS = "metric/customers_on_business_date"
SEGMENT = "field/Customers/CustomerSegment"
ADMIN = {"id": "a", "role": "admin", "datasets": [FIN], "withheld": []}
RESTRICTED = {"id": "r", "role": "viewer", "datasets": [FIN], "withheld": [WORKBOOK]}
SEGMENTS = ("Premier", "Priority", "Retail", "CMB")          # values of the withheld table the account never typed
DATES = ("2026-11-04", "2026-11-05")


def views(docs=()):
    whole = load_workspace(FIN)
    whole = {**whole, "sources": [*whole["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in docs)]}
    view = deepcopy(whole)
    for src in view["sources"]:
        if src["id"] == WORKBOOK:
            src.clear()
            src.update(id=WORKBOOK, title="workbook", kind="workbook", access="withheld")
    return whole, view


def session(pg, question, who=RESTRICTED, docs=None, **kw):
    whole, view = views(docs or {})
    return Session(question, view if who is RESTRICTED else whole, who, database=pg, chunks=Index(docs or {}),
                   links=lambda: [], entity_keys=EntityKeys(whole), **kw)


def old(pg, question, chosen, who=RESTRICTED):
    whole, view = views()
    chat = Script([chosen, chosen])
    out = ap.answer(question, view if who is RESTRICTED else whole, who, database=pg, chunks=Index({}),
                    entity_keys=EntityKeys(whole), chat=chat)
    return out, chat


def shown(*texts, values=SEGMENTS + DATES):
    text = json.dumps(texts, ensure_ascii=False, default=str)
    return [v for v in values if v in text]


# ---------------------------------------------------------------- C1, C2: query errors on both paths

PRIVAT = "How many customers in segment Privat on 6 November 2026?"
LATE = "How many customers on 1 January 2031?"


def test_c1_a_value_the_withheld_table_lacks_is_refused_as_withheld_on_the_agent_path(answer_pg):
    q = {"measure": CUSTOMERS, "time": "2026-11-06", "filters": [{"field": SEGMENT, "value": "Privat"}]}
    admin = session(answer_pg, PRIVAT, ADMIN).query(q)
    assert "Premier" in admin["error"], admin          # the path the account must not reach lists the values
    out = session(answer_pg, PRIVAT).query(q)
    assert "withheld" in out["error"] and not shown(out), out


def test_c1_a_value_the_withheld_table_lacks_is_refused_as_withheld_on_the_old_path(answer_pg):
    chosen = plan(measure=CUSTOMERS, filters=[{"field": SEGMENT, "value": "Privat"}], time=["D1"])
    out, _ = old(answer_pg, PRIVAT, chosen)
    assert out["status"] == "refused" and out.get("refusalReason") == "source withheld", out
    assert not shown(out), shown(out)


def test_c2_a_period_outside_the_withheld_table_is_refused_without_its_dates_on_the_agent_path(answer_pg):
    q = {"measure": CUSTOMERS, "time": "2031-01-01"}
    admin = session(answer_pg, LATE, ADMIN).query(q)
    assert "2026-11-04" in admin["error"], admin
    out = session(answer_pg, LATE).query(q)
    assert "withheld" in out["error"] and not shown(out), out


def test_c2_a_period_outside_the_withheld_table_is_refused_without_its_dates_on_the_old_path(answer_pg):
    out, _ = old(answer_pg, LATE, plan(measure=CUSTOMERS, time=["D1"]))
    assert out["status"] == "refused" and out.get("refusalReason") == "source withheld", out
    assert not shown(out), shown(out)


# ---------------------------------------------------------------- I2, I4: the card and the "no such field" fact

def test_i4_the_old_planner_prompt_lists_no_value_of_a_withheld_table(answer_pg):
    chosen = plan(measure=CUSTOMERS, time=["D1"])
    _, admin = old(answer_pg, "How many customers on 6 November 2026?", chosen, ADMIN)
    assert "Premier" in json.dumps(admin.calls), "the admin's planner sees the values"
    _, chat = old(answer_pg, "How many customers on 6 November 2026?", chosen)
    assert not shown(chat.calls, values=SEGMENTS), shown(chat.calls, values=SEGMENTS)


def test_i2_a_value_only_a_withheld_table_holds_is_not_called_a_field_the_data_lacks(answer_pg):
    s = session(answer_pg, "How many Private customers?")
    found = s.find_concepts("Private")
    assert "private" not in json.dumps(found.get("not_held") or {}).lower(), found
    assert not shown(found), found
    assert s.not_held("zzqx") == ["zzqx"]           # a word nothing holds still is


# ---------------------------------------------------------------- I3: the withheld notice

def test_i3_an_unregistered_clause_never_hides_the_withheld_notice(answer_pg):
    best = "Synthetic memo. The escalation desk answers every urgent request within 2 hours."
    docs = {"open-memo": "Synthetic memo. The service desk answers within 2 days.", "closed-memo": best}
    whole = load_workspace(MFG)
    ws = {**whole, "sources": [*whole["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in docs)]}
    who = {"id": "r", "role": "viewer", "datasets": [MFG], "withheld": ["closed-memo"]}
    s = Session("How fast does the escalation desk answer urgent requests?", ws, who, database=answer_pg,
                chunks=Index({**docs, "orphan": best}), links=lambda: [], entity_keys=EntityKeys(ws))
    found = s.search_passages("escalation desk answers urgent request")
    assert found.get("withheld") and {p["source"] for p in found["passages"]} <= {"open-memo"}, found


# ---------------------------------------------------------------- I5: ontology evidence of the reader's catalog only

def test_i5_ontology_evidence_of_a_concept_outside_the_readers_catalog_is_not_returned(answer_pg):
    readable = {"id": "doc:w", "label": "warranty", "synonyms": [], "definition": "x", "links": [], "evidence": {}}
    s = session(answer_pg, "How long is the warranty of the contract?", ADMIN, catalog={"concepts": []})
    s.ontology = {**ONTOLOGY, "release": 3}
    found = s.find_concepts("contract warranty")["ontology"]
    assert found and found[0]["evidence"] == [], found
    s = session(answer_pg, "How long is the warranty of the contract?", ADMIN, catalog={"concepts": [readable]})
    s.ontology = {**ONTOLOGY, "release": 3}
    assert s.find_concepts("contract warranty")["ontology"][0]["evidence"][0]["stated"] == "12 months"


# ---------------------------------------------------------------- I1: only page numbers fold

def _paged(pg, chunks):
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in {c[0] for c in chunks})]}
    who = {"id": "p", "role": "admin", "datasets": [MFG], "withheld": []}
    return Session("q", ws, who, database=pg, chunks=Chunked(chunks), links=lambda: [], entity_keys=EntityKeys(ws))


def test_i1_lines_that_differ_in_an_amount_are_different_passages(answer_pg):
    chunks = [("stm", f"s{n}", f"Statement STM-88123\nClosing balance SGD {n}1,{n}50.00") for n in range(1, 7)]
    found = _paged(answer_pg, chunks).search_passages("STM-88123 closing balance")["passages"]
    assert len(found) == 6, [p["matches"] for p in found]


def test_i1_order_lines_found_by_their_identifier_are_all_returned(answer_pg):
    chunks = [("po", f"l{n}", f"PO-55123 line {n}: quantity {n * 7} units of part {n + 40}") for n in range(1, 5)]
    found = _paged(answer_pg, chunks).search_passages("PO-55123")["passages"]
    assert len(found) == 4, [p["matches"] for p in found]


def test_i1_a_chinese_page_header_counts_once(answer_pg):
    bodies = ["The cleaning log was not signed.", "The batch record omits a weight check.", "The quality unit reviewed it.",
              "Two training files were incomplete."]
    chunks = [("zh-483", f"z{n}", f"检查报告 FEI-3004567890 第{n}页 共4页\n{b}") for n, b in enumerate(bodies, 1)]
    found = _paged(answer_pg, chunks).search_passages("FEI-3004567890")["passages"]
    assert len(found) == 1, [p["matches"] for p in found]


# ---------------------------------------------------------------- the old path's records, names and listed values

def _named_ctx(tmp_path, pg, who, question):
    whole, view = views()
    (tmp_path / "Customers.csv").write_text("CustomerID,CustomerName\nCUST00008,Jade Logistics\nCUST00010,Harbour Foods\n")
    ws = view if who is RESTRICTED else whole
    ws = {**ws, "knowledge": {**ws["knowledge"], "structured": {**ws["knowledge"]["structured"], "fields": [
        *ws["knowledge"]["structured"]["fields"], {"name": "Customers/CustomerName", "datatype": "String"}]}}}
    ek = EntityKeys(whole, data_dir=tmp_path)
    ek.single_key["Customers"] = "CustomerID"          # a fake model with a name column and a one-column key
    return ap._Ctx(question, ws, who, pg, None, None, ek, None, None, None)


def test_a_name_or_key_of_a_withheld_table_resolves_to_no_record(answer_pg, tmp_path):
    q = "How many accounts do Jade Logistics and customer CUST00010 hold?"
    admin = ap._entities(_named_ctx(tmp_path, answer_pg, ADMIN, q))[0]
    assert {e["value"] for e in admin} >= {"CUST00008", "CUST00010"}, admin
    assert ap._entities(_named_ctx(tmp_path, answer_pg, RESTRICTED, q))[0] == []


def test_listed_values_and_moved_values_of_a_withheld_table_are_not_read(answer_pg):
    whole, view = views()
    admin = ap._Ctx("q", whole, ADMIN, answer_pg, None, None, EntityKeys(whole), None, None, None)
    ctx = ap._Ctx("q", view, RESTRICTED, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._listed_of(admin, "Customers") and ap._listed_of(ctx, "Customers") == {}
    measure = admin.by_short[CUSTOMERS]
    assert ap._relocate(admin, measure, "Individual") is not None
    assert ap._relocate(ctx, measure, "Individual") is None


def test_is_there_a_record_named_of_a_withheld_table_is_not_answered_from_its_names(answer_pg, tmp_path):
    q = "Is there a customer named Jade Logistics?"
    name = {"kind": "field", "id": "financial-services:definition:m/field/Customers/CustomerName", "label": "Customer name",
            "source_id": "m/Customers/CustomerName", "source_metadata": {"datatype": "String"}}
    admin = _named_ctx(tmp_path, answer_pg, ADMIN, q)
    admin.defs.append(name)
    assert ap._exists(admin, q, [])["summary"].startswith("Yes"), "the admin's question is answered from the names"
    ctx = _named_ctx(tmp_path, answer_pg, RESTRICTED, q)
    ctx.defs.append(name)
    assert ap._exists(ctx, q, []) is None


def test_a_direction_word_reads_no_value_of_a_withheld_table(answer_pg):
    whole, view = views()
    q = "What was the CASA credit turnover on 6 November 2026?"
    chosen = plan(measure="metric/casa_transaction_value", aggregate="sum", time=["D1"])
    admin = ap._Ctx(q, whole, ADMIN, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._direction(admin, json.loads(json.dumps(chosen))) is not None
    ctx = ap._Ctx(q, view, RESTRICTED, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._direction(ctx, json.loads(json.dumps(chosen))) is None


def test_a_clarification_offers_no_date_or_value_of_a_withheld_table(answer_pg):
    from semantic_pipeline_v2.metric_sql import ClarificationNeeded
    whole, view = views()
    chosen = plan(measure=CUSTOMERS)
    admin = ap._Ctx("How many customers?", whole, ADMIN, answer_pg, None, None, EntityKeys(whole), None, None, None)
    cause = ClarificationNeeded("required", "business date", set(), message="needs a date")
    assert "2026-11" in json.dumps(ap._hints(admin, cause, chosen)) or "November 2026" in json.dumps(ap._hints(admin, cause, chosen))
    ctx = ap._Ctx("How many customers?", view, RESTRICTED, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._hints(ctx, cause, chosen) == {}
    ctx.fixed = admin.by_short[CUSTOMERS]           # a definition the person chose that could not be planned
    assert ap._hints(ctx, "chosen", plan()) == {}


# ---------------------------------------------------------------- re-review: typed values of a withheld table

def _same_reply(a, word_a, b, word_b):
    return json.dumps(a, sort_keys=True, default=str).replace(word_a, "W") == json.dumps(b, sort_keys=True, default=str).replace(word_b, "W")


def test_r1_a_typed_value_the_plan_left_out_is_refused_alike_whether_the_withheld_table_holds_it(answer_pg):
    left_out = plan(measure=CUSTOMERS)          # the planner leaves the stated condition out, twice
    admin, _ = old(answer_pg, "How many Private customers?", left_out, ADMIN)
    assert admin["status"] == "clarify" and "Private" in admin["reason"], admin     # the admin is helped
    known, _ = old(answer_pg, "How many Private customers?", left_out)
    unknown, _ = old(answer_pg, "How many Zorblat customers?", left_out)
    assert known["status"] == "refused" and known.get("refusalReason") == "source withheld", known
    assert _same_reply(known, "Private", unknown, "Zorblat"), (known, unknown)


def test_r1_the_planner_retry_prompt_names_no_value_of_a_withheld_table():
    whole, view = views()
    ctx = ap._Ctx("How many Private customers?", view, RESTRICTED, None, None, None, EntityKeys(whole), None, None, None)
    ctx.fields = {("customers", "customersegment"): {"id": "x:definition:m/" + SEGMENT, "source_id": "m/Customers/CustomerSegment",
                                                     "label": "Customer segment", "source_metadata": {}}}
    assert ap._stated_values(ctx) == []
    admin = ap._Ctx("How many Private customers?", whole, ADMIN, None, None, None, EntityKeys(whole), None, None, None)
    admin.fields = ctx.fields
    assert ap._stated_values(admin) == [(SEGMENT, "Private")]


def test_r2_a_document_key_of_a_withheld_table_is_offered_alike_whether_the_table_holds_it(answer_pg):
    whole, view = views({"memo": ""})
    docs = Index({"memo": "Memo REF-77123: Customer number CUST00008 asked about fees."})
    other = Index({"memo": "Memo REF-77123: Customer number CUST00099 asked about fees."})
    q = "What does memo REF-77123 say?"
    admin = ap._Ctx(q, whole, ADMIN, answer_pg, docs, None, EntityKeys(whole), None, None, None)
    assert ap._document_keys(admin, q), "the admin's memo names a held customer"
    for chunks in (docs, other):
        ctx = ap._Ctx(q, view, RESTRICTED, answer_pg, chunks, None, EntityKeys(whole), None, None, None)
        assert ap._document_keys(ctx, q) == []


def test_grounded_reads_listed_values_of_readable_tables_only(answer_pg):
    whole, view = views()
    none = {"entities": []}
    admin = ap._Ctx("Private?", whole, ADMIN, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._grounded(admin, "Private?", none) is True
    ctx = ap._Ctx("Private?", view, RESTRICTED, answer_pg, None, None, EntityKeys(whole), None, None, None)
    assert ap._grounded(ctx, "Private?", none) == ap._grounded(ctx, "Zorblat?", none)
