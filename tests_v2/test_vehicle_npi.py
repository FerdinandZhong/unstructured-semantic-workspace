"""The `vehicle-npi` dataset (plan 2026-12-11): registration, model, table row counts and pack integrity. Offline."""

import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from semantic_pipeline_v2 import access, embedding_cache, foundation, ontology, workspace, workspace_server

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "demo_data/vehicle_npi"
DATASET = "vehicle-npi"
# Rows of the `atlas-v2` revision (snapshot snap-9a19c5496139b24c): six lists of the snapshot, then the two SQLite
# tables filtered to that snapshot id (24 test results, 30 risk scores). One program row.
ROW_COUNTS = {"program": 1, "requirement": 30, "design_spec": 30, "bom_item": 48, "supplier": 5,
              "test_plan": 24, "test_result": 24, "design_risk_score": 30}
REFERENCE_ROWS = 11    # the bundled published study (external, CC BY 3.0)
LINKS_SHA256 = "85d97ab2a1ac34bca784d0c9d70d95494273d2a0151246d8b4ec969573badf0f"   # answer key: only hashed, never read
DOCUMENTS = {"ATLAS-ZH-01": "e500bf1ada0ff6dd8e785227e1c2ac9f4797b6197fd5ac83abf5f1705961e414",
             "ATLAS-ZH-02": "b96fdc197c1ad1d2d41dcec4e82ce6d196e67dbd348486c8b3f2fc942729c5c3",
             "ATLAS-ZH-03": "8d8c5452b053e6d34af45209624b66beff6484d36b622cebc88bb5c11180a4e6"}
MORE_DOCUMENTS = {"ATLAS-ZH-04": "c215567cb4ec104a79abac3eb0c4d6f2903ceb57907b12cc0c4300aa96b7f906",
                  "ATLAS-ZH-05": "891e235a803b55fb9716e27d7b4870e8954a57e8e82bf72b7e290c1401648e82",
                  "ATLAS-ZH-06": "2976a7a53df7e74880a315eca38bd0951e3c59aae851bb9d085f15bbdfafdce5",
                  "ATLAS-ZH-07": "9dfba846cb005d9b5ed97513f829aef84df810ad961ddbac5e3cb80c8a679fa5"}
LINKS_MORE_SHA256 = "7fd4ff623c6add2c1e41254d1e8f6b0edc5534c2a7eb85be2094cfdb2cbe2a10"   # answer key: only hashed, never read


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_dataset_is_listed_and_granted():
    assert DATASET in workspace.DATASETS
    accounts = {user: (role, datasets) for user, _, role, datasets in access.ACCOUNTS}
    assert DATASET in accounts["admin"][1]
    assert accounts["vehicle_npi_reader"] == ("reader", (DATASET,))
    assert workspace_server.FACT_FOLDERS[DATASET] == PACK / "data/csv"
    assert DATASET in foundation.PACKS and DATASET in foundation.MODELS and DATASET in foundation.DATA
    assert DATASET in ontology.MODELS
    assert (ROOT / foundation.MODELS[DATASET]).is_file() and (ROOT / ontology.MODELS[DATASET]).is_file()
    assert all(path.is_file() for path in foundation.files(DATASET))


def test_model_loads_with_nine_datasets():
    record = workspace.load_workspace(DATASET)
    structured = record["knowledge"]["structured"]
    assert len(structured["datasets"]) == 9 and record["catalog"]["tableCount"] == 9
    assert len(structured["relationships"]) == 8 and len(structured["metrics"]) == 7
    assert record["catalog"]["fieldCount"] == len(structured["fields"])
    assert all(item["id"].startswith(DATASET + ":") for item in structured["fields"])


