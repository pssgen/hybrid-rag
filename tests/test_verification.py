"""The verifier must accept true claims and reject invented, altered and reversed ones."""
import pytest

from app.evaluate import context_metrics, correct, fit, rank_metrics
from app.observability import JsonFormatter, redact
from app.reranking import deduplicate
from app.retrieval import fuse
from app.settings import RetrievalConfig
from app.verification import find_conflicts, locate, sufficiency, verify

MODEL = "BAAI/bge-small-en-v1.5"


def hit(id_, text, heading="Team Falcon", title="Teams", kind="text", **k):
    return {"id": id_, "doc": "d" + id_, "title": title, "heading": heading, "text": text, "kind": kind, "start": 100, "end": 100 + len(text), "prefix_len": 0, "page": 1, "tokens": 50, **k}


TEXT = "Team Falcon owns heavy vehicles. It is led by Marta Kowalczyk, who previously designed agricultural machinery. The team has fourteen engineers and is based in Brno."
H = hit("1", TEXT)


def check(text, quote, source=1, ctx=(H,)):
    return verify([{"text": text, "source": source, "quote": quote}], list(ctx), "", 0.5)[0]


@pytest.mark.parametrize("text,quote", [("Team Falcon is led by Marta Kowalczyk.", "It is led by Marta Kowalczyk"), ("Team Falcon has 14 engineers.", "The team has fourteen engineers"), ("Team Falcon is based in Brno.", "is based in Brno")])
def test_true_claims_are_verified(text, quote):
    c = check(text, quote)
    assert c["status"] == "verified", c
    assert TEXT[c["quote_start"]:c["quote_end"]] == quote and c["doc_start"] == 100 + c["quote_start"]


@pytest.mark.parametrize("text,quote,status,reason", [
    ("Team Falcon is led by Hana Sato.", "It is led by Marta Kowalczyk", "contradicted", "different"), ("Team Falcon is not led by Marta Kowalczyk.", "It is led by Marta Kowalczyk", "contradicted", "different"),
    ("Team Falcon has a budget of two million euros.", "Team Falcon owns heavy vehicles", "unsupported", ""), ("Team Falcon has 40 engineers.", "The team has fourteen engineers", "contradicted", "different"),
    ("Team Falcon is led by Marta Kowalczyk.", "It is led by the famous Marta Kowalczyk since 2011", "unsupported", "quote"), ("Team Falcon is led by Marta Kowalczyk.", "", "unsupported", "quote")])
def test_false_claims_are_rejected(text, quote, status, reason):
    c = check(text, quote)
    assert c["status"] == status and reason in c["reason"], c


def test_quote_that_exists_but_does_not_support_the_claim_is_rejected():
    c = check("Team Falcon won a safety award.", "Team Falcon owns heavy vehicles")
    assert c["checks"]["quote_in_source"] and c["status"] != "verified"


def test_missing_source_is_rejected():
    assert check("x", "y", source=9)["reason"] == "cites a source that does not exist"


def test_quote_location():
    assert locate("led by  MARTA kowalczyk", TEXT) and not locate("has fifteen engineers and is based in Brno", TEXT) and locate("", TEXT) is None


def test_units_matter():
    h = hit("1", "The margin was 12 percent in 2024.", "Results")
    assert check("The margin was 12% in 2024.", "The margin was 12 percent", ctx=[h])["status"] == "verified"
    assert check("The margin was 12 million in 2024.", "The margin was 12 percent", ctx=[h])["status"] != "verified"


def test_conflicting_documents_are_reported_and_unrelated_ones_are_not():
    a = hit("1", "The HX-200 has a rated payload of 1,200 kg.", "HX-200", "Products")
    b = hit("2", "The HX-200 has a rated payload of 1,000 kg.", "HX-200", "Old datasheet")
    c = hit("3", "The HX-350 has a rated payload of 3,500 kg.", "HX-350", "Heavy")
    claims = verify([{"text": a["text"], "source": 1, "quote": a["text"]}], [a, b, c], "What is the payload of the HX-200?", 0.5)
    found = find_conflicts(claims, [a, b, c], "What is the payload of the HX-200?", MODEL)
    assert [f["title"] for f in found] == ["Old datasheet"]


