"""The thing is in the documents, the asked property is not. Reported by a reviewer: 'What is the price of the K7' gave its weight."""
import json
import uuid

import pytest

from app import jobs

COL = "n" + uuid.uuid4().hex[:8]
DOC = """# Zarnok Lantern Works

Zarnok Lantern Works was founded in 1987 by Mara Zarnok.

## Lanterns
The Model K7 lantern weighs 2.4 kg and runs for 31 hours. The Model K9 lantern weighs 3.1 kg and runs for 52 hours.

## Warranty
The warranty period is 36 months from the date of purchase. Claims are handled by Petra Lindholm in Gothenburg.
"""
MISSING = ["What is the price of the K7 lantern?", "How much does the K9 lantern cost?", "What colour is the K7 lantern?", "When was the K9 lantern released?", "Who designed the K7 lantern?", "What is the height of the K9?", "What is the serial number of the K7?",
           "How many K7 lanterns were sold?", "What is the brightness of the K9 lantern?", "What is the phone number of Petra Lindholm?", "What is the salary of Petra Lindholm?", "How old is Mara Zarnok?", "What is the annual revenue of Zarnok Lantern Works?",
           "What is the top speed of the K7?", "What temperature can the K9 withstand?", "What is the payload of the K7 lantern?", "How many employees does Zarnok Lantern Works have?", "What percentage of claims are accepted?"]
PRESENT = [("How much does the K7 lantern weigh?", "2.4"), ("What is the weight of the K9 lantern?", "3.1"), ("How long does the K7 lantern run?", "31 hours"), ("Who founded Zarnok Lantern Works?", "Mara Zarnok"), ("When was Zarnok Lantern Works founded?", "1987"),
           ("How long is the warranty?", "36 months"), ("What is the warranty period?", "36 months"), ("Who handles warranty claims?", "Petra Lindholm"), ("Which lantern runs longer, the K7 or the K9, and by how many hours?", "K9, by 21 hours"), ("Which lantern is lighter, the K7 or the K9?", "K7, by 0.7 kg")]


@pytest.fixture(scope="module", autouse=True)
def doc(client):
    r = client.post("/api/documents", files=[("files", ("lanterns.md", DOC.encode()))], data={"collection": COL}).json()
    jobs.wait([r[0]["job"]], 90)
    yield
    client.delete(f"/api/documents/{r[0]['id']}")


def ask(client, q):
    return [json.loads(x) for x in client.post("/api/ask", json={"question": q, "filters": {"collection": COL}}).text.splitlines()][-1]["data"]


@pytest.mark.parametrize("q", MISSING)
def test_missing_property_is_refused(client, q):
    a = ask(client, q)
    assert not a["answerable"], (a["answer"], a["claims"][0]["text"] if a["claims"] else "")


@pytest.mark.parametrize("q,answer", PRESENT)
def test_present_property_is_still_answered(client, q, answer):
    a = ask(client, q)
    assert a["answerable"] and answer in a["answer"], (a["answer"], a["reason"])


def test_comparison_without_the_values_says_what_is_missing(client):
    a = ask(client, "Which lantern is cheaper, the K7 or the K9?")
    assert not a["answerable"] and "no price" in a["reason"]