def test_eight_tables_report_row_counts_for_atlas_v2():
    imported = workspace.load_workspace(DATASET)["knowledge"]["structured"]["structuredImport"]
    counts = {table["name"]: table["rowCount"] for table in imported["tables"]}
    assert {name: counts[name] for name in ROW_COUNTS} == ROW_COUNTS
    assert counts["reference_experiment"] == REFERENCE_ROWS
    assert imported["status"] == "available" and imported["tableCount"] == 9
    # the two SQLite tables and the snapshot carry no other revision
    for name, expected in ROW_COUNTS.items():
        with (PACK / "data/csv" / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            assert sum(1 for _ in csv.DictReader(stream)) == expected
    with (PACK / "data/csv/program.csv").open(encoding="utf-8", newline="") as stream:
        assert [row["program_id"] for row in csv.DictReader(stream)] == ["PACK-ATLAS-01@atlas-v2"]


def test_registry_and_documents_match_the_files():
    registry = json.loads((PACK / "documents_zh/registry.json").read_text(encoding="utf-8"))
    assert {item["key"]: item["sha256"] for item in registry} == DOCUMENTS
    for item in registry:
        assert sha(PACK / "documents_zh" / item["path"]) == item["sha256"]
        assert item["label"] == "Synthetic" and item["kind"] == "synthetic-document"
    assert sha(PACK / "documents_zh/links.json") == LINKS_SHA256


def test_second_sample_registry_and_documents_match_the_files():
    registry = json.loads((PACK / "documents_zh/registry_more.json").read_text(encoding="utf-8"))
    assert {item["key"]: item["sha256"] for item in registry} == MORE_DOCUMENTS
    for item in registry:
        assert sha(PACK / "documents_zh" / item["path"]) == item["sha256"]
        assert item["label"] == "Synthetic" and item["kind"] == "synthetic-document"
    assert sha(PACK / "documents_zh/links_more.json") == LINKS_MORE_SHA256


def test_preparation_pins_the_model_and_records_no_approval():
    prep = json.loads((PACK / "semantics/preparation.json").read_text(encoding="utf-8"))
    assert prep["model_sha256"] == sha(PACK / "semantics/vehicle_npi.ossie.yaml")
    assert prep["human_approval"] == "not_recorded" and prep["helios_generation"] == "not_run"
    assert prep["producer"] == "authored demo model (Vehicle NPI blueprint 3bdc733)"
    bindings = json.loads((PACK / "semantics/bindings.json").read_text(encoding="utf-8"))
    fields = workspace.load_workspace(DATASET)["knowledge"]["structured"]["fields"]
    assert len(bindings) == len(fields)
    assert {item["state"] for item in bindings} == {"authored_demo_candidate"}


def test_pack_is_labelled_and_free_of_local_paths():
    source = json.loads((PACK / "metadata/source.json").read_text(encoding="utf-8"))
    assert source["label"].startswith("Synthetic") and "CC BY 3.0" in json.dumps(source)
    for path in (*PACK.glob("metadata/*.json"), *PACK.glob("semantics/*.json"), PACK / "documents_zh/registry.json"):
        assert "/Users/" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("module", ["concept_catalog", "concept_induction", "concept_gates"])
def test_cli_accepts_the_dataset(module):
    args = [sys.executable, "-B", "-m", f"semantic_pipeline_v2.{module}"]
    args += ["growth", "--help"] if module == "concept_gates" else ["--help"]
    out = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    assert DATASET in out.stdout


def test_embedding_cache_names_the_dataset():
    assert DATASET in embedding_cache.DEFINITION_DATASETS


def test_existing_datasets_keep_their_definition_counts():
    expected = {"financial-services": (13, 159, 17, 21, 28), "manufacturing": (25, 231, 34, 13, 30)}
    for name, counts in expected.items():
        record = workspace.load_workspace(name)
        structured = record["knowledge"]["structured"]
        assert (len(structured["datasets"]), len(structured["fields"]), len(structured["relationships"]),
                len(structured["metrics"]), len(record["sources"])) == counts


# ---- review round 1: UI route, fixture, admin grant migration (C1, C2) ----
import re

UI = ROOT / "docs/design/v2-workspace"


def test_ui_route_accepts_every_published_dataset_and_has_a_fixture():
    fixtures = (UI / "workspace-fixtures.js").read_text(encoding="utf-8")
    assert set(re.findall(r'^  "([\w-]+)": \{', fixtures, re.M)) == set(workspace.DATASETS)
    route = (UI / "workspace.js").read_text(encoding="utf-8")
    assert "['financial-services', 'manufacturing'].includes" not in route
    assert "prepared.has(id)" in route.split("function parseRoute")[1].split("function currentSources")[0]


def test_fixture_projection_survives_the_new_dataset():
    raw = (UI / "workspace-fixtures.js").read_text(encoding="utf-8").strip()
    fixtures = json.loads(raw[len("const workspaceDatasets ="):-1])
    projected = access.project_fixtures(fixtures, {"datasets": [DATASET], "withheld": set()})
    assert projected[DATASET]["name"] == "Vehicle NPI" and "definitions" in projected[DATASET]


def test_admin_grant_migration_is_keyed_and_runs_once(tmp_path):
    import os
    if not os.environ.get("V2_PG_BIN"):
        pytest.skip("set V2_PG_BIN")
    grant = "SELECT count(*) FROM v2_demo_grants WHERE user_id = 'admin' AND dataset = 'vehicle-npi';"
    with workspace.review_database(tmp_path / "state", Path(os.environ["V2_PG_BIN"])) as database:
        access.initialize_access(database)
        assert database.sql(grant) == "1"                      # a new database has the grant
        # an existing database from before this dataset: admin exists, no grant, no migration record
        database.sql("DELETE FROM v2_demo_grants WHERE user_id = 'admin' AND dataset = 'vehicle-npi';")
        database.sql("DROP TABLE v2_demo_migrations;")
        access.initialize_access(database)
        assert database.sql(grant) == "1"                      # the migration adds only this grant
        assert database.sql("SELECT count(*) FROM v2_demo_grants WHERE user_id = 'admin';") == "3"
        assert database.sql("SELECT count(*) FROM v2_demo_migrations;") == "1"
        database.sql("DELETE FROM v2_demo_grants WHERE user_id = 'admin' AND dataset = 'vehicle-npi';")
        access.initialize_access(database)
        access.initialize_access(database)
        assert database.sql(grant) == "0"                      # a deletion after the migration stays deleted
        assert database.sql("SELECT count(*) FROM v2_demo_migrations;") == "1"


# ---- C3: the entity-key rule also reads snake_case key columns ----
def _key_snapshot(dataset):
    from semantic_pipeline_v2 import key_match
    from semantic_pipeline_v2.evidence_links import EntityKeys
    k = EntityKeys(workspace.load_workspace(dataset))
    return k, {"keys": k.keys, "children": {t: [list(x) for x in v] for t, v in sorted(k.children.items())},
               "domains": [list(x) for x in key_match.domains(k)], "single_key": k.single_key,
               "labels": [[t, c, s.pattern if s else None, w.pattern if w else None] for t, c, s, w in k._label_patterns()]}


@pytest.mark.parametrize("dataset", ["financial-services", "manufacturing"])
def test_snake_case_rule_leaves_the_frozen_datasets_exactly_unchanged(dataset):
    baseline = json.loads((ROOT / "tests_v2/fixtures/entity_keys_baseline.json").read_text(encoding="utf-8"))[dataset]
    assert json.loads(json.dumps(_key_snapshot(dataset)[1])) == baseline    # recorded before the change


def test_vehicle_npi_has_record_keys_for_snake_case_models():
    keys, _ = _key_snapshot(DATASET)
    assert keys.keys["supplier"] == ["supplier_id"] and keys.keys["bom_item"] == ["part_id"]
    assert keys.keys["program"] == ["program_id"] and keys.keys["design_risk_score"] == ["id"]
    assert keys.keys["test_result"] == ["result_id"] and keys.keys["requirement"] == ["req_id"]
    assert "source_id" in keys.keys["reference_experiment"]
    assert ("bom_item", "supplier_id", "supplier", "supplier_id") in [
        (t, c, *keys._canon(p, k)) for t, rows in keys.children.items() for c, p, k in rows]


def test_chinese_contract_style_passage_resolves_to_rows(monkeypatch):
    from semantic_pipeline_v2 import foundation as fd
    monkeypatch.setenv("V2_FOUNDATION", "1")
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    keys, _ = _key_snapshot(DATASET)
    keys.foundation = fd.load(DATASET)
    text = ("第三条 卖方供应商代码 SUP-02，零件号 BOM-ATLAS-01-01，每套数量 1，单价（美元）39.80。"
            "交货期自下单之日起 45 日。")
    found = {item["key"] for item in keys.chunk_keys(text)}
    assert {"supplier.supplier_id=SUP-02", "bom_item.part_id=BOM-ATLAS-01-01"} <= found
    assert not any("SUP-03" in key or "SUP-01" in key for key in found)
    assert keys.resolve("supplier", text) == "supplier.supplier_id=SUP-02"
    assert keys.resolve("bom_item", text) == "bom_item.part_id=BOM-ATLAS-01-01"
    assert [f[2] for f in keys.stated(text)].count("SUP-02") == 1


# ---- M5: the builder ----
BUILDER = PACK / "scripts/build_pack.py"


def _builder(*extra):
    import os
    blueprint, contracts = os.environ.get("V2_NPI_BLUEPRINT"), os.environ.get("V2_NPI_CONTRACTS")
    if not (blueprint and contracts):
        pytest.skip("set V2_NPI_BLUEPRINT and V2_NPI_CONTRACTS to rebuild the pack")
    return subprocess.run([sys.executable, "-B", str(BUILDER), "--blueprint", blueprint, "--contracts", contracts, *extra],
                          capture_output=True, text=True)


def test_builder_pins_the_snapshot_and_opens_sqlite_immutable():
    text = BUILDER.read_text(encoding="utf-8")
    prep = json.loads((PACK / "semantics/preparation.json").read_text(encoding="utf-8"))
    assert "mode=ro&immutable=1" in text
    assert f'SNAPSHOT_SHA = "{prep["snapshot_sha256"]}"' in text
    assert set(prep["inputs"]) >= {"npi.ossie.yaml", "npi_ontology.yaml", "npi_model.mapping.yaml", "atlas-v2.json"}


def test_builder_check_passes_and_reports_extra_files(tmp_path):
    ok = _builder("--check")
    assert ok.returncode == 0 and "CHECK PASSED" in ok.stdout
    import shutil
    copy = tmp_path / "pack"
    shutil.copytree(PACK, copy)
    (copy / "data/csv/stray.csv").write_text("a\n1\n")
    bad = _builder("--check", "--out", str(copy))
    assert bad.returncode == 1 and "data/csv/stray.csv" in bad.stdout


# ---- round 2: the live model is the base model plus a business-semantics overlay (as manufacturing and finance) ----
import importlib.util

import yaml

BASE_MODEL_SHA256 = "61d5c518d6a6e32d1cb128333fad9c49390fc2a79a5dba602f166dbf8173b596"   # blueprint npi.ossie.yaml
SEMANTICS = PACK / "semantics"
_spec = importlib.util.spec_from_file_location("enrich_ossie_npi", ROOT / "demo_data/enrich_ossie.py")
enrich_ossie = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(enrich_ossie)


def _load(name):
    return yaml.safe_load((SEMANTICS / name).read_text(encoding="utf-8"))


def test_base_copy_is_the_blueprint_model_byte_for_byte():
    assert sha(SEMANTICS / "vehicle_npi.base.ossie.yaml") == BASE_MODEL_SHA256
    prep = json.loads((SEMANTICS / "preparation.json").read_text(encoding="utf-8"))
    assert prep["base_model_sha256"] == BASE_MODEL_SHA256
    assert prep["overlay_sha256"] == sha(SEMANTICS / "semantics_overlay.yaml")
    assert prep["model_sha256"] == sha(SEMANTICS / "vehicle_npi.ossie.yaml") != BASE_MODEL_SHA256


def test_workspace_model_passes_the_project_lint():
    assert enrich_ossie.lint(_load("vehicle_npi.ossie.yaml")) == []


def test_enrichment_is_reproducible_and_the_live_model_is_a_fixpoint():
    base, overlay, live = _load("vehicle_npi.base.ossie.yaml"), _load("semantics_overlay.yaml"), _load("vehicle_npi.ossie.yaml")
    first = enrich_ossie.render(enrich_ossie.enrich(base, overlay))
    assert first == enrich_ossie.render(enrich_ossie.enrich(base, overlay))
    assert first.encode("utf-8") == (SEMANTICS / "vehicle_npi.ossie.yaml").read_bytes()
    assert enrich_ossie.enrich(live, overlay) == live
    assert [d["name"] for d in live["datasets"]] == [d["name"] for d in base["datasets"]]
    assert [m["name"] for m in live["metrics"]] == [m["name"] for m in base["metrics"]]
    assert live["relationships"] == base["relationships"]


def test_other_models_are_untouched_by_this_work():
    for name, rel in (("financial-services", "demo_data/finance/finance.ossie.yaml"),
                      ("manufacturing", "demo_data/manufacturing/semantics/manufacturing.ossie.yaml")):
        assert enrich_ossie.lint(yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))) == []


