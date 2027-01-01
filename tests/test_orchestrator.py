"""Strategy choice and the account, without a database."""
import pytest

from app import orchestrator as orc
from app.settings import Filters

TABLES = [{"headers": ["Region", "2024 Revenue (EUR m)", "Staff"], "title": "Revenue by region"}]


@pytest.fixture(autouse=True)
def corpus(monkeypatch):
    class Scope:
        docs = None

        def __init__(self, *a, **k):
            pass
    monkeypatch.setattr(orc.rt, "Scope", Scope)
    monkeypatch.setattr(orc, "run", lambda *a, **k: [{"documents": 3, "tables": TABLES}])
    monkeypatch.setattr(orc.rt, "query_entities", lambda q: [{"key": "team falcon", "name": "Team Falcon"}] if "Falcon" in q else [])


@pytest.mark.parametrize("q,strategy", [
    ("Who leads the team that designed the HX-200?", "chain"), ("Who founded Acme and when was it sold?", "parts"), ("Which region had the highest 2024 revenue?", "tables"),
    ("Why did the outage happen?", "explain"), ("What does error E-309 mean?", "exact"), ("Where is Team Falcon based?", "exact"), ("Can I work from abroad?", "meaning")])
def test_strategy_choice_has_a_reason(q, strategy):
    name, why, facts = orc.classify(q, Filters(), "p")
    assert name == strategy and why and facts["documents"] == 3


def test_every_strategy_searches_with_all_methods_and_has_a_fallback():
    for name, (label, over) in orc.STRATEGIES.items():
        assert label and set(over["methods"]) == set(orc.ALL)
        assert name == "wide" or orc.FALLBACK[name]


class R:
    def __init__(self, **s):
        self.sufficiency = {"sufficient": True, **s}


def res(conf, ok=True):
    return {"answerable": ok, "confidence": conf, "conflicts": [], "reason": "No passage states an answer."}


def test_retries_need_a_clearer_answer():
    assert orc.weakness(R(), res(0.7)) is None
    assert "70%" in orc.weakness(R(), res(0.7), retry=True)
    assert orc.weakness(R(), res(0.9), retry=True) is None
    assert orc.weakness(R(), res(0.9, ok=False)) == "No passage states an answer"


@pytest.mark.parametrize("tries,expect", [
    ([(0.3, False), (0.7, True)], 0),          # a doubtful answer from a retry is not used
    ([(0.3, False), (0.9, True)], 1),          # a clear one is
    ([(0.55, True), (0.5, False)], 0),         # a weak first answer beats a refusal
    ([(0.55, True), (0.9, True)], 1)])
def test_which_attempt_wins(tries, expect):
    class T:
        detail = {}
    o = orc.Orchestrator.__new__(orc.Orchestrator)
    tried = [(R(), res(c, ok), {}, orc.weakness(R(), res(c, ok), i > 0)) for i, (c, ok) in enumerate(tries)]
    o._choose(T, tried, [{"detail": {}} for _ in tries], None)
    assert [a["chosen"] for a in T.detail["attempts"]].index(True) == expect
