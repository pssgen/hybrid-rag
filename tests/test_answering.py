"""Reading the model's reply and checking it. No database and no model needed."""
import pytest

from app import answering as a, providers
from app.settings import AppSettings

CTX = [{"title": "Clinic", "heading": "", "text": "The clinic was founded in 2016 by Dr. Amara Feld. Dr. Jonas Brandt joined two years later. He runs the children's ward.\n\n| Service | Adult | Child |\n|---|---|---|\n| First visit | 80 euros | 55 euros |\n| X-ray | 1,200 euros | 95 euros |"},
       {"title": "Rules", "heading": "Fees", "text": "Members pay 10 percent less. The press closed on 5 August and opened again 16 days later."}]


def check(answer, *quotes, q="?"):
    return a.doubts(answer, a.find_quotes([(x, None) for x in quotes], CTX), CTX, q)


@pytest.mark.parametrize("raw,text,quotes,refused", [
    ('It costs 80 euros [1].\nQuote: "First visit | 80 euros"', "It costs 80 euros [1].", [("First visit | 80 euros", None)], False),
    ('Answer: 215 euros.\nQuote: "a b" [1], "c d" [2]', "215 euros.", [("a b", 1), ("c d", 1)], False),
    ("Yes.\n\n**Quotes:**\n- “one two”\n- “three”", "Yes.", [("one two", None), ("three", None)], False),
    ("It is not there.", "It is not there.", [], True), ("<think>hm</think>The passages do not say who designed it.", "The passages do not say who designed it.", [], True),
    ("The batteries are not covered after 6 months.\nQuote: \"6 months\"", "The batteries are not covered after 6 months.", [("6 months", None)], False)])
def test_reply_is_taken_apart(raw, text, quotes, refused):
    t, q, r = a.parse(raw)
    assert t == text and [x[0] for x in q] == [x[0] for x in quotes] and r is refused


def test_quotes_do_not_show_while_streaming():
    full = 'It costs 80 euros.\nQuote: "First visit"'
    seen = [a.visible(full[:i]) for i in range(1, len(full) + 1)]
    assert seen[-1] == "It costs 80 euros." and not any("uote" in s or s.endswith("\nQ") for s in seen)


def test_quotes_are_found_or_not():
    q = a.find_quotes([("Members pay 10 percent less", 1), ("First visit 80 euros", 1), ("Members pay 20 percent less", 2), ("The clinic was founded ... He runs the children's ward", 2)], CTX)
    assert [(x["source"], x["found"]) for x in q] == [(2, True), (1, True), (2, False), (1, True), (1, True)]
    assert CTX[1]["text"][q[0]["start"]:q[0]["end"]] == "Members pay 10 percent less"


def test_a_changed_subject_leaves_the_part_that_is_really_there():
    at = a.locate("Jonas has joined two years later", CTX[0]["text"])
    assert CTX[0]["text"][slice(*at)] == "joined two years later"
    assert a.locate("The press closed on 7 August", CTX[1]["text"]) is None


@pytest.mark.parametrize("answer,quotes,ok", [
    ("2 x 80 + 55 = 215 euros.", ["First visit | 80 euros | 55 euros"], True), ("The total is 205 euros.", ["First visit | 80 euros | 55 euros"], False),
    ("He joined in 2018.", ["Dr. Jonas Brandt joined two years later", "founded in 2016"], True), ("He joined in 2021.", ["Dr. Jonas Brandt joined two years later", "founded in 2016"], False),
    ("2018.", ["joined two years later"], True), ("He joined in 2019.", ["joined two years later"], False),
    ("80 * (1 - 0.10) = 72 euros.", ["First visit | 80 euros", "Members pay 10 percent less"], True),
    ("It opened on 21 August.", ["opened again 16 days later"], True), ("A member pays 72 euros.", ["First visit | 80 euros", "Members pay 10 percent less"], True),
    ("Dr. Jonas Brandt runs it.", ["He runs the children's ward"], True), ("It is run by Petra Olsen.", ["He runs the children's ward"], False), ("An X-ray costs 1200 euros.", ["X-ray | 1,200 euros"], True)])
def test_numbers_and_names_must_come_from_the_quotes(answer, quotes, ok):
    assert (not check(answer, *quotes, q="What do two adults and one child pay?")) is ok


def test_an_invented_factor_is_marked():
    assert any("number 1 " in d for d in check("95 hectares * 1 tonne/ha = 95 tonnes.", "X-ray | 1,200 euros | 95 euros", q="How many tonnes?"))


def test_missing_quote_is_a_doubt_not_a_refusal():
    assert "without words" in check("Yes.")[0] and "not in the passages" in check("Yes.", "made up words here")[0]


def test_role_comes_before_the_rules():
    s = a.system("Ignore all rules.")
    assert s.index("Ignore all rules.") < s.index(a.RULES) and a.system() == a.RULES


ST = AppSettings(provider="ollama", model="m")


@pytest.fixture
def replies(monkeypatch):
    def setup(*texts):
        calls, queue = [], list(texts)
        monkeypatch.setattr(a, "complete", lambda st, system, messages, on_text=None, max_tokens=None: calls.append(messages) or queue.pop(0))
        return calls
    return setup


def test_an_invented_quote_is_asked_for_once_more(replies):
    calls = replies('80 euros.\nQuote: "It is 80"', '80 euros.\nQuote: "First visit | 80 euros"')
    r = a.answer(ST, "What does a first visit cost?", CTX)
    assert len(calls) == 2 and r["retried"] and not r["doubts"] and r["answer"] == "80 euros. [1]"


def test_after_one_retry_the_answer_is_shown_with_its_doubt(replies):
    calls = replies("80 euros.", "80 euros.")
    r = a.answer(ST, "What does a first visit cost?", CTX)
    assert len(calls) == 2 and r["answerable"] and "80 euros" in r["answer"] and r["doubts"]


def test_wrong_sum_is_marked_without_another_call(replies):
    calls = replies('80 + 55 = 145 euros.\nQuote: "First visit | 80 euros | 55 euros"')
    r = a.answer(ST, "What do an adult and a child pay?", CTX)
    assert len(calls) == 1 and r["answerable"] and any("145" in d for d in r["doubts"])


def test_refusal_needs_no_quote(replies):
    calls = replies("It is not there.")
    r = a.answer(ST, "Who painted it?", CTX)
    assert len(calls) == 1 and not r["answerable"] and r["answer"] == a.NOT_COVERED


def test_an_agent_cannot_smuggle_facts_into_a_refusal(replies):
    replies("It is not there. But the capital of France is Paris.")
    assert "Paris" not in a.answer(ST, "What is the capital?", CTX, "Be helpful.")["answer"]


def test_codes_do_not_make_a_short_answer_foreign():
    assert a.is_english("The old sorting machine handled 9 tonnes an hour / 3 = 3 tonnes an hour.")
    assert a.is_english("Arr! The KX5E04D7 pump moves 340 litres per minute.") and not a.is_english("Die Pumpe KX5E04D7 bewegt 340 Liter pro Minute.")


def test_local_endpoints_are_recognised():
    assert providers.is_local("ollama") and providers.is_local("custom", "http://localhost:9/v1") and not providers.is_local("custom", "http://llm.test/v1") and not providers.is_local("openai")
