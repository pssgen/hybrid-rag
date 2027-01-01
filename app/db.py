"""Neo4j access and schema. Managed transactions, so transient errors are retried by the driver."""
import os
from functools import lru_cache

from neo4j import GraphDatabase

from . import settings as _env  # noqa: F401  (loads .env first)

NEO4J_URI = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_AUTH = (os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "hybridrag-local"))


@lru_cache
def driver():
    return GraphDatabase.driver(NEO4J_URI, auth=NEO4J_AUTH, max_connection_pool_size=50,
                                connection_acquisition_timeout=30, notifications_min_severity="OFF")


def run(cypher, **params):
    return [r.data() for r in driver().execute_query(cypher, parameters_=params).records]


def write_tx(fn):
    with driver().session() as s:
        return s.execute_write(fn)


UNIQUE = [("Document", "id"), ("File", "sha"), ("Page", "id"), ("Section", "id"), ("Table", "id"), ("Image", "id"),
          ("Chunk", "id"), ("Entity", "key"), ("Profile", "id"), ("Job", "id"), ("Trace", "id"), ("Question", "id"),
          ("RetrievalRun", "id"), ("Claim", "id"), ("Dataset", "id"), ("Case", "id"), ("EvalRun", "id"), ("Settings", "id"), ("Agent", "id"), ("Chat", "id")]
RANGE = [("Document", "collection"), ("Chunk", "doc"), ("Trace", "started"), ("Job", "status")]


def init_schema():
    for label, prop in UNIQUE:
        run(f"CREATE CONSTRAINT {label.lower()}_{prop} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE")
    for label, prop in RANGE:
        run(f"CREATE INDEX {label.lower()}_{prop}_range IF NOT EXISTS FOR (n:{label}) ON (n.{prop})")
    run("CALL db.awaitIndexes(60)")


def ping():
    try:
        run("RETURN 1 AS ok")
        return True
    except Exception:
        return False
