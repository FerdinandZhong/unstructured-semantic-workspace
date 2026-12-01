"""OF-46: the given ontology, read-only, for the Ontology tab of step 2 (GET /api/ontology)."""
import os
from pathlib import Path

import pytest

from semantic_pipeline_v2 import foundation, workspace
from semantic_pipeline_v2.ontology_view import ontology_view
from test_workspace import running_server

ON = {"V2_FOUNDATION": "1"}


def test_view_lists_entities_relationships_and_mapped_fields():
    view = ontology_view(foundation.load("manufacturing", environ=ON))
    assert view["empty"] is False and view["name"] == "manufacturing_ontology" and view["version"]
    entities = {e["name"]: e for e in view["entities"]}
    product = entities["Product"]
    assert product["description"] and product["identity"] == ["nr"]
    assert product["tables"] == ["Production_Product"]
    rels = {r["name"]: r for r in product["relationships"]}
    assert rels["number"]["entity"] is False and rels["number"]["target"] == "ProductNumber"
    assert rels["number"]["fields"] == ["Production_Product.ProductNumber"]
    assert rels["of_model"]["entity"] is True and rels["of_model"]["target"] == "ProductModel"
    assert rels["color"]["sentence"] == "Product has color Color"   # the ontology's own verbalizes text, braces removed
    assert entities["Contract"]["tables"] == []          # in the ontology, no table holds it
    assert entities["LateSalesOrder"]["extends"] == ["SalesOrder"]


def test_view_of_no_foundation_is_an_empty_state():
    assert ontology_view(None) == {"empty": True, "entities": []}
    view = ontology_view(foundation.load("financial-services", environ=ON))
    assert view["entities"] and any(e["tables"] for e in view["entities"])


def test_route_is_signed_in_dataset_scoped_and_read_only(tmp_path, monkeypatch):
    pg_bin = os.environ.get("V2_PG_BIN")
    if not pg_bin:
        pytest.skip("set V2_PG_BIN for private PostgreSQL integration tests")
    monkeypatch.setenv("V2_FOUNDATION", "1")
    with workspace.review_database(tmp_path / "s", Path(pg_bin)) as database, running_server(database) as call:
        status, body = call("GET", "/api/ontology?dataset=manufacturing")
        assert status == 200 and any(e["name"] == "Product" for e in body["entities"])
        assert call("GET", "/api/ontology")[0] == 400
        assert call("GET", "/api/ontology?dataset=nope")[0] == 403
        assert call("POST", "/api/ontology", {"dataset": "manufacturing"})[0] in (403, 404)
        monkeypatch.setenv("V2_FOUNDATION", "0")
        assert call("GET", "/api/ontology?dataset=manufacturing") == (200, {"empty": True, "entities": []})
    with workspace.review_database(tmp_path / "t", Path(pg_bin)) as database, \
            running_server(database, bootstrap=False) as call:
        assert call("GET", "/api/ontology?dataset=manufacturing")[0] == 401


def test_the_concepts_tab_is_named_for_the_concept_catalog_it_shows():
    ui = Path(__file__).resolve().parents[1] / "docs/design/v2-workspace"
    code = (ui / "knowledge.js").read_text()
    assert "['ontology', 'Concept catalog']" in code            # same route (#.../knowledge/ontology), new label
    assert "t(ontology ? 'Concept catalog'" in code and "'Domain ontology'" not in code   # the panel heading says it too
    assert '"Concept catalog": "概念目录"' in (ui / "i18n/zh-CN.shell.js").read_text()
