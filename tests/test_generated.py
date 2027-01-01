"""A sample of the generated property questions. The full development and held-out parts run with scripts/property_tests.py."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import property_tests as gen  # noqa: E402

from app import jobs, pipeline  # noqa: E402
from app.settings import Filters, RetrievalConfig  # noqa: E402

DOCS, CASES = gen.build("dev", seed=5, per_domain=1)
SAMPLE = random.Random(1).sample(CASES, 60)


@pytest.fixture(scope="module", autouse=True)
def docs(client):
    from app.indexing import delete_document
    subs = [jobs.submit_file(f"{t}.md", text.encode(), f"pt-{k}") for k, t, text in DOCS]
    jobs.wait([s["job"] for s in subs if s.get("job")], 120)
    yield
    for s in subs:
        delete_document(s["id"])


def test_generated_questions_get_no_wrong_answer():
    seen = [(gen.judge(c, pipeline.ask_all(c["q"], RetrievalConfig(filters=Filters(collection=f"pt-{c['doc']}")), "extractive", save=False)["answer"]), c) for c in SAMPLE]
    assert not [c["q"] for v, c in seen if v == "wrong"]
    able = [v for v, c in seen if c["want"] is not None]
    assert able.count("refused") <= len(able) * 0.15
