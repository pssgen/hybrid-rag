"""Agents: a name, a system prompt and the documents it may use. Stored in Neo4j, with one built in."""
import json

from .db import run
from .indexing import new_id

DEFAULT = {"id": "default", "name": "Document assistant", "prompt": "", "collections": [], "documents": [], "builtin": True}


def all_agents():
    rows = run("MATCH (a:Agent) RETURN a{.*} AS a ORDER BY a.created")
    return [DEFAULT] + [_out(r["a"]) for r in rows]


def _out(a):
    return {k: a.get(k) for k in ("id", "name", "prompt")} | {"collections": a.get("collections") or [], "documents": a.get("documents") or [], "builtin": False}


def get(aid):
    """The agent, or the built-in one if it was deleted in the meantime."""
    if aid and aid != "default":
        r = run("MATCH (a:Agent {id:$id}) RETURN a{.*} AS a", id=aid)
        if r:
            return _out(r[0]["a"])
    return DEFAULT


def save(data, aid=None):
    aid = aid or new_id()
    run("MERGE (a:Agent {id:$id}) ON CREATE SET a.created=datetime() SET a += $p", id=aid, p=data)
    return aid


def delete(aid):
    return bool(run("MATCH (a:Agent {id:$id}) WITH a, a.id AS x DELETE a RETURN x", id=aid))


def scope(agent):
    """Document ids the agent may use, or None for no limit. The invented samples only count when there is nothing else or
    when an agent names them."""
    if agent["collections"] or agent["documents"]:
        return [r["id"] for r in run("MATCH (d:Document) WHERE d.collection IN $c OR d.id IN $d RETURN d.id AS id", c=agent["collections"], d=agent["documents"])]
    own = [r["id"] for r in run("MATCH (d:Document) WHERE d.collection <> 'sample' RETURN d.id AS id")]
    return own if own and run("MATCH (d:Document {collection:'sample'}) RETURN 1 AS x LIMIT 1") else None


# --- chats ------------------------------------------------------------------------------------------------------
MAX_TURNS = 60


def chat_get(cid):
    r = run("MATCH (c:Chat {id:$id}) RETURN c.agent AS agent, c.turns AS turns", id=cid)
    return {"id": cid, "agent": r[0]["agent"], "turns": json.loads(r[0]["turns"])} if r else None


def chat_add(cid, agent, turn):
    """Keeps the whole conversation on the server, so a reload or another window continues it."""
    c = chat_get(cid)
    turns = ((c["turns"] if c else []) + [turn])[-MAX_TURNS:]
    run("MERGE (c:Chat {id:$id}) ON CREATE SET c.created=datetime() SET c.agent=$a, c.turns=$t, c.updated=datetime()", id=cid, a=agent, t=json.dumps(turns, default=str))


def chat_agent(cid, agent):
    run("MATCH (c:Chat {id:$id}) SET c.agent=$a", id=cid, a=agent)


def chat_delete(cid):
    run("MATCH (c:Chat {id:$id}) DETACH DELETE c", id=cid)