def test_semantic_store_accepts_the_workspace_model(tmp_path):
    import os
    if not os.environ.get("V2_PG_BIN"):
        pytest.skip("set V2_PG_BIN")
    from semantic_pipeline_v2._pilot_postgres import PilotPostgres
    from semantic_pipeline_v2.semantic_store import SemanticStore
    record = workspace.load_workspace(DATASET)
    source = next(s for s in record["sources"] if s["id"] == record["knowledge"]["structured"]["modelSource"])
    with PilotPostgres.start(Path(os.environ["V2_PG_BIN"])) as database:
        SemanticStore(database).import_ossie(DATASET, ROOT / source["citation"]["path"])
        assert int(database.sql("SELECT count(*) FROM v2_concept WHERE dataset = 'vehicle-npi';")) >= 9


# ---- decision B: approved foundation additions for the Part concept ----
GIVEN_ONTOLOGY_SHA256 = "2e5deab36582c8e860b09e6e60ed21643b3ea6e326dcbbeb866014e98262de0f"   # blueprint npi_ontology.yaml, corrected 15 December 2026 (see build_pack.py PINS)
GIVEN_MAPPING_SHA256 = "e3ca66b4c8e17a6526924d74ced2be2e25a69e82e652b4c55a446cce38b337f8"     # blueprint npi_model.mapping.yaml, corrected the same day
APPROVED = PACK / "ontology/foundation_additions_vehicle-npi.approved.yaml"
PART_ADDED = {"bom_item.unit_cost", "bom_item.qty", "bom_item.name"}