def test_conflict_between_long_sentences_under_different_headings():
    a = hit("1", "The HX-200 is an autonomous pallet mover with a rated payload of 1,200 kg and a top speed of 1.8 metres per second.", "HX-200 Pallet Mover", "Products")
    b = hit("2", "The HX-200 is an autonomous pallet mover with a rated payload of 1,000 kg and a top speed of 1.5 metres per second.", "Specifications", "Old datasheet")
    claims = verify([{"text": a["text"], "source": 1, "quote": a["text"]}], [a, b], "", 0.5)
    assert find_conflicts(claims, [a, b], "What is the payload of the HX-200?", MODEL)


def test_different_versions_do_not_conflict():
    a, b = hit("1", "Released on 4 March 2025.", "Version 7.2", "Notes"), hit("2", "Released on 14 January 2025.", "Version 7.1", "Notes")
    claims = verify([{"text": a["text"], "source": 1, "quote": a["text"]}], [a, b], "", 0.5)
    assert not find_conflicts(claims, [a, b], "When was version 7.2 released?", MODEL)


def test_rules_for_different_machines_do_not_conflict():
    a = hit("1", "Nobody may stand within 5 metres while the drone is moving.", "Safety", "Drones")
    b = hit("2", "Nobody may stand within 6 metres while the cleaning robot is moving.", "Safety", "Cleaning")
    claims = verify([{"text": a["text"], "source": 1, "quote": a["text"]}], [a, b], "", 0.5)
    assert not find_conflicts(claims, [a, b], "How far away must people stand?", MODEL)


def test_unknown_identifier_means_insufficient_evidence():
    s = sufficiency("What caused INC-9999?", [hit("1", "INC-4471 was caused by a stale map.", rerank=5.0)], 9.0)
    assert not s["sufficient"] and s["missing_identifiers"] == ["INC-9999"]


def test_missing_words_are_shown_as_asked():
    s = sufficiency("What is the CEO's favourite colour?", [hit("1", "Team Falcon is based in Brno.", rerank=-9.0)], -9.0)
    assert s["missing_terms"] == ["CEO", "favourite", "colour"]


def test_duplicates_are_dropped_but_second_sources_are_noted():
    keep, gone = deduplicate([hit("1", TEXT), hit("2", TEXT, title="Copy"), hit("3", "Something else entirely about other things here.")], 0.85)
    assert [h["id"] for h in keep] == ["1", "3"] and gone[0]["duplicate_of"] == "1" and keep[0]["also_in"] == ["Copy"]


def test_fusion_rewards_agreement_and_respects_weights():
    a, b, c = (hit(x, x, score=1.0) for x in "abc")
    assert fuse([("vector", 1, [a, b]), ("bm25", 1, [c, b])], RetrievalConfig())[0]["id"] == "b"
    assert fuse([("vector", 1, [a]), ("graph", 1, [c])], RetrievalConfig(weights={"vector": 0.1, "graph": 2}))[0]["id"] == "c"


def test_ranking_metrics():
    ev = [{"doc": "Teams", "contains": ["one"]}, {"doc": "teams", "contains": ["two"]}]
    hits = [hit("1", "nothing"), hit("2", "one"), hit("3", "ONE and  two")]
    m = rank_metrics(hits, ev)
    assert m["recall"] == 1 and m["mrr"] == 0.5 and m["precision"] == pytest.approx(2 / 3) and m["map"] == pytest.approx((1 / 2 + 2 / 3) / 2) and 0 < m["ndcg"] < 1
    assert rank_metrics([hit("1", "one", title="Other")], ev)["recall"] == 0  # right words, wrong document
    assert context_metrics(hits, ev)["context_recall"] == 1


def test_answer_matching_is_strict_about_numbers():
    assert correct("The total is 168,000 kWh", [], "168,000") and not correct("It was 1,720", [], "720") and not correct("310", [], "31.0")


def test_calibration_learns_from_outcomes():
    rows = [{"features": [x / 20, 0, 0, 0, 0], "draft_correct": x > 10} for x in range(20)]
    c = fit(rows)
    assert c["w"][0] > 0


def test_secrets_never_reach_the_logs():
    import logging
    assert redact({"api_key": "s", "Password": "p", "tokens": 3}) == {"api_key": "[redacted]", "Password": "[redacted]", "tokens": 3}
    r = logging.LogRecord("rag", 20, "", 0, "x", (), None)
    r.fields, r.component = {"model_api_key": "sk-123"}, "c"
    assert "sk-123" not in JsonFormatter().format(r)
