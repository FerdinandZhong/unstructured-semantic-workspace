"""Direct Ask path on `vehicle-npi` (13 December 2026): a ratio metric over two tables must not crash a plan that does not
name it (F1), and lowercase `name` columns identify records (F2). Scripted planner replies; private PostgreSQL; no network."""
import json
import os
from pathlib import Path

import pytest

from semantic_pipeline_v2 import answer_path as ap
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace

ROOT = Path(__file__).resolve().parents[1]
VEHICLE, FIN, MFG = "vehicle-npi", "financial-services", "manufacturing"
# `_name_columns` of the two older models, computed on the code before the F2 change (never edit to make a test pass)
FIN_NAMES = []
MFG_NAMES = [('Production_Document', 'DocumentNode', 'FileName'), ('Production_Location', 'LocationID', 'Name'), ('Person_Person', 'BusinessEntityID', 'FirstName'), ('Person_Person', 'BusinessEntityID', 'MiddleName'), ('Person_Person', 'BusinessEntityID', 'LastName'), ('Production_Product', 'ProductID', 'Name'), ('Production_ProductCategory', 'ProductCategoryID', 'Name'), ('Production_ProductModel', 'ProductModelID', 'Name'), ('Production_ProductSubcategory', 'ProductSubcategoryID', 'Name'), ('Production_ScrapReason', 'ScrapReasonID', 'Name'), ('Purchasing_ShipMethod', 'ShipMethodID', 'Name'), ('Sales_Store', 'BusinessEntityID', 'Name'), ('Production_UnitMeasure', 'UnitMeasureCode', 'Name'), ('Purchasing_Vendor', 'BusinessEntityID', 'Name')]


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    if not os.environ.get("V2_PG_BIN"):
        pytest.skip("set V2_PG_BIN to run the answer-path tests")
    from semantic_pipeline_v2._pilot_postgres import PilotPostgres
    from semantic_pipeline_v2.metric_sql import ensure_projections_loaded
    from semantic_pipeline_v2.semantic_store import SemanticStore

    with PilotPostgres.start(Path(os.environ["V2_PG_BIN"]), data_directory=tmp_path_factory.mktemp("vehicle_pg") / "pgdata") as db:
        store = SemanticStore(db)
        store.import_ossie(VEHICLE, ROOT / "demo_data/vehicle_npi/semantics/vehicle_npi.ossie.yaml")
        store.import_ossie(FIN, ROOT / "demo_data/finance/finance.ossie.yaml")
        store.import_ossie(MFG, ROOT / "demo_data/manufacturing/semantics/manufacturing.ossie.yaml")
        ensure_projections_loaded(db, VEHICLE, ROOT / "demo_data/vehicle_npi/data/csv")
        ensure_projections_loaded(db, FIN, ROOT / "demo_data/finance/local/finance_workbook")
        ensure_projections_loaded(db, MFG, ROOT / "demo_data/manufacturing/data/csv")
        yield db


class Script:
    def __init__(self, plans):
        self.plans, self.calls = list(plans), []

    def complete(self, system, user):
        self.calls.append((system, user))
        return json.dumps(self.plans.pop(0)) if system == ap.PLAN_SYSTEM and self.plans else json.dumps({"found": [], "supporting": [], "summary": ""})


def plan(**kw):
    base = {"measure": None, "aggregate": None, "entities": [], "filters": [], "time": [], "group_by": None, "answer": "number",
            "document": None, "evidence": [], "compare": None, "parties": [], "unsupported": None, "time_field": None}
    return {**base, **kw}


def ctx_of(pg, dataset, question=""):
    ws = load_workspace(dataset)
    admin = {"id": "a", "role": "admin", "datasets": [dataset], "withheld": []}
    return ap._Ctx(question, ws, admin, pg, None, None, EntityKeys(ws), None, None, None)


def ask(pg, question, script):
    ws = load_workspace(VEHICLE)
    admin = {"id": "a", "role": "admin", "datasets": [VEHICLE], "withheld": []}
    return ap.answer(question, ws, admin, database=pg, chunks=None, entity_keys=EntityKeys(ws), chat=script)


def test_count_plan_on_a_field_survives_the_ratio_metric(pg):
    reply = ask(pg, "How many items are rated as high risk?", Script([plan(
        measure="field/design_risk_score/id", aggregate="count", filters=[{"field": "field/design_risk_score/risk_band", "value": "HIGH"}])]))
    assert reply["status"] == "answered" and float(str(reply["conclusion"]).strip()) == 6


def test_metric_plan_survives_the_ratio_metric(pg):
    reply = ask(pg, "Which test results did not pass?", Script([plan(measure="metric/marginal_or_failed_tests")]))
    assert reply["status"] == "answered" and float(str(reply["conclusion"]).strip()) == 1