def _foundation(monkeypatch, dataset=DATASET):
    from semantic_pipeline_v2 import foundation as fd
    monkeypatch.setenv("V2_FOUNDATION", "1")
    return fd.load(dataset)


def test_given_foundation_files_are_the_corrected_blueprint_files_byte_for_byte():
    assert sha(PACK / "ontology/vehicle_npi_ontology.yaml") == GIVEN_ONTOLOGY_SHA256
    assert sha(PACK / "ontology/vehicle_npi_model.mapping.yaml") == GIVEN_MAPPING_SHA256


def test_approved_additions_hold_only_the_three_part_fields_in_the_proposals_shape():
    from semantic_pipeline_v2 import foundation as fd
    text = APPROVED.read_text(encoding="utf-8")
    assert "approved by the user on 11 december 2026" in text.lower() and "synthetic" in text.lower()
    onto, mapping = list(yaml.safe_load_all(text))
    assert [c["concept"] for c in onto["ontology"]] == ["Part"]
    assert {r["name"] for r in onto["ontology"][0]["relationships"]} == {"name", "qty", "unit_cost"}
    assert [cm["concept"] for cm in mapping["concept_mappings"]] == ["Part"]
    children = mapping["concept_mappings"][0]["link_mappings"][0]["children"]
    assert {c["object_mapping"]["expression"] for c in children} == PART_ADDED
    # the same entries the checking tool proposes (value types chosen by `proposals`), nothing hand-edited
    given = fd.Foundation(*(yaml.safe_load(p.read_text(encoding="utf-8")) for p in fd.files(DATASET)))
    model = yaml.safe_load((ROOT / fd.MODELS[DATASET]).read_text(encoding="utf-8"))
    p_onto, p_mapping = fd.proposals(DATASET, model, given, fd.check(DATASET, model, given, ROOT / fd.DATA[DATASET]))
    keep = lambda rels: [r for r in rels if r["name"] in {"name", "qty", "unit_cost"}]   # noqa: E731
    part = next(c for c in p_onto["ontology"] if c["concept"] == "Part")
    assert onto["ontology"][0]["relationships"] == keep(part["relationships"])
    pm = next(cm for cm in p_mapping["concept_mappings"] if cm["concept"] == "Part")["link_mappings"][0]["children"]
    assert children == [c for c in pm if c["relationship"] in {"name", "qty", "unit_cost"}]


