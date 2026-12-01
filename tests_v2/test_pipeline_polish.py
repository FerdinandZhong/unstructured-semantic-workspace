"""Pipeline polishing (plan docs/plans/2026-11-26-v2-pipeline-polish.md), acceptance PP-1 to PP-13.

Scripted replies (a test double of the chat client), made-up passages and tables. Every new behaviour is behind a
switch that is off by default; each test also checks the switch off.
"""
import pytest

from test_key_match import keys, only, tables
from test_link_groups import M, lk, reply
from test_link_round2 import NAMES, build
from semantic_pipeline_v2.workspace import load_workspace

SWITCHES = (*NAMES, "V2_ZH_LINKING", "V2_ZH_PARTS", "V2_KEY_RECORDS", "V2_DOC_CONTEXT", "V2_RECORD_KEYS")
H = M + "Sales_SalesOrderHeader/"
TOTAL = H + "TotalDue"
ORDERS = {"Sales_SalesOrderHeader": {"SalesOrderID": ["71774", "61210"], "PurchaseOrderNumber": ["PO348186287", "PO8787168827"],
                                     "SalesOrderNumber": ["SO71774", "SO61210"], "AccountNumber": ["10-4020-000001", "10-4020-000001"],
                                     "CustomerID": ["29847", "29783"]},
          "Sales_Customer": {"CustomerID": ["29847", "29783"], "AccountNumber": ["AW00029847", "AW00029783"]}}


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


def says(ident, value):
    return lambda d: reply(lk(ident, value)) if value in d["passage"] else reply()


# ---------------------------------------------------------------- A2: record key (PP-1 to PP-3)

@pytest.mark.parametrize("text", ["采购单号 PO348186287 的应付总额为806.2326美元。",
                                  "Purchase order PO348186287 has a total due of 806.2326 USD."])
def test_pp1_a_business_identifier_names_the_record_of_the_link(off, mfg, tmp_path, monkeypatch, text):
    f = tables(tmp_path, ORDERS)
    plain = only(build(mfg, f, text, [TOTAL], says(TOTAL, "806.2326")), TOTAL)
    assert not any(k.startswith("Sales_SalesOrderHeader.") for k in keys(plain))          # off: as today
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, f, text, [TOTAL], says(TOTAL, "806.2326")), TOTAL)
    stated = {k["key"]: k for k in got["entity_keys"]}
    assert stated["Sales_SalesOrderHeader.SalesOrderID=71774"]["how"] == "stated"            # a real row of the table
    assert "PurchaseOrderNumber=PO348186287" in stated["Sales_SalesOrderHeader.SalesOrderID=71774"]["note"]
    assert "Sales_Customer.CustomerID=29847" in stated                                      # the order's customer, derived
    assert not any(k.endswith("=61210") for k in stated)


def test_pp1_a_value_held_by_two_rows_names_no_record(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, tables(tmp_path, ORDERS), "Account 10-4020-000001 owes 806.2326 USD.", [TOTAL],
                     says(TOTAL, "806.2326")), TOTAL)
    assert not any(k.startswith("Sales_SalesOrderHeader.") for k in keys(got))


def test_pp2_a_value_inherits_the_key_the_document_header_states(off, mfg, tmp_path, monkeypatch):
    texts = ["采购单号：PO348186287", "买受人应付总额为806.2326美元。"]
    plain = only(build(mfg, tables(tmp_path, ORDERS), texts, [TOTAL], says(TOTAL, "806.2326")), TOTAL)
    assert not any(k.startswith("Sales_SalesOrderHeader.") for k in keys(plain))
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, tables(tmp_path, ORDERS), texts, [TOTAL], says(TOTAL, "806.2326")), TOTAL)
    [order] = [k for k in got["entity_keys"] if k["key"].startswith("Sales_SalesOrderHeader.")]
    assert order == {"key": "Sales_SalesOrderHeader.SalesOrderID=71774", "how": "inherited",
                     "note": "the one key this document states for Sales_SalesOrderHeader"}


@pytest.mark.parametrize("text", ["Sales order 99999 has a total due of 120.50.", "销售订单 99999 的应付总额为120.50美元。"])
def test_pp3_a_stated_key_that_is_no_row_writes_no_key_and_flags_the_link(off, mfg, tmp_path, monkeypatch, text):
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    texts = ["Purchase order PO348186287.", text]
    plain = only(build(mfg, tables(tmp_path, ORDERS), texts, [TOTAL], says(TOTAL, "120.50")), TOTAL)
    assert "flag" not in plain["notes"]
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, tables(tmp_path, ORDERS), texts, [TOTAL], says(TOTAL, "120.50")), TOTAL)
    assert not any(k.startswith("Sales_SalesOrderHeader.") for k in keys(got))   # neither 99999 nor the inherited order
    [flag] = got["notes"]["flag"]
    assert flag["rule"] == "record_key_not_found" and "99999" in flag["detail"]


# ---------------------------------------------------------------- A3: amendments (PP-4, PP-5)

DUE, QTY = H + "DueDate", M + "Sales_SalesOrderDetail/OrderQty"