def test_names_resolve_on_lowercase_name_columns(pg):
    ctx = ctx_of(pg, VEHICLE, "What is the current stage of the Atlas Battery Pack project?")
    assert any(e["table"] == "program" and e["value"] == "PACK-ATLAS-01@atlas-v2" for e in ap._entities(ctx)[0])
    ctx = ctx_of(pg, VEHICLE, "What is the warranty period stipulated in the contract for Meridian Alloys?")
    assert any(e["table"] == "supplier" and e["value"] == "SUP-05" for e in ap._entities(ctx)[0])


def test_older_models_name_columns_are_unchanged(pg):
    assert ap._name_columns(ctx_of(pg, FIN)) == FIN_NAMES
    assert ap._name_columns(ctx_of(pg, MFG)) == MFG_NAMES
    for dataset in (FIN, MFG):
        columns = {f["name"].split("/")[1] for f in load_workspace(dataset)["knowledge"]["structured"]["fields"]}
        assert all(c.endswith("Name") for c in columns if ap._is_name_column(c))


def test_planner_is_offered_the_resolved_supplier(pg):
    script = Script([plan(answer="text", parties=["Meridian Alloys"])])
    ask(pg, "What is the warranty period stipulated in the contract for Meridian Alloys?", script)
    assert "SUP-05" in script.calls[0][1]      # entity-resolution level: no document index is built offline


# ---- round 2: A. a repeating `name` column names no record; B. a ratio over two tables cannot be computed

def test_only_unique_lowercase_name_columns_name_records(pg):
    names = ap._name_columns(ctx_of(pg, VEHICLE))
    assert ("program", "program_id", "name") in names and ("supplier", "supplier_id", "name") in names
    assert "bom_item" not in {t for t, _, _ in names}


def test_a_part_description_is_not_looked_up_as_a_record_name(pg):
    ctx = ctx_of(pg, VEHICLE, "What is SUP-05's current effective unit price for the Atlas cost module?")
    found, _ = ap._entities(ctx)
    assert not any(e["table"] == "bom_item" for e in found)
    ctx = ctx_of(pg, VEHICLE, "List the components of the driving range design")
    found, _ = ap._entities(ctx)
    assert not any(e["table"] == "bom_item" for e in found)


def test_a_plan_measuring_a_two_table_ratio_is_refused(pg):
    reply = ask(pg, "What is the bench margin of this test?", Script([plan(measure="metric/bench_measured_to_target")]))
    assert reply["status"] == "refused"


def test_a_concept_linked_to_a_two_table_ratio_does_not_crash_a_match(pg):
    ws = load_workspace(VEHICLE)
    full = {d["id"].split(":definition:", 1)[1].split("/", 1)[1]: d["id"]
            for d in ws["knowledge"]["structured"]["fields"] + ws["knowledge"]["structured"]["metrics"]}
    catalog = {"release": {"version": 1, "catalogVersion": "cat-1"}, "concepts": [{
        "id": "risky", "label": "high risk", "definition": "High risk.", "synonyms": [], "examples": [], "origin": "document",
        "type": "measure", "unit": None, "grain": None, "status": "corrected", "actor": "pipeline-b", "time": None,
        "broad": False, "level": "coarse", "parent": None,
        "links": [{"definition_id": full["metric/bench_measured_to_target"], "predicate": "exactMatch", "status": "proposed", "reason": "test"}],
        "evidence": {"chunks": [], "refs": []}}]}
    admin = {"id": "a", "role": "admin", "datasets": [VEHICLE], "withheld": []}
    script = Script([plan(measure="field/design_risk_score/id", aggregate="count",
                          filters=[{"field": "field/design_risk_score/risk_band", "value": "HIGH"}])])
    os.environ["V2_ASK_CATALOG"] = "published"
    try:
        reply = ap.answer("How many items are rated as high risk?", ws, admin, database=pg, chunks=None,
                          entity_keys=EntityKeys(ws), chat=script, catalog=catalog)
    finally:
        del os.environ["V2_ASK_CATALOG"]
    assert reply["status"] == "answered" and float(str(reply["conclusion"]).strip()) == 6


def test_a_column_that_cannot_be_read_names_no_record():
    """Review round 2: when the table's data cannot be read (no file, no such column, no value), the safe answer is the old
    rule, so a lowercase name column is NOT taken as a record name."""
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    ek = EntityKeys(load_workspace("vehicle-npi"))
    assert ek.is_unique("supplier", "name") is True
    assert ek.is_unique("bom_item", "name") is False
    assert ek.is_unique("no_such_table", "name") is False
    assert ek.is_unique("supplier", "no_such_column") is False