def test_part_offer_includes_the_three_approved_fields(monkeypatch):
    found = _foundation(monkeypatch)
    assert PART_ADDED <= set(found.offered_fields("Part"))
    assert {"bom_item.part_id", "bom_item.spec_id", "bom_item.supplier_id", "bom_item.mass_kg"} <= set(found.offered_fields("Part"))


def test_a_proposed_file_is_never_read(monkeypatch, tmp_path):
    from semantic_pipeline_v2 import foundation as fd
    for name in ("vehicle_npi_ontology.yaml", "vehicle_npi_model.mapping.yaml"):
        shutil_copy(PACK / "ontology" / name, tmp_path / name)
    shutil_copy(APPROVED, tmp_path / "foundation_additions_vehicle-npi.proposed.yaml")
    monkeypatch.setenv("V2_FOUNDATION", "1")
    assert "bom_item.unit_cost" not in fd.load(DATASET, tmp_path).offered_fields("Part")
    shutil_copy(APPROVED, tmp_path / "foundation_additions_vehicle-npi.approved.yaml")
    assert "bom_item.unit_cost" in fd.load(DATASET, tmp_path).offered_fields("Part")


def shutil_copy(source, target):
    import shutil
    shutil.copyfile(source, target)


@pytest.mark.parametrize("dataset", ["financial-services", "manufacturing"])
def test_other_foundations_are_exactly_unchanged(monkeypatch, dataset):
    baseline = json.loads((ROOT / "tests_v2/fixtures/foundation_baseline.json").read_text(encoding="utf-8"))[dataset]
    found = _foundation(monkeypatch, dataset)
    now = {"bound": found.bound,
           "entities": {k: {"identify_by": v["identify_by"], "rels": v["rels"]} for k, v in found.entities.items()},
           "offered": {e: found.offered_fields(e) for e in sorted(found.bound)}}
    assert json.loads(json.dumps(now)) == baseline


