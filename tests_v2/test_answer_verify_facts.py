"""The passage check and table facts (25 November 2026). A document answer is checked against its passage even when a
linked record is shown under it. An answer whose value comes from a planned table fact is not: its passage only names the
record. And "the revised committed date" names no party."""
import semantic_pipeline_v2.answer_path as ap
from test_answer_plan import FIN, plan
from test_answer_round5 import CASINO, CASINO_Q, KEYED, NAME
from test_answer_verify import CUSTOMERS, PRIVATE, Chat, ask, on, read  # noqa: F401

FOUND = {"found": [{"need": 1, "clause": 1, "value": "GREAT GAMBLER"}], "supporting": [], "summary": ""}


def casino(pg, live, passages, links=()):
    chat = Chat([live], [FOUND], [read(asks="document")], passages=passages)
    return ask(pg, FIN, CASINO_Q, chat, {"form": CASINO["form"]}, links=lambda: list(links)), chat


def test_a_document_answer_with_a_linked_record_is_still_checked_against_its_passage(answer_pg, on):
    result, _ = casino(answer_pg, plan(answer="text", evidence=[NAME]), [{"answers": False}], KEYED)
    assert result["status"] == "refused" and result["reason"] == ap.PASSAGE_NO, (result["status"], result.get("conclusion"))
    result, _ = casino(answer_pg, plan(answer="text", evidence=[NAME]), [{"answers": True}], KEYED)
    assert result["status"] == "answered" and result["facts"] and "_planFacts" not in result


def test_an_answer_that_rests_on_a_planned_table_fact_is_not_put_to_the_passage_check(answer_pg, on):
    live = plan(measure=CUSTOMERS, filters=[PRIVATE], evidence=[NAME])
    chat = Chat([live] * 2, [FOUND] * 2, [read(("private", "private"), measure="number of customers")], matches=[{}] * 2)
    result = ask(answer_pg, FIN, "how many private customers, and the name the casino form reports", chat, {"form": CASINO["form"]})
    assert result["status"] == "answered" and result["citations"] and result["facts"], (result["status"], result.get("reason"))
    assert not chat.of(ap.ask_verify.PASSAGE_SYSTEM)


def test_a_committed_date_is_not_a_question_about_a_party():
    assert ap._promiser("What is the revised committed delivery date for order 51131?") is None
    assert ap._promiser("What is the committed delivery date set for order 51131 after the delivery revision?") is None
    assert ap._promiser("What did the agent promise the customer on the call?") == "agent"
    assert ap._promiser("What did the customer promise?") == "customer"
    assert ap._promiser("What was the customer promised?") == "customer"


def test_did_makes_the_commitment_word_a_verb_whatever_follows():
    assert ap._promiser("What did the customer promise yesterday?") == "customer"
    assert ap._promiser("What did the agent agree last week?") == "agent"
    assert ap._promiser("What did the customer promise Jade Logistics?") == "customer"
    assert ap._promiser("What is the customer committed delivery date?") is None