def dated(links, ident):
    return {(k["stated_value"], k.get("record_role")) for k in links if k["definition_id"] == ident}


@pytest.mark.parametrize("text, old, new", [
    ("The delivery date changes from 2024-06-10 to 2024-06-17.", "2024-06-10", "2024-06-17"),
    ("交货期限由2024年6月10日变更为2024年6月17日。", "2024年6月10日", "2024年6月17日")])
@pytest.mark.parametrize("model_says", ["old", "new"])
def test_pp4_an_amendment_links_the_new_value_as_stated_and_the_old_as_earlier(off, mfg, tmp_path, monkeypatch, text, old, new,
                                                                              model_says):
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    value = old if model_says == "old" else new
    plain = build(mfg, tables(tmp_path, ORDERS), text, [DUE], says(DUE, value))
    assert dated(plain, DUE) == {(value, None)}                                       # off: as today
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got = build(mfg, tables(tmp_path, ORDERS), text, [DUE], says(DUE, value))
    assert dated(got, DUE) == {(new, None), (old, "earlier")}                         # never the reverse
    [earlier] = [k for k in got if k.get("record_role") == "earlier"]
    assert earlier["record_group"] and earlier["notes"]["amendment"]["new"] == new


def test_pp4_a_quantity_increase_and_an_unrelated_number(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    text = "Clause 2. The quantity is increased from 8 to 10 units under section 4.2."
    got = build(mfg, tables(tmp_path, ORDERS), text, [QTY], says(QTY, "10"))
    assert dated(got, QTY) == {("10", None), ("8", "earlier")}


def _original(rows):
    """Links of an earlier source: one clause per chunk, the delivery clause linked to the due date."""
    out = []
    for n, (text, ident, value) in enumerate(rows):
        out.append({"chunk_id": f"o{n}", "source_id": "src:original", "span": {"start": n * 100, "text": text},
                    "definition_id": ident, "canonical_definition_id": ident, "stated_value": value, "unit": None,
                    "relation": "states_value_of" if ident else "none", "status": "proposed"})
    return out


@pytest.mark.parametrize("original, text, new", [
    ([("采购单号 PO348186287", None, None), ("## 第三条 交货\n\n出卖人应于2025年5月12日前交货。", DUE, "2025年5月12日"),
      ("## 第四条 质量保证\n\n质量保证期为12个月。", None, None)],
     "原合同（采购单号 PO348186287）第三条约定的交货期限修改为2025年5月26日。", "2025年5月26日"),
    ([("Purchase order PO348186287.", None, None), ("3. Delivery. The Seller delivers no later than 2025-05-12.", DUE, "2025-05-12"),
      ("4. Warranty. 12 months.", None, None)],
     "Clause 3 of the original agreement (purchase order PO348186287) is replaced: delivery is due on 2025-05-26.", "2025-05-26")])
def test_pp5_an_amendment_of_a_named_clause_links_the_definition_of_that_clause(off, mfg, tmp_path, monkeypatch, original,
                                                                                text, new):
    from semantic_pipeline_v2.evidence_links import build_links
    from semantic_pipeline_v2.interpreter import Interpreter
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from test_link_groups import FakeMapper, Recorder
    rows = [{"chunk_id": "a0", "source_id": "src:amend", "source_revision": "a" * 64, "start_offset": 0,
             "end_offset": len(text), "page": 0, "text": text, "speaker": None}]

    def run(**extra):
        return build_links(mfg, rows, FakeMapper(mfg, [DUE]), Interpreter(Recorder(lambda d: reply())),
                           EntityKeys(mfg, tables(tmp_path, ORDERS)), title="T", source_kind="document", **extra)
    assert not any(k["definition_id"] for k in run(earlier=_original(original)))      # off: the model's abstention stands
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    [link] = [k for k in run(earlier=_original(original)) if k["definition_id"]]
    assert (link["definition_id"], link["stated_value"], link["relation"]) == (DUE, new, "states_value_of")
    assert link["notes"]["flag"][0]["rule"] == "amended_clause"
    assert not any(k["definition_id"] for k in run(earlier=_original(original[:1] + original[2:])))   # no such clause linked


def test_numbered_clauses_are_one_passage_each_with_the_switch(off, monkeypatch):
    from semantic_pipeline_v2.chunk_index import units_from_pages
    zh = "## 第一条 交货期限变更\n\n交货期限由2025年5月12日变更为2025年5月19日。\n\n## 第二条 数量变更\n\n数量由1件增加至2件。"
    en = "Clause 1. The delivery date changes from 2024-12-11 to 2024-12-18.\n\nClause 2. The quantity is increased from 8 to 10 units."
    for text in (zh, en):
        monkeypatch.delenv("V2_AMENDMENTS", raising=False)
        monkeypatch.setenv("V2_ZH_LINKING", "1")
        assert len(units_from_pages([{"index": 0, "markdown": text}])) == 1
        monkeypatch.setenv("V2_AMENDMENTS", "1")
        units = units_from_pages([{"index": 0, "markdown": text}])
        assert [u.get("clause") for u in units] == [True, True] and "第二条" not in units[0]["text"] and "Clause 2" not in units[0]["text"]


# ---------------------------------------------------------------- A4: values in running prose (PP-6, PP-7)

SUB, TAX, FREIGHT = H + "SubTotal", H + "TaxAmt", H + "Freight"
AMOUNTS = {"713.796": SUB, "70.4279": TAX, "22.0087": FREIGHT, "806.2326": TOTAL}


def amounts(d):
    """The model links every amount it sees, in passage order; a reply holds at most three links."""
    found = sorted((d["passage"].index(v), v) for v in AMOUNTS if v in d["passage"])
    return reply(*[lk(AMOUNTS[v], v, "美元") for _, v in found])


@pytest.mark.parametrize("text", ["货款合计713.796美元（不含税），另计增值税70.4279美元、运费22.0087美元，买受人应付总额为806.2326美元。",
                                  "本合同于2025年4月30日订立。货款合计713.796美元。增值税70.4279美元，运费22.0087美元。应付总额为806.2326美元。"])
def test_pp6_each_value_of_a_prose_passage_gets_its_own_link(off, mfg, tmp_path, monkeypatch, text):
    ids = list(AMOUNTS.values())
    plain = build(mfg, tables(tmp_path, ORDERS), text, ids, amounts)
    assert len([k for k in plain if k["definition_id"]]) == 3                   # off: the fourth value is over the limit
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    got = build(mfg, tables(tmp_path, ORDERS), text, ids, amounts)
    assert {(k["definition_id"], k["stated_value"], k["unit"]) for k in got if k["definition_id"]} == {
        (ident, value, "美元") for value, ident in AMOUNTS.items()}
    assert len({k["chunk_id"] for k in got}) == 1                                # every link cites the whole passage


@pytest.mark.parametrize("text, value", [("The terms follow Incoterms 2020 and the freight of section 4.2 applies.", "2020"),
                                         ("The terms follow Incoterms 2020 and the freight of section 4.2 applies.", "4.2"),
                                         ("本合同依据《民法典》第595条订立，运费条款见第4.2款。", "595")])
def test_pp7_a_number_that_is_a_reference_or_part_of_a_name_is_no_value(off, mfg, tmp_path, monkeypatch, text, value):
    plain = build(mfg, tables(tmp_path, ORDERS), text, [FREIGHT], says(FREIGHT, value))
    assert [k["stated_value"] for k in plain if k["definition_id"]] == [value]  # off: as today
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    got = build(mfg, tables(tmp_path, ORDERS), text, [FREIGHT], says(FREIGHT, value))
    assert not any(k["definition_id"] for k in got)
    assert got[0]["notes"]["withdrawn"][0]["rule"] == "value_is_a_reference"


# ---------------------------------------------------------------- A5: document-only concepts as link targets (PP-8, PP-9)

WARRANTY = "doc:warranty-duration"


def concept(status="corrected", links=()):
    return {"id": WARRANTY, "label": "Warranty duration", "status": status, "origin": "document", "type": "obligation",
            "unit": "months", "synonyms": ["warranty period", "质量保证期"], "links": list(links),
            "definition": "The period after acceptance during which the seller repairs faulty goods free of charge."}


def run_with(mfg, tmp_path, concepts, decide):
    from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
    from semantic_pipeline_v2.interpreter import Interpreter
    from test_link_groups import FakeMapper, Recorder
    text = "## 十五、质量保证期\n\n标的物经买受人检验合格后，质量保证期为12个月。"
    rows = [{"chunk_id": "c0", "source_id": "src:x", "source_revision": "a" * 64, "start_offset": 0, "end_offset": len(text),
             "page": 0, "text": text, "speaker": None}]
    chat = Recorder(decide)
    links = build_links(mfg, rows, FakeMapper(mfg, [DUE]), Interpreter(chat), EntityKeys(mfg, tables(tmp_path, ORDERS)),
                        title="T", source_kind="document", concepts=concepts)
    import json
    return links, [c["id"] for _, u in chat.calls for c in json.loads(u).get("candidates", ())]


def warranty_reply(d):
    return reply(lk(WARRANTY, "12", "months")) if any(c["id"] == WARRANTY for c in d["candidates"]) else reply()


def test_pp8_a_document_only_concept_is_a_link_target(off, mfg, tmp_path, monkeypatch):
    links, offered = run_with(mfg, tmp_path, [concept()], warranty_reply)
    assert WARRANTY not in offered and not any(k["definition_id"] for k in links)      # off: as today
    monkeypatch.setenv("V2_DOC_CONCEPTS", "1")
    links, offered = run_with(mfg, tmp_path, [concept()], warranty_reply)
    assert WARRANTY in offered
    [link] = [k for k in links if k["definition_id"]]
    assert (link["definition_id"], link["canonical_definition_id"], link["relation"], link["stated_value"], link["unit"]) == (
        WARRANTY, WARRANTY, "states_value_of", "12", "months")


@pytest.mark.parametrize("kept", [concept(status="proposed"), concept(status="candidate"),
                                  concept(links=[{"definition_id": DUE, "predicate": "closeMatch", "status": "proposed"}])])
def test_pp9_a_concept_that_is_not_approved_or_not_document_only_is_never_a_target(off, mfg, tmp_path, monkeypatch, kept):
    monkeypatch.setenv("V2_DOC_CONCEPTS", "1")
    links, offered = run_with(mfg, tmp_path, [kept], warranty_reply)
    assert WARRANTY not in offered and not any(k["definition_id"] for k in links)


# ---------------------------------------------------------------- A6: obligation values placed by code (PP-10)

def test_pp10_code_copies_an_obligation_value_from_its_passage_and_places_it(monkeypatch):
    from test_ontology_stage import CATALOG, FakeChat, _obligation, build, concepts_of
    monkeypatch.delenv("V2_OBLIGATION_CODE", raising=False)
    catalog = CATALOG + [_obligation("doc:warranty", ["标的物经检验合格后，质量保证期为12个月。"], unit="months"),
                         _obligation("doc:pay-term", ["Invoices are payable within 30 days of the invoice date."]),
                         _obligation("doc:two-terms", ["Pay within 30 days, or within 60 days for exports."])]
    answers = {"doc:warranty": {"kind": "value", "stated": None}, "doc:pay-term": {"kind": "value", "stated": "45 days"},
               "doc:two-terms": {"kind": "value", "stated": "30 days"}}
    plain = build("skeleton", FakeChat(obligations=answers), catalog=catalog)
    reasons = {r["concept"]: r["reason"] for r in plain["evidence_mapping"]["not_modelled"]}
    assert "doc:warranty" in reasons and "doc:pay-term" in reasons          # off: the model's copy is checked and fails
    monkeypatch.setenv("V2_OBLIGATION_CODE", "1")
    chat = FakeChat(obligations=answers)
    out = build("skeleton", chat, catalog=catalog)
    assert out["status"] == "accepted", out["errors"]
    rows = {e["concept"]: e for e in out["evidence_mapping"]["evidence_mappings"]}
    assert (rows["doc:warranty"]["relationship"], rows["doc:warranty"]["stated"]) == ("Agreement.warranty", "12个月")
    assert (rows["doc:pay-term"]["relationship"], rows["doc:pay-term"]["stated"]) == ("Agreement.pay_term", "30 days")
    assert "45 days" in " | ".join(out["rejected_answers"])                 # the model's value is not in the passage
    reasons = {r["concept"]: r["reason"] for r in out["evidence_mapping"]["not_modelled"]}
    assert "several values" in reasons["doc:two-terms"]
    placed = [c["id"] for p in chat.calls if p["task"] == "ontology-documents" for c in p["catalog"]]
    assert not {"doc:warranty", "doc:pay-term"} & set(placed)              # the model never places them
    assert [p for p in chat.calls if p["task"] == "ontology-obligations"]   # the model still classifies
    assert {r["name"] for r in concepts_of(out)["Agreement"]["relationships"]} >= {"warranty", "pay_term"}


# ---------------------------------------------------------------- A7: the ontology is stored, versioned and released (PP-11, PP-12)

def _ontology(name):
    return {"ontology": {"version": "0.2.0.dev0", "name": name, "ontology": [{"concept": "Agreement", "type": "EntityType"}]},
            "model_mapping": {"name": f"{name}_model_mapping"}, "evidence_mapping": {"name": f"{name}_evidence_mapping"}}


def test_pp11_a_release_carries_its_ontology_and_an_earlier_release_keeps_its_own(tmp_path):
    from urllib.parse import urlencode
    from semantic_pipeline_v2.publish import Releases, released_ontology
    from semantic_pipeline_v2.semantic_store import SemanticStore
    from semantic_pipeline_v2.workspace import review_database
    from test_catalog_graph import concept as cg_concept, pg_bin
    from test_publish import BODY, DATASET, publish, seed
    from test_workspace import running_server
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        store = SemanticStore(database)
        store.write_ontology(DATASET, "cat-1", _ontology("first"))
        store.write_ontology(DATASET, "cat-1", _ontology("ignored"))          # add only: a version keeps its first ontology
        assert store.read_ontology(DATASET, "cat-1")["ontology"]["name"] == "first"
        one = call("POST", "/api/publish/confirm", {**BODY, "fingerprint": publish(call)["fingerprint"]})[1]
        store.write_catalog(DATASET, "cat-2", [cg_concept("open2", "Open settlement concept two", "document", ["c-open"], definition)])
        store.write_ontology(DATASET, "cat-2", _ontology("second"))
        two = call("POST", "/api/publish/confirm", {**BODY, "fingerprint": publish(call)["fingerprint"]})[1]
        assert (one["version"], two["version"]) == (1, 2)
        releases = Releases(database)
        latest, earlier = released_ontology(releases, DATASET), released_ontology(releases, DATASET, 1)
        assert latest["ontology"]["name"] == "second" and latest["catalogVersion"] == "cat-2" and latest["release"] == 2
        assert earlier["ontology"]["name"] == "first" and earlier["catalogVersion"] == "cat-1" and earlier["release"] == 1
        assert len(latest["sha256"]) == 64 and latest["version"] == "0.2.0.dev0"
        text = call("GET", "/api/publish/release?" + urlencode({**BODY, "version": 1}))[1].decode()
        assert "first_evidence_mapping" in text


def test_pp12_a_release_without_an_ontology_is_as_today(tmp_path):
    from semantic_pipeline_v2.publish import Releases, build_release, released_ontology
    from semantic_pipeline_v2.semantic_store import SemanticStore
    from semantic_pipeline_v2.workspace import review_database
    from test_catalog_graph import pg_bin
    from test_publish import BODY, DATASET, publish, seed
    from test_workspace import running_server
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        assert SemanticStore(database).read_ontology(DATASET, "cat-1") is None
        preview = publish(call)
        call("POST", "/api/publish/confirm", {**BODY, "fingerprint": preview["fingerprint"]})
        assert released_ontology(Releases(database), DATASET) is None
        assert released_ontology(Releases(database), "manufacturing") is None          # no release at all
    base = (ROOT_DIR / "demo_data/finance/finance.ossie.yaml").read_text()
    args = (DATASET, base, "cat-1", [], {}, {"a": {"sourceId": "s", "observationId": "o", "action": "remove", "actor": "x",
                                                   "correctionRevision": 1}})
    assert build_release(*args)["text"] == build_release(*args, ontology=None)["text"]
    from semantic_pipeline_v2.publish import _data
    assert "ontology" not in _data(build_release(*args)["text"])[1]
    assert _data(build_release(*args, ontology={**_ontology("x"), "catalogVersion": "cat-1"})["text"])[1]["ontology"]["ontology"]["name"] == "x"


ROOT_DIR = __import__("pathlib").Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- A8: a derived field in queries (PP-13)

def test_pp13_a_question_grouped_by_the_derived_sales_channel(answer_pg, monkeypatch):
    from semantic_pipeline_v2.metric_sql import MetricPlan, _dataset_schema, _list_metric_defs, _run_groups, compute_metric
    monkeypatch.delenv("V2_DERIVED_FIELDS", raising=False)
    workspace, defs = load_workspace("manufacturing"), _list_metric_defs(answer_pg, "manufacturing")
    orders = next(m for m in defs if m.get("kind") == "metric" and m["source_id"].endswith("/sales_order_count"))
    plan, group = MetricPlan(metric="sales_order_count", filters=[]), ("Sales_SalesOrderHeader", "SalesChannel", None)
    assert compute_metric(workspace, orders, plan, answer_pg, defs, group=group) is None   # off: not a column, as today
    monkeypatch.setenv("V2_DERIVED_FIELDS", "1")
    fact = compute_metric(workspace, orders, plan, answer_pg, defs, group=group)
    assert "CASE WHEN" in fact["sql"] and "GROUP BY 1" in fact["sql"]
    schema = _dataset_schema("manufacturing")
    by_hand = _run_groups(answer_pg, f"""SELECT CASE WHEN h.onlineorderflag = 1 THEN 'online' ELSE 'reseller' END AS group_key,
        COUNT(DISTINCT h.salesorderid) AS metric_value FROM {schema}.sales_salesorderheader h GROUP BY 1 ORDER BY 1 LIMIT 10""", None)
    assert fact["rows"] == by_hand and len(by_hand) == 2
    assert {k for k, _ in fact["rows"]} == {"online", "reseller"}


def test_pp13_ask_groups_orders_by_sales_channel_and_the_groups_add_up(answer_pg, monkeypatch):
    from test_answer_plan import MFG, Script, plan, run
    monkeypatch.setenv("V2_DERIVED_FIELDS", "1")
    asked = "How many orders were placed by sales channel in 2024?"
    result = run(answer_pg, MFG, asked, Script([plan(measure="metric/sales_order_count", time=["D1"],
                                                     group_by="field/Sales_SalesOrderHeader/SalesChannel")]))
    assert result["status"] == "answered", result.get("reason")
    found = result["groups"]["rows"]
    assert {r["label"] for r in found} == {"online", "reseller"}
    total = run(answer_pg, MFG, "How many orders were placed in 2024?", Script([plan(measure="metric/sales_order_count", time=["D1"])]))
    assert sum(r["value"] for r in found) == total["conclusion"]


def test_pp7_a_name_that_holds_a_number_is_still_a_value(off, mfg, tmp_path, monkeypatch):
    """Found by the English benchmark (PP-15): a product name with a model number is a value, not a reference."""
    name = M + "Production_Product/Name"
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    for text, value in (("Product: Mountain-200 Black, 38", "Mountain-200 Black, 38"),
                        ("The buyer orders the Sport-100 Helmet, Black.", "Sport-100 Helmet, Black")):
        got = build(mfg, tables(tmp_path, ORDERS), text, [name], says(name, value))
        assert [k["stated_value"] for k in got if k["definition_id"]] == [value]


@pytest.mark.parametrize("text, old, new", [
    ("Original order PO348186287. The delivery date changes from 2025-05-12 to 2025-05-19.", "2025-05-12", "2025-05-19"),
    ("原合同（采购单号 PO348186287）的交货期限由2025年5月12日变更为2025年5月19日。", "2025年5月12日", "2025年5月19日")])
def test_pp4_a_change_the_model_left_unlinked_takes_the_definition_the_original_states_the_old_value_for(
        off, mfg, tmp_path, monkeypatch, text, old, new):
    from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
    from semantic_pipeline_v2.interpreter import Interpreter
    from test_link_groups import FakeMapper, Recorder
    original = _original([("Purchase order PO348186287.", None, None),
                          ("## 第三条 交货\n\n本合同于2025年4月30日订立，于2025年5月12日前交货。", DUE, "2025年5月12日"),
                          ("## 第三条 交货\n\n本合同于2025年4月30日订立，于2025年5月12日前交货。", H + "OrderDate", "2025年4月30日")])
    rows = [{"chunk_id": "a0", "source_id": "src:amend", "source_revision": "a" * 64, "start_offset": 0,
             "end_offset": len(text), "page": 0, "text": text, "speaker": None}]

    def run():
        return build_links(mfg, rows, FakeMapper(mfg, [DUE]), Interpreter(Recorder(lambda d: reply())),
                           EntityKeys(mfg, tables(tmp_path, ORDERS)), title="T", source_kind="document", earlier=original)
    assert not any(k["definition_id"] for k in run())
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got = run()
    assert dated(got, DUE) == {(new, None), (old, "earlier")}
    assert [f["rule"] for k in got for f in k["notes"].get("flag", ())][:1] == ["amended_value"]


def test_an_amended_value_of_a_document_only_concept_gets_its_earlier_link_and_does_not_crash():
    """Found by the controller's run on the Chinese set (26 November 2026): a concept id holds no table part."""
    from semantic_pipeline_v2.evidence_links import amend
    link = {"chunk_id": "c1", "source_id": "manufacturing:source:X", "span": {"text": "质保期由12个月变更为18个月。"},
            "definition_id": "doc:warranty-duration", "canonical_definition_id": None, "stated_value": "12", "unit": "个月",
            "relation": "states_value_of", "status": "proposed", "notes": {}}
    out = amend([link], ())
    assert [(k["stated_value"], k.get("record_role")) for k in out] == [("18", None), ("12", "earlier")]
    assert out[1]["record_group"] == "doc:warranty-duration#1"


# ---------------------------------------------------------------- round 2: fault types F1 to F5 (PP-19 to PP-22)

POLISH = ("V2_RECORD_KEYS", "V2_AMENDMENTS", "V2_PROSE_PASS", "V2_DOC_CONCEPTS")
P = M + "Purchasing_PurchaseOrderHeader/"
PD = M + "Purchasing_PurchaseOrderDetail/"
SALES_PRICE, BUY_PRICE = M + "Sales_SalesOrderDetail/UnitPrice", PD + "UnitPrice"
LINE, PQTY, PDUE = PD + "LineTotal", PD + "OrderQty", PD + "DueDate"
R2 = {**ORDERS, "Purchasing_PurchaseOrderHeader": {"PurchaseOrderID": ["418", "419"], "VendorID": ["1498", "1498"]},
      "Purchasing_Vendor": {"BusinessEntityID": ["1498"], "AccountNumber": ["TRIKES0001"]}}


@pytest.fixture
def r2off(off, monkeypatch):
    for name in POLISH:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("V2_ZH_LINKING", "1")


# F1 (PP-19): a stated number is the whole number as written, never a prefix cut at a separator

WHOLE = {"28,794.15": SUB, "2,879.42": TAX, "100.00": FREIGHT, "31,773.57": TOTAL}


def reads(d):
    """The model links each amount it sees, in passage order, at most three; a passage cut after "28," shows it "28"."""
    p, found = d["passage"], []
    for value, ident in WHOLE.items():
        head = value.split(",")[0]
        if value in p:
            found.append((p.index(value), lk(ident, value, "美元")))
        elif "," in value and p.rstrip().endswith(head + ","):
            found.append((p.rindex(head), lk(ident, head, "美元")))
    return reply(*[x for _, x in sorted(found, key=lambda t: t[0])][:3])


def test_pp19_the_prose_pass_never_cuts_a_number_at_its_thousands_separator(r2off, mfg, tmp_path, monkeypatch):
    text = "货款合计28,794.15美元，增值税2,879.42美元，运费100.00美元，应付总额31,773.57美元。"
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    got = build(mfg, tables(tmp_path, ORDERS), text, list(WHOLE.values()), reads)
    assert {(k["definition_id"], k["stated_value"]) for k in got if k["definition_id"]} == {(i, v) for v, i in WHOLE.items()}


@pytest.mark.parametrize("text, said, whole", [("货款合计28,794.15美元。", "28", "28,794.15"),
                                               ("Le total dû est de 1 234,50 EUR.", "1", "1 234,50"),
                                               ("应付总额约为2.5万美元。", "2.5", "2.5万")])
def test_pp19_a_value_written_only_inside_a_longer_number_becomes_that_number(r2off, mfg, tmp_path, monkeypatch, text, said,
                                                                               whole):
    plain = only(build(mfg, tables(tmp_path, ORDERS), text, [TOTAL], says(TOTAL, said)), TOTAL)
    assert plain["stated_value"] == said                                              # off: as today
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    got = only(build(mfg, tables(tmp_path, ORDERS), text, [TOTAL], says(TOTAL, said)), TOTAL)
    assert got["stated_value"] == whole and "whole_number" in got["notes"]["guards"]


def test_pp19_the_shared_value_reader_reads_whole_numbers():
    from semantic_pipeline_v2.evidence_links import _VALUE_RE
    text = "金额28,794.15美元、1 234,50欧元、约2.5万美元，交货期2025年5月12日，数量3件。"
    assert _VALUE_RE.findall(text) == ["28,794.15", "1 234,50", "2.5万", "2025年5月12日", "3"]


# F2 (PP-20): a document keyed to a sales order links no field of the purchasing side

def offers_both(d):
    return reply(*[lk(i, "356.898", "美元") for i in (BUY_PRICE, SALES_PRICE)
                   if any(c["id"] == i for c in d["candidates"]) and "356.898" in d["passage"]])


@pytest.mark.parametrize("ids", [[BUY_PRICE], [BUY_PRICE, SALES_PRICE]])
def test_pp20_a_field_of_a_table_the_keyed_record_does_not_reach_is_not_linked(r2off, mfg, tmp_path, monkeypatch, ids):
    texts = ["采购单号：PO348186287", "单价为356.898美元。"]
    plain = build(mfg, tables(tmp_path, R2), texts, ids, offers_both)
    assert {k["definition_id"] for k in plain if k["definition_id"]} == set(ids)              # off: as today
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = build(mfg, tables(tmp_path, R2), texts, ids, offers_both)
    assert {k["definition_id"] for k in got if k["definition_id"]} == set(ids) - {BUY_PRICE}
    assert any(w["rule"] == "document_context" for k in got for w in k["notes"].get("withdrawn", ()))
    unkeyed = build(mfg, tables(tmp_path, R2), ["单价为356.898美元。"], ids, offers_both)   # no keyed record: as today
    assert {k["definition_id"] for k in unkeyed if k["definition_id"]} == set(ids)


# F3 (PP-21): the three forms of an amendment

def linked(links, ident):
    return {(k["stated_value"], k.get("record_role")) for k in links if k["definition_id"] == ident}


def test_pp21_old_to_new_in_prose_with_two_changes_in_one_sentence(r2off, mfg, tmp_path, monkeypatch):
    text = "HL Mountain Tire 的订购数量由550件增至600件，该项金额由23,382.975美元变更为25,508.70美元。"
    olds = lambda d: reply(lk(PQTY, "550", "件"), lk(LINE, "23,382.975", "美元"))  # noqa: E731  the model links the old values
    plain = build(mfg, tables(tmp_path, R2), text, [PQTY, LINE], olds)
    assert linked(plain, PQTY) == {("550", None)}                                         # off: as today
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got = build(mfg, tables(tmp_path, R2), text, [PQTY, LINE], olds)
    assert linked(got, PQTY) == {("600", None), ("550", "earlier")}
    assert linked(got, LINE) == {("25,508.70", None), ("23,382.975", "earlier")}


@pytest.mark.parametrize("table, row", [
    ("| 变更前 | 变更后 |\n| --- | --- |\n| 交货期限：2022年7月12日 | 交货期限：2022年7月19日 |\n| 订购数量：2台 | 订购数量：3台 |",
     "变更前: 交货期限：2022年7月12日 | 变更后: 交货期限：2022年7月19日"),
    ("| Item | Before | After |\n| --- | --- | --- |\n| Delivery date | 2022-07-12 | 2022-07-19 |\n| Quantity | 2 | 3 |",
     "Delivery date | Before: 2022-07-12 | After: 2022-07-19")])
def test_pp21_a_before_and_after_table_gives_one_passage_per_change(r2off, monkeypatch, table, row):
    from semantic_pipeline_v2.chunk_index import units_from_pages
    assert row not in [u["text"] for u in units_from_pages([{"index": 0, "markdown": table}])]   # off: as today
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    units = units_from_pages([{"index": 0, "markdown": table}])
    assert [u["text"] for u in units][0] == row and len(units) == 2 and units[0]["element"] == "field"


@pytest.mark.parametrize("row, old, new", [("变更前: 交货期限：2022年7月12日 | 变更后: 交货期限：2022年7月19日", "2022年7月12日", "2022年7月19日"),
                                           ("Delivery date | Before: 2022-07-12 | After: 2022-07-19", "2022-07-12", "2022-07-19")])
def test_pp21_a_table_row_of_a_change_links_the_after_value_as_stated(r2off, mfg, tmp_path, monkeypatch, row, old, new):
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got = build(mfg, tables(tmp_path, R2), row, [DUE], says(DUE, old))                     # the model links the old value
    assert linked(got, DUE) == {(new, None), (old, "earlier")}


def test_pp21_a_replaced_clause_of_a_purchase_order_written_as_a_document_number(r2off, mfg, tmp_path, monkeypatch):
    from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
    from semantic_pipeline_v2.interpreter import Interpreter
    from test_link_groups import FakeMapper, Recorder
    original = _original([("采购订单号：PO418", None, None), ("## 第三条 交货\n\n供应商应于2024年8月17日前交货。", PDUE, "2024年8月17日"),
                          ("## 第四条 质量\n\n质量保证期为12个月。", None, None)])
    texts = ["原采购订单号：PO418，供应商编号：TRIKES0001。", "原订单第三条约定的交货日期修改为2024年8月24日。"]
    rows = [{"chunk_id": f"a{n}", "source_id": "src:amend", "source_revision": "a" * 64, "start_offset": n * 100,
             "end_offset": n * 100 + len(t), "page": 0, "text": t, "speaker": None} for n, t in enumerate(texts)]
    for name in ("V2_AMENDMENTS", "V2_RECORD_KEYS"):
        monkeypatch.setenv(name, "1")
    got = build_links(mfg, rows, FakeMapper(mfg, [PDUE]), Interpreter(Recorder(lambda d: reply())),
                      EntityKeys(mfg, tables(tmp_path, R2)), title="T", source_kind="document", earlier=original)
    [link] = [k for k in got if k["definition_id"]]
    assert (link["definition_id"], link["stated_value"]) == (PDUE, "2024年8月24日")
    assert "Purchasing_PurchaseOrderHeader.PurchaseOrderID=418" in keys(link)


# F4 (PP-22): the header writes the order as a document number, a prefix and the order's id

@pytest.mark.parametrize("header, key", [("原采购订单号：PO418", "Purchasing_PurchaseOrderHeader.PurchaseOrderID=418"),
                                         ("Purchase order: PO-419", "Purchasing_PurchaseOrderHeader.PurchaseOrderID=419"),
                                         ("销售订单号：SO-71774", "Sales_SalesOrderHeader.SalesOrderID=71774"),
                                         ("Sales order SO 61210", "Sales_SalesOrderHeader.SalesOrderID=61210")])
def test_pp22_links_inherit_the_key_of_an_order_written_as_a_document_number(r2off, mfg, tmp_path, monkeypatch, header, key):
    texts = [header, "The freight is 22.0087 USD."]
    table = key.split(".", 1)[0]
    freight = M + table + "/Freight"                     # the freight of that order's own table
    plain = only(build(mfg, tables(tmp_path, R2), texts, [freight], says(freight, "22.0087")), freight)
    assert not any(k.startswith(table) for k in keys(plain))                                  # off: as today
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, tables(tmp_path, R2), texts, [freight], says(freight, "22.0087")), freight)
    assert [k for k in got["entity_keys"] if k["key"].startswith(table + ".")] == [
        {"key": key, "how": "inherited", "note": f"the one key this document states for {table}"}]


