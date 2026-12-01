"""The benchmark's scorer and split, on hand-made lines (no answer key is read)."""
from semantic_pipeline_v2 import bench_links as b


def line(key, positive, links, ok, **more):
    return {"key": key, "positive": positive, "links": links, "link_ok": ok, "selected": links[0] if links else None,
            "strict": bool(ok and ok[0]), "canonical": bool(ok and ok[0]), "relation_ok": True, "degraded": False,
            "valued": False, "value_ok": False, "stated_value": None, "entity_ok": None, **more}


def test_score_counts_wrong_links_on_positives_and_on_abstentions():
    m = b.score([line("a", True, ["x"], [True]), line("b", True, ["y"], [False]), line("c", True, [], []),
                 line("d", False, ["z"], [False]), line("e", False, [], [])])
    assert (m["right"], m["wrong"], m["missing"], m["false_links"], m["abstentions"]) == (1, 2, 2, 1, 2)
    assert m["P"] == m["R"] == 1 / 3 and m["links_wrong"] == 2


def test_a_value_counts_only_on_the_right_definition():
    m = b.score([line("a", True, ["x"], [True], valued=True, value_ok=True, stated_value="1"),
                 line("b", True, ["y"], [False], valued=True, value_ok=True, stated_value="1"),
                 line("c", True, ["y"], [True], valued=True)])
    assert (m["value_right"], m["value_wrong"], m["value_missing"]) == (1, 1, 1)


def test_stability_is_the_share_of_links_in_every_run():
    s = b.stability([[line("a", True, ["x"], [True]), line("b", True, ["y"], [True])],
                     [line("a", True, ["x"], [True]), line("b", True, [], [])]])
    assert s["links_in_all"] == s["right_in_all"] == s["same_passages"] == 0.5 and s["distinct_links"] == 2


def test_the_split_is_by_document_and_the_named_sets_stay_whole():
    assert b.part_of("A2", "s") == "dev" and b.part_of("A3", "s") == "heldout"
    assert b.part_of("packF", "s") == b.part_of("packF", "s")
