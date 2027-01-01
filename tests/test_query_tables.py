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


@pytest.mark.parametrize("q,answer,sentence,ok", [
    ("What is the price of the K7 lantern?", "2.4 kg", "The K7 weighs 2.4 kg.", False), ("What is the price of the K7?", "24 euros", "It costs 24 euros.", True), ("What is the unit cost?", "48.5", "Unit cost (EUR): 48.5", True),
    ("How much does the K7 cost?", "31 hours", "It runs for 31 hours.", False), ("How long does the K7 run?", "31 hours", "It runs for 31 hours.", True), ("How long does the K7 run?", "2.4 kg", "It weighs 2.4 kg.", False),
    ("How heavy is it?", "2.4 kg", "It weighs 2.4 kg.", True), ("How heavy is it?", "31 hours", "It runs for 31 hours.", False), ("When was it released?", "2.4 kg", "It weighs 2.4 kg.", False), ("When was it released?", "4 March 2025", "Released on 4 March 2025.", True),
    ("Who founded it?", "1987", "Founded in 1987.", False), ("Who founded it?", "Mara Zarnok", "Mara Zarnok founded it.", True), ("What is the maximum temperature?", "28 degrees", "The maximum is 28 degrees.", True), ("What is the maximum temperature?", "2 metres", "Keep 2 metres away.", False),
    ("What colour is the HX-350?", "Tampere", "HX-350 in Tampere", False), ("What is the top speed?", "1.8 metres per second", "a top speed of 1.8 metres per second", True), ("What is the top speed?", "1,200 kg", "a payload of 1,200 kg", False),
    ("What percentage passed?", "96%", "96% passed", True), ("What percentage passed?", "24", "24 attended", False), ("What is the phone number?", "2244", "phone 2244", True), ("What is the capital?", "Brno", "Brno", True)])
def test_answer_has_the_kind_that_was_asked_for(q, answer, sentence, ok):
    from app.query import fits
    assert fits(q, answer, sentence) is ok


def psg(text, heading="Products", title="Lanterns"):
    return {"kind": "text", "heading": heading, "title": title, "text": text}


K = [psg("The Model K7 lantern weighs 2.4 kg and runs for 31 hours. The Model K9 lantern weighs 3.1 kg and runs for 52 hours."), psg("The K7 comes with a warranty of 18 months. The K9 has a 36 month warranty.", "Warranty")]


def compare(q, passages=None):
    from app import facts
    return facts.solve(facts.understand(q), passages or K)


@pytest.mark.parametrize("q,start", [
    ("Which lantern runs longer, the K7 or the K9, and by how many hours?", "K9, by 21 hours"), ("Which is heavier, the K7 or the K9?", "K9, by 0.7 kg"), ("Is the K7 lighter than the K9?", "K7, by 0.7 kg"),
    ("What is the difference in weight between the K7 and the K9?", "0.7 kg"), ("How many hours longer does the K9 run than the K7?", "K9, by 21 hours"), ("Which lantern is heavier and by how much?", "K9, by 0.7 kg"),
    ("Which warranty is shorter?", "K7, by 18 months"), ("Which lantern has the longest warranty?", "K9, by 18 month"), ("Which lantern weighs the least?", "K7, by 0.7 kg")])
def test_comparisons_are_calculated(q, start):
    assert compare(q)["answer"].removeprefix("Model ").startswith(start)


@pytest.mark.parametrize("q,words", [("Which is cheaper, the K7 or the K9?", "no price for K7 or K9"), ("Which is heavier, the K7 or the K11?", "no weight for K11"), ("Which lantern is taller?", "not give a height for two things"), ("Which lantern is better?", "cannot tell which property"), ("Which scooter is faster?", "two things")])
def test_no_winner_without_every_value(q, words):
    assert words in compare(q)["missing"]


def test_differing_sources():
    assert "not certain" in compare("Which is heavier, the K7 or the K9?", K + [psg("The K7 lantern weighs 5 kg.", "Old data")])["missing"]
    assert compare("Which is heavier, the K7 or the K9?", K + [psg("The K7 lantern weighs 2 kg.", "Old data")])["answer"].startswith("K9 (K9: 3.1 kg; K7:")


def test_units_and_number_words():
    assert compare("Which lasts longer, the A1 or the B2?", [psg("The A1 lasts 90 minutes."), psg("The B2 lasts 2 hours.")])["answer"].startswith("B2, by 30 minutes")
    assert compare("Which runs longer, the A1 or the B2?", [psg("The A1 runs for about ten hours per charge."), psg("The B2 runs for six hours.")])["answer"].startswith("A1, by 4 hours")


@pytest.mark.parametrize("q,prop,unit", [("How tall is the K9 lantern?", "height", None), ("How long is the K9 warranty in years?", "warranty", "year"), ("What does the K7 weigh?", "weight", None), ("What is the payload of the K7?", "payload", None), ("How long will the K7 run on one charge?", "running time", None), ("How much is the K7?", "price", None)])
def test_question_is_broken_into_thing_property_and_unit(q, prop, unit):
    from app import facts
    u = facts.understand(q)
    assert (u["form"], u["prop"], u["unit"], len(u["things"])) == ("value", prop, unit, 1)


def test_facts_belong_to_the_thing_and_property_named():
    from app import facts
    get = lambda q: [f["shown"] for f in facts.lookup(facts.understand(q), K)]
    assert get("How heavy is the K9?") == ["3.1 kg"] and get("How tall is the K9?") == [] and get("What can the K9 carry?") == [] and get("How long does the K7 run?") == ["31 hours"]
    f = facts.lookup(facts.understand("How long is the K9 warranty in years?"), K)[0]
    assert facts.convert(f, "year") == "3 years" and facts.convert(f, "kg") is None


def test_value_must_stand_in_the_same_clause_and_passage_on_topic():
    from app.query import fits, on_topic
    assert not fits("What is the payload of Pico?", "38 kg", "Pico does not lift anything and weighs only 38 kg.")
    assert fits("What is the payload of the HX-200?", "1,200 kg", "The HX-200 has a rated payload of 1,200 kg and a top speed of 1.8 metres per second.")
    assert not on_topic("How many people work in Lisbon?", "Annual report. The company employed 412 people.") and on_topic("How many people work there?", "anything")


def test_unmentioned_column_is_not_ranked():
    t = make_table([["id", "model", "battery_cycles"], ["R-201", "HX-200", "412"], ["R-202", "HX-200", "97"]], title="robots")
    assert solve("What is the top speed of the HX-200?", t) is None
    assert solve("Which HX-200 has the highest battery cycles?", t)["answer"] == "R-201"
