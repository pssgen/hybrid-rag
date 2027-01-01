import pytest

from app.extraction.model import make_table
from app.query import codes, decompose, follow_up, nested
from app.retrieval import literal_query, lucene_query


def test_multi_row_headers_and_title_rows():
    t = make_table([["Sales report", "Sales report", "Sales report"], ["Region", "2024", "2024"], ["", "Q1", "Q2"], ["North", "1", "2"]])
    assert t["title"] == "Sales report" and t["headers"] == ["Region", "2024 Q1", "2024 Q2"] and t["rows"] == [["North", "1", "2"]]


@pytest.mark.parametrize("q,sub,template", [
    ("Who leads the team that designed the HX-200?", "Which team designed the HX-200?", "Who leads {}?"),
    ("Who is the account manager of the customer affected by INC-4471?", "Which customer was affected by INC-4471?", "Who is the account manager of {}?"),
    ("In what country is the chain where Pico miscounted stock?", "At which chain did Pico miscounted stock?", "In what country is {}?"),
    ("What did the person Luca Ferri reports to do before joining?", "Which person does Luca Ferri reports to?", "What did {} do before joining?")])
def test_nested_questions(q, sub, template):
    assert nested(q) == (sub, template)


def test_plain_questions_are_not_split():
    assert nested("What is the payload of the HX-200?") is None
    assert decompose("What is research and development?") == []


def test_decomposition_and_follow_up():
    assert decompose("Who founded Acme and when was it sold?") == ["Who founded Acme?", "when was it sold?"]
    assert len(decompose("Which is faster, the HX-200 or the HX-350?")) == 2
    assert follow_up("What about the HX-350?", "What is the payload of the HX-200?") == "What is the payload of the HX-350?"
    assert follow_up("Who leads it?", "Where is Team Falcon based?") == "Who leads Team Falcon?"
    assert codes("Explain INC-4471 and E-309 in 2024") == {"INC-4471", "E-309"}


def test_search_input_cannot_inject_lucene_syntax():
    assert lucene_query('title:* OR (foo" ~ [a TO b]) E-117') == '"title" OR "foo" OR "b" OR "E 117"^3'
    assert lucene_query("?? * the") == "" and literal_query("?? * the") == ""
