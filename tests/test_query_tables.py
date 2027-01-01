import pytest

from app.extraction.model import make_table
from app.query import codes, decompose, follow_up, nested
from app.retrieval import literal_query, lucene_query
from app.tableqa import answer_from_tables, number, recompute, solve

T = make_table([["Region", "2023 Revenue (EUR m)", "2024 Revenue (EUR m)", "Staff"], ["North", "1,200", "1,500", "40"], ["North East", "300", "280", "12"],
                ["South", "(50)", "75", "9"], ["Total", "1,450", "1,855", "61"]], title="Revenue by region", page=3)


@pytest.mark.parametrize("q,answer", [
    ("What was the 2024 revenue in the North?", "1,500 EUR m"), ("What was the 2024 revenue of North East?", "280 EUR m"),
    ("Which region had the highest 2024 revenue?", "North"), ("Which region had the lowest 2023 revenue?", "South"),
    ("What is the total staff?", "61"), ("What is the average staff?", "20.33"),
    ("What is the difference in 2024 revenue between North and South?", "1,425 EUR m"),
    ("By what percentage did revenue in the North grow from 2023 to 2024? percentage change", "25%"),
    ("What is the average number of staff?", "20.33"), ("How many staff does the North have?", "40"),
    ("How many regions have 2024 revenue over 100?", "2"), ("Which regions have staff less than 20?", "North East, South")])
def test_table_answers(q, answer):
    r = solve(q, T)
    assert r and r["answer"] == answer
    assert recompute(r, q, T)
    assert all(c["page"] == 3 and c["ref"] for c in r["cells"])


@pytest.mark.parametrize("q", ["What was the 2024 revenue in the West?", "What was the profit in the North?", "Who founded the company?", "Which region had the highest margin?", "What is the maximum delay in backoff_delay?", "What is the average staff of Team X-99?"])
def test_table_refuses_when_rows_or_columns_do_not_match(q):
    assert solve(q, T) is None


def test_stated_total_mismatch_is_reported():
    t = make_table([["Item", "Cost"], ["A", "10"], ["B", "20"], ["Total", "35"]])
    r = solve("What is the combined cost?", t)
    assert r["answer"] == "30" and r["stated_total"] == 35


def test_tampered_cells_fail_recomputation():
    r = solve("What is the total staff?", T)
    bad = {**T, "rows": [list(x) for x in T["rows"]]}
    bad["rows"][0][3] = "41"
    bad["rows"][3][3] = "62"
    assert not recompute(r, "What is the total staff?", bad)


def test_disagreeing_tables_are_flagged():
    other = {**T, "rows": [["North", "1,200", "1,900", "40"]], "row_refs": ["r"], "row_pages": [1]}
    base = dict(title="Revenue by region", doc="d", document="D", page=1)
    r = answer_from_tables("What was the 2024 revenue in the North?", [{"id": "a", "data": T, **base}, {"id": "b", "data": other, **base}])
    assert r["rival"]["answer"] == "1,900 EUR m"


def test_numbers():
    assert [number(x) for x in ("1,200", "(45)", "12%", "€4.2", "-3", "n/a", "2024-01-01", "Q3")] == [1200, -45, 12, 4.2, -3, None, None, None]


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


def test_mean_as_a_verb_is_not_an_average():
    assert solve("What does staff mean?", T) is None


def test_open_questions():
    from app.query import is_open
    assert is_open("Why did it fail?") and is_open("How are updates released?") and not is_open("How many robots are there?") and not is_open("Who leads it?")