def test_a_self_written_price_passage_is_offered_the_unit_cost(monkeypatch):
    for key, value in {"V2_FOUNDATION": "1", "V2_RECORD_KEYS": "1", "V2_ZH_LINKING": "1", "V2_LINK_FIXES": "1",
                       "V2_LINK_P2": "1", "V2_AMENDMENTS": "1", "V2_FORM_FIELDS": "1", "V2_PROSE_PASS": "1",
                       "V2_LINK_VERIFY": "flag", "V2_ONTOLOGY": "1", "V2_ZH_SOURCES": "1", "V2_DOC_CONCEPTS": "1",
                       "V2_TURN_PASSAGES": "1"}.items():
        monkeypatch.setenv(key, value)
    from semantic_pipeline_v2 import foundation as fd
    from semantic_pipeline_v2.evidence_links import EntityKeys, interpret_items
    from semantic_pipeline_v2.interpreter import InterpreterError
    from semantic_pipeline_v2.path1 import Path1Mapper

    class Recorder:
        available, model, groups, coverage, verify, shortlist_max = True, "fake", False, False, "", 8
        seen = []
        interpret_batch = None

        def _ask(self, system, user, **kw):
            return '{"entity": null}'

        def interpret(self, passage, context, cards, **kw):
            self.seen.append(sorted(f"{c['dataset']}/{c['name']}" for c in cards if c.get("kind") == "field"))
            raise InterpreterError("recorder")

        def shortlist(self, *a, **k):
            raise InterpreterError("recorder")

    ws = workspace.load_workspace(DATASET)
    keys, mapper, recorder = EntityKeys(ws), Path1Mapper(ws, None), Recorder()
    keys.foundation = fd.load(DATASET)
    text = "补充协议 零件编号 BOM-ATLAS-01-01 供应商编号 SUP-02\n单价（美元）: 38.10\n数量（每套）: 1\n零件名称: 组件甲"
    interpret_items(mapper, recorder, keys, [{"text": text, "context": "采购合同补充协议", "source_kind": "pdf",
                                              "spoken": False, "element_kind": "text"}])
    assert recorder.seen and {"bom_item/unit_cost", "bom_item/qty", "bom_item/name"} <= set(recorder.seen[0])
