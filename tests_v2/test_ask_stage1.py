"""Stage 1 of the post-demo review (docs/plans/2026-11-25-v2-ontology-ask-review.md, W1): Ask uses what it already knows.
Fake model, real SQL. Each test states one general mechanism; the shapes are the raw plans of the live cases E1, E4,
E5, A-1 and A-2 (port 8291, 25 November 2026), with synthetic documents."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import ask_verify as av
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import ADMIN, FIN, MFG, Index, plan
from test_answer_verify import Chat, read

CUSTOMERS = "metric/customers_on_business_date"
PRIVATE = {"field": "field/Customers/CustomerSegment", "value": "Private"}


class Missing(Index):
    """A search that misses the passages of `missed` unless every other source is excluded (a scoped search finds them)."""

    def __init__(self, docs, missed):
        super().__init__(docs)
        self.missed = set(missed)

    def search(self, datasets, query, vector, exclude_sources=(), limit=20):
        rows = [r for r in self.rows if r["source_id"] not in exclude_sources]
        scoped = {r["source_id"] for r in rows} <= self.missed
        return {"rows": [r for r in rows if scoped or r["source_id"] not in self.missed], "mode": "keyword"}


class Reader:
    """Plans in order; the reader copies `value` from the first offered clause that holds it, else finds nothing."""

    def __init__(self, plans, value):
        self.plans, self.value, self.calls = list(plans), value, []

    def complete(self, system, user):
        self.calls.append((system, user))
        if system == ap.PLAN_SYSTEM:
            return json.dumps(self.plans.pop(0))
        data = json.JSONDecoder().raw_decode(user)[0]      # a reply sent back carries a note after the JSON
        n = next((c["n"] for c in data.get("CLAUSES", ()) if self.value in c["text"]), None)
        return json.dumps({"found": [{"need": 1, "clause": n, "value": self.value if n else None}], "supporting": [], "summary": ""})


def _ws(dataset, docs, titles=None):
    ws = load_workspace(dataset)
    return {**ws, "sources": [*ws["sources"], *({"id": s, "title": (titles or {}).get(s, s), "kind": "synthetic-document"} for s in docs)]}


def answer(dataset, question, chat, docs, *, titles=None, index=None, links=(), catalog=None, pg=None, **kw):
    ws = _ws(dataset, docs, titles)
    return ap.answer(question, ws, ADMIN(dataset), database=pg, chunks=index or Index(docs), links=lambda: list(links),
                     entity_keys=EntityKeys(ws), chat=chat, catalog=catalog, **kw)


# ---------------------------------------------------------------- T1.1 a document the question names is a hard scope

CONTRACT = {"addendum": "The synthetic warranty lasts 24 months from documented customer acceptance.",
            "contract": "名称: Touring-1000 Blue, 46\n\n## 十五、质量保证期\n\n标的物经买受人检验合格后，质量保证期为12个月。质量保证期内产品出现问题免费解决。\n\n"
                        "## 十六、违约责任\n\n出卖人逾期交货的，应当每日支付违约金。"}
TITLES = {"addendum": "Warranty addendum", "contract": "MFG-ZH-01.pdf"}
WARRANTY = {"need": "warranty period for MFG-ZH-01 Touring-1000 Blue, 46", "type": "text", "party": None, "required": True}


def test_t1_1_a_document_the_question_names_by_file_name_is_read_even_when_the_planner_names_another(answer_pg):
    chat = Reader([plan(answer="text", document="Warranty addendum", evidence=[WARRANTY])], "12个月")
    result = answer(MFG, "What is the product warranty period for MFG-ZH-01 Touring-1000 Blue, 46?", chat, CONTRACT,
                    titles=TITLES, index=Missing(CONTRACT, ["contract"]), pg=answer_pg)
    assert result["status"] == "answered" and result["conclusion"] == "12个月", result.get("reason")
    assert {c["title"] for c in result["citations"]} == {"MFG-ZH-01.pdf"}, result["citations"]
    assert result["plan"]["document"] == "MFG-ZH-01.pdf"      # the planner's other title never stands
    offered = [c["source"] for s, u in chat.calls if s != ap.PLAN_SYSTEM for c in json.JSONDecoder().raw_decode(u)[0]["CLAUSES"]]
    assert offered and set(offered) == {"MFG-ZH-01.pdf"}, offered      # nothing outside the named document is read


def test_t1_1_a_title_of_one_common_word_names_no_document(answer_pg):
    docs = {"memo": "The synthetic warranty lasts 24 months from documented customer acceptance."}
    ctx = ap._Ctx("What is the warranty period?", _ws(MFG, docs, {"memo": "Warranty"}), ADMIN(MFG), None, None, None, None, None, None, None)
    ctx.typed = ctx.question
    assert ap._named_documents(ctx, ctx.question) == []
    ctx.ws["sources"][-1]["title"] = "Supplier warranty memo"
    assert ap._named_documents(ctx, "What does the supplier warranty memo say?") == ["memo"]


# ---------------------------------------------------------------- T1.2 passages linked to a matched concept are read first

TERMS = {"terms": "Section 9. Coverage: the supplier repairs defects free of charge for 36 months.",
         "brochure": "Our warranty period promise: quality you can trust, every warranty period, every bike."}


def _concept(chunks):
    return {"id": "doc:warranty-duration", "label": "warranty duration", "synonyms": ["warranty period"], "status": "corrected",
            "links": [], "evidence": {"chunks": [c for c, _ in chunks], "refs": [{"chunkId": c, "sourceId": s} for c, s in chunks]}}


def test_t1_2_a_passage_linked_to_the_matched_concept_is_offered_first(answer_pg):
    need = {"need": "warranty period", "type": "text", "party": None, "required": True}
    chat = Reader([plan(answer="text", evidence=[need])], "36 months")
    catalog = {"release": {"version": 1, "catalogVersion": "c"}, "concepts": [_concept([("c-terms", "terms")])]}
    result = answer(MFG, "What is the warranty period?", chat, TERMS, index=Missing(TERMS, ["terms"]), catalog=catalog, pg=answer_pg)
    offered = [c["text"] for s, u in chat.calls if s != ap.PLAN_SYSTEM for c in json.JSONDecoder().raw_decode(u)[0]["CLAUSES"]]
    assert offered and "36 months" in offered[0], offered
    assert result["status"] == "answered" and result["conclusion"] == "36 months", result.get("reason")
    concept = result["semantics"]["concepts"][0]
    assert concept["id"] == "doc:warranty-duration" and concept["used"] is True      # T1.6: it limited the retrieval


def test_t1_2_a_concept_passage_outside_the_named_document_is_not_read(answer_pg):
    docs = {**CONTRACT, "terms": TERMS["terms"]}
    chat = Reader([plan(answer="text", evidence=[WARRANTY])], "12个月")
    catalog = {"release": None, "concepts": [_concept([("c-terms", "terms")])]}
    result = answer(MFG, "What is the warranty period in MFG-ZH-01?", chat, docs, titles=TITLES, catalog=catalog,
                    index=Missing(docs, ["contract"]), pg=answer_pg)
    offered = [c["source"] for s, u in chat.calls if s != ap.PLAN_SYSTEM for c in json.JSONDecoder().raw_decode(u)[0]["CLAUSES"]]
    assert set(offered) == {"MFG-ZH-01.pdf"} and result["conclusion"] == "12个月", (offered, result.get("reason"))


# ---------------------------------------------------------------- T1.3 existence questions

E4 = plan(measure="field/Customers/CustomerID", aggregate="value", answer="boolean", combine=None, order=None, limit=None,
          filters=[{"field": "field/Customers/CustomerID", "value": "customer 3"}])


def test_t1_3_a_name_the_data_does_not_hold_is_said_with_the_nearest_attribute_and_never_filters_the_id(answer_pg):
    chat = Reader([E4, E4], "")
    result = answer(FIN, 'is there a customer named "customer 3"?', chat, {}, pg=answer_pg)
    assert result["status"] == "refused" and not result["facts"], result
    assert "no customer name" in result["reason"] and "Customer ID" in result["reason"], result["reason"]
    assert not any(s == ap.PLAN_SYSTEM for s, _ in chat.calls)     # no plan: an ID is never filtered with a name


@pytest.mark.parametrize("name,yes", [("A Bike Store", True), ("a bike store", True), ("Nowhere Cycles Ltd", False)])
def test_t1_3_an_existence_question_answers_yes_or_no_and_says_what_was_checked(answer_pg, name, yes):
    chat = Reader([], "")
    result = answer(MFG, f"Is there a store named {name}?", chat, {}, pg=answer_pg)
    assert result["status"] == "answered" and result["conclusion"] is yes, result
    assert "store name" in result["summary"].lower() and "values" in result["summary"], result["summary"]   # what was checked
    assert not chat.calls


# ---------------------------------------------------------------- T1.4 a filter value is checked against its field

def test_t1_4_a_value_the_question_states_is_still_made_up_when_its_field_does_not_hold_it(answer_pg):
    ws = load_workspace(FIN)
    ctx = ap._Ctx('is there a customer named "customer 3"?', ws, ADMIN(FIN), answer_pg, None, None, EntityKeys(ws), None, None, None)
    ctx.before = {}
    parts = ap._plan_parts(ctx, {**E4, "filters": [{"field": "field/Customers/CustomerID", "value": "customer 3"}]},
                           {"entities": [], "dates": {}, "numbers": {}})
    wanted = {"conditions": [{"text": 'named "customer 3"', "english": 'named "customer 3"'}], "measure": None}
    chat = Chat(matches=[{"matches": {"C1": [{"part": "F1", "value": "customer 3"}]}}])
    missing, made = av.gaps(chat, wanted, parts, ap._gap_words, ctx.question, ctx.question)
    assert [p["id"] for p in made] == ["F1"], (parts, made)
    held = ap._plan_parts(ctx, {**E4, "filters": [{"field": "field/Customers/CustomerID", "value": "CUST00003"}]},
                          {"entities": [], "dates": {}, "numbers": {}})
    chat = Chat(matches=[{"matches": {"C1": [{"part": "F1", "value": "CUST00003"}]}}])
    assert av.gaps(chat, {**wanted, "conditions": [{"text": "CUST00003", "english": "CUST00003"}]}, held, ap._gap_words,
                   "is there customer CUST00003?", "is there customer CUST00003?")[1] == []


# ---------------------------------------------------------------- T1.5 what the system adds is shown apart

def test_t1_5_the_latest_business_date_is_assumed_and_never_shown_as_asked(answer_pg):
    result = answer(FIN, "how many private banking customers?", Reader([plan(measure=CUSTOMERS, filters=[PRIVATE])], ""), {}, pg=answer_pg)
    assert result["status"] == "answered" and result["conclusion"] == 9, result.get("reason")
    assert result["assumed"] == ["No date was given, so the latest business date in the data was used: 6 November 2026."]
    assert not any("latest business date" in c for c in result.get("caveats") or [])
    fact = result["facts"][0]
    assert fact["assumed"] == {"BusinessDate": "2026-11-06"} and fact["filters"]["BusinessDate"] == "2026-11-06"
    assert "BusinessDate" not in json.dumps(result["plan"]["filters"])


# ---------------------------------------------------------------- T1.6 "used" means the concept limited the plan

CUSTOMER = {"id": "customer", "label": "Customer", "synonyms": ["client"], "status": "corrected",
            "links": [{"predicate": "closeMatch", "status": "proposed",
                       "definition_id": "financial-services:definition:finance_workbook_demo/field/Customers/CustomerID"}],
            "evidence": {"chunks": []}}


def test_t1_6_a_concept_whose_table_the_measure_counts_is_used(answer_pg):
    catalog = {"release": {"version": 5, "catalogVersion": "c"}, "concepts": [CUSTOMER]}
    result = answer(FIN, "How many customers are there?", Reader([plan(measure=CUSTOMERS)], ""), {}, catalog=catalog, pg=answer_pg)
    assert result["conclusion"] == 51 and result["semantics"]["concepts"][0]["used"] is True, result["semantics"]
    other = answer(FIN, "How many customers are there?", Reader([plan(measure="metric/active_accounts")], ""), {},
                   catalog=catalog, pg=answer_pg)
    assert other["semantics"]["concepts"][0]["used"] is False, other["semantics"]


# ---------------------------------------------------------------- T1.7 the passage check sees the linked records

CASINO = {"form": 'LegalName = "GREAT GAMBLER" IdNo = "CUST00003" InstitutionType = "CASO" reported by the casino operator',
          "letter": "The customer reported by the casino operator in this letter is identified by Customer ID only."}
KEYED = [{"source_id": "form", "chunk_id": "c-form", "status": "corrected", "notes": {"identityApproved": "Customers.CustomerID=CUST00003"},
          "entity_keys": [{"key": "Customers.CustomerID=CUST00003", "how": "stated"}]}]


def test_t1_7_the_passage_check_reads_the_linked_records_and_only_the_passages_that_state_the_answer(answer_pg, monkeypatch):
    monkeypatch.setenv("V2_ASK_VERIFY", "1")
    need = {"need": "name of the customer reported by the Casino operator", "type": "text", "party": None, "required": True}
    class Reads(Chat):        # the value from the clause that holds it; every other offered clause as supporting
        def complete(self, system, user):
            if system != ap.READ_SYSTEM:
                return super().complete(system, user)
            self.calls.append((system, user))
            clauses = json.JSONDecoder().raw_decode(user)[0]["CLAUSES"]
            n = next(c["n"] for c in clauses if "GREAT GAMBLER" in c["text"])
            return json.dumps({"found": [{"need": 1, "clause": n, "value": "GREAT GAMBLER"}],
                               "supporting": [c["n"] for c in clauses if c["n"] != n], "summary": ""})
    chat = Reads([plan(answer="text", evidence=[need])], [], [read(asks="document")], passages=[{"answers": True}])
    result = answer(FIN, "find the customer who was reported by the Casino operator", chat, CASINO, links=KEYED, pg=answer_pg)
    assert result["status"] == "answered" and result["conclusion"] == "GREAT GAMBLER", result.get("reason")
    sent = json.loads(chat.of(av.PASSAGE_SYSTEM)[0])
    assert [p["document"] for p in sent["passages"]] == ["form"], sent["passages"]
    assert sent["linked_records"] and all(r["filters"]["CustomerID"] == "CUST00003" for r in sent["linked_records"]), sent


# ---------------------------------------------------------------- the regression's build-time question (ex4-mfg-10)

def test_a_target_value_for_a_measure_is_a_question_not_the_write_targets():
    from semantic_pipeline_v2.ask_router import route
    asked = ("The specification sheet for the Road-250 Black, 48 sets a target for the build time. By how many days does "
             "the build time on the product record exceed that target?")
    assert route(asked, {"lastAnswer": None, "lastForm": None, "forms": []})["tool"] == "answer"
    assert route("Which target is configured?", {"lastAnswer": None, "lastForm": None, "forms": []})["tool"] == "connections"