def test_pp22_a_document_number_that_is_no_order_id_names_nothing(r2off, mfg, tmp_path, monkeypatch):
    from semantic_pipeline_v2.evidence_links import EntityKeys
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    found = {k["key"] for k in EntityKeys(mfg, tables(tmp_path, R2)).chunk_keys("采购单号 PO348186287，PO-99999，so 418")}
    assert not any(k.startswith("Purchasing_PurchaseOrderHeader.") for k in found)


# F5: a value goes to the column its label names, not to a sibling column of the same record

@pytest.mark.parametrize("text, value", [("货款小计713.796美元，应付总额另计。", "713.796"),
                                         ("The subtotal of the goods is 713.796 USD.", "713.796")])
def test_f5_a_value_labelled_subtotal_is_not_linked_to_the_total_due(r2off, mfg, tmp_path, monkeypatch, text, value):
    plain = only(build(mfg, tables(tmp_path, ORDERS), text, [TOTAL, SUB], says(TOTAL, value)), TOTAL)
    assert plain["stated_value"] == value                                                     # off: as today
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = [k for k in build(mfg, tables(tmp_path, ORDERS), text, [TOTAL, SUB], says(TOTAL, value)) if k["definition_id"]]
    assert [(k["definition_id"], k["stated_value"]) for k in got] == [(SUB, value)]
    assert "label_names_sibling" in got[0]["notes"]["guards"]


def test_f5_a_value_labelled_total_due_stays_and_a_taken_sibling_withdraws_the_link(r2off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    got = only(build(mfg, tables(tmp_path, ORDERS), "The total due is 806.2326 USD.", [TOTAL, SUB], says(TOTAL, "806.2326")),
               TOTAL)
    assert got["stated_value"] == "806.2326"
    both = build(mfg, tables(tmp_path, ORDERS), "The subtotal is 713.796 USD.", [TOTAL, SUB],
                 lambda d: reply(lk(SUB, "713.796", "USD"), lk(TOTAL, "713.796", "USD")))
    assert [(k["definition_id"], k["stated_value"]) for k in both if k["definition_id"]] == [(SUB, "713.796")]
