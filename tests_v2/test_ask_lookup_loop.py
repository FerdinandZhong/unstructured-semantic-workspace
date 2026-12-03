"""A5 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md: `lookup` is registered behind V2_ASK_ONTOLOGY (AO-12, AO-13,
AO-16). Scripted model (FunctionModel), fake database; no model call, no server."""
from pydantic_ai.models.function import FunctionModel
import pytest

from semantic_pipeline_v2 import ask_agent
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.ask_agent import loop
from test_ask_agent_loop import OK, Script, understood
from test_ask_lookup import ORDER, ROW, WANTED, FakeDB, _defs, session  # noqa: F401 - _defs is the autouse fixture

ANSWER = ("answer", {"value_from": "F1", "facts": ["F1", "F2", "F3"], "citations": [], "assumed": [],
                     "sentence": "Synthetic Vendor One; OVERSEAS - DELUXE; shipped on 2024-11-27."})


@pytest.fixture(autouse=True)
def _loop_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")


def tool_names(script):
    return {t.name for t in script.infos[1].function_tools}


class Seen(Script):
    def __call__(self, messages, info):
        self.infos = getattr(self, "infos", []) + [info]
        return super().__call__(messages, info)


def test_ao12_understand_lookup_answer_and_evaluator_are_four_model_requests():
    s = session(ORDER, FakeDB([ROW]))
    script = Seen(understood(concepts=["purchase order", "vendor"]),
                  ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": WANTED}), ANSWER, OK)
    out = loop.run(s, ORDER, [], model=FunctionModel(script))
    # A8 (2 December 2026): three attributes of one record carry no headline; the answer text leads (was: the vendor)
    assert out["kind"] == "answer" and out["conclusion"] is None and out["sentence"], out
    assert script.requests == 4 and out["usage"]["modelCalls"] == 4
    assert [f["path"] for f in out["facts"]] == WANTED and all(f["sql"] for f in out["facts"])
    assert "lookup" in tool_names(script)
    assert loop.LOOKUP_RULE in script.infos[1].instructions
    plans = s.checks and s.trace      # the evaluator saw the lookup among the plans run
    assert any(t["tool"] == "lookup" for t in plans)


def test_ao13_without_a_foundation_no_lookup_tool_and_the_instructions_are_today_s():
    s = session(ORDER, FakeDB([ROW]))
    s.foundation = None
    script = Seen(understood(concepts=["purchase order"]), ("refuse", {"reason": "scripted"}))
    loop.run(s, ORDER, [], model=FunctionModel(script))
    assert "lookup" not in tool_names(script) and script.infos[1].instructions == loop.LOOP


def test_ao16_the_switch_and_a_given_foundation_without_a_release_offer_the_given_paths_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
    monkeypatch.delenv("V2_FOUNDATION", raising=False)
    found = ask_agent.foundation_of("manufacturing", None)
    assert found is not None and "PurchaseOrder" in found.entities
    assert set(found.entities) == set(fd.load("manufacturing", environ={fd.SWITCH: "1"}).entities)


def test_a_release_with_a_mapped_added_entity_type_is_merged_and_one_without_a_mapping_is_not(monkeypatch):
    monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
    given = fd.load("manufacturing", environ={fd.SWITCH: "1"})
    added = {"concept": "Inspection", "type": "EntityType", "identify_by": ["nr"],
             "relationships": [{"name": "nr", "roles": [{"concept": "String"}], "multiplicity": "OneToOne"}]}
    release = {"ontology": {**given.ontology, "ontology": [*given.ontology["ontology"], added]}, "model_mapping": given.mapping}
    assert "Inspection" not in ask_agent.foundation_of("manufacturing", release).entities
    mapped = {**release, "model_mapping": {**given.mapping, "concept_mappings": [*given.mapping["concept_mappings"], {
        "concept": "Inspection", "object_mappings": [{"referent_mappings": [{"relationship": "nr", "expression": "Production_Product.ProductID"}]}]}]}}
    assert "Inspection" in ask_agent.foundation_of("manufacturing", mapped).entities


@pytest.mark.parametrize("value", ["", "0"])
def test_with_the_switch_unset_no_foundation_is_read(monkeypatch, value):
    monkeypatch.setenv("V2_ASK_ONTOLOGY", value)
    assert ask_agent.foundation_of("manufacturing", None) is None
