"""One chat message from start to finish: decide what it is, answer it, and word the answer the way the agent is meant to talk.

The agent's system prompt is used only for wording. Finding and verifying facts happens before and without it, so no prompt can
switch off sources, checks or refusals."""
import json

from . import agents, conversation as cv
from .observability import span, trace
from .providers import LLMError, complete_json
from .settings import Filters, get_settings

REWRITE = """Rewrite the user's last message as one complete question that can be understood without the conversation. Use only names and facts from the conversation. Do not answer it. Return JSON."""


def _talk(text, route, steps, trace_id, unconfirmed=(), **extra):
    return {"kind": "chat", "answerable": True, "answer": text, "claims": [], "rejected": [], "conflicts": [], "notes": [], "hits": [], "confidence": None, "reason": "", "trace_id": trace_id,
            "account": {"summary": "No search was needed.", "steps": [{"state": "done", "text": f"Read this as {route['reason']}."}, *steps], "unconfirmed": list(unconfirmed), "retries": 0}, **extra}


def _standalone(text, history, st):
    """Lets the model resolve a reference the rules could not. Its question may not bring in new names or numbers."""
    talk = "\n".join(f"User: {h['question']}\nAssistant: {h['answer'][:300]}" for h in history[-3:])
    schema = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"], "additionalProperties": False}
    try:
        q = json.loads(complete_json(st.provider, st.model, REWRITE, f"{talk}\nUser: {text}", schema, st.base_url))["question"].strip()
    except (LLMError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return q if 3 < len(q) < 400 and not cv.new_facts(q, talk, text) else None


def respond(text, chat_id, agent_id, search, emit):
    """Yields ('answer', payload). `search(question, cfg, emit)` yields the document pipeline's events."""
    st, agent = get_settings(), agents.get(agent_id)
    history = [{k: t.get(k) for k in ("question", "answer", "facts")} | {"payload": t.get("payload")} for t in (agents.chat_get(chat_id) or {"turns": []})["turns"]]
    r = cv.route(text, history)
    if (r.get("needs") == "reference" or r.get("unresolved")) and st.provider and history:
        if q := _standalone(text, history, st):
            r = {"kind": "question", "follow_up": True, "reason": "a follow-up; the connected model worked out what it refers to", "question": q}
    question, facts = r.get("question", text), None
    if r["kind"] == "question":
        ids = agents.scope(agent)
        if ids == []:
            res = _talk("This agent has no documents to use yet. Choose some in its settings, or upload a file.", {"reason": r["reason"]}, [{"state": "failed", "text": "The documents chosen for this agent no longer exist or were never uploaded."}], None)
        else:
            cfg = st.retrieval.model_copy(update={"filters": Filters(documents=ids or [])})
            res = None
            for q in filter(None, (question, r.get("other"))):
                for name, data in search(q, cfg, emit):
                    if name == "answer" and (res is None or data["answerable"]):
                        res, question = dict(data), q
                if res["answerable"]:
                    break
            res["kind"] = "document"
            first = [{"state": "done", "text": f"Read this as {r['reason']}" + (f", and searched for “{question}”." if question.strip() != text.strip() else ".")}]
            res["account"] = {**res["account"], "steps": first + res["account"]["steps"]}
            facts = [(c["text"], c["source"]) for c in res["claims"]] if res["answerable"] else None
            if agent["prompt"] and st.provider:
                _dress(res, facts, question, agent, st, emit)
    else:
        with trace("conversation", text) as t:
            with span("route_message", "conversation", kind=r["kind"], sort=r.get("sort")):
                pass
            res = _converse(text, r, history, agent, st, emit, t.id)
            facts = res.pop("facts", None)
            t.detail["account"] = res["account"]
    # an answer that was only reworded stays the one that 'shorten that' refers to
    agents.chat_add(chat_id, agent["id"], {"message": text, "question": question, "answer": res["answer"], "facts": facts, "payload": res})
    yield "answer", res


def _converse(text, r, history, agent, st, emit, tid):
    if r["kind"] == "clarify":
        return _talk(r["reply"], r, [{"state": "skipped", "text": "Nothing was searched, because the question is not clear yet."}], tid)
    if r["kind"] == "chat":
        if st.provider:
            emit("progress", "Writing a reply")
        reply, how = cv.chat(text, history, r["sort"], agent, st)
        why = {"fixed": "Used a standard reply, which is instant." if st.provider else "Used a standard reply, because no model is connected.", "model": "The connected model wrote the reply. It was checked for claims about facts.",
               "model failed": "The connected model did not answer, so a standard reply was used.", "reply held a claim": "The model's reply contained names or numbers that no document was checked for, so a standard reply was used instead."}[how]
        return _talk(reply, r, [{"state": "skipped", "text": "No documents were searched: this is not a question about them."}, {"state": "done" if how in ("fixed", "model") else "failed", "text": why}], tid, limited=not st.provider and r["sort"] == "small talk")
    last = next(h for h in reversed(history) if h.get("facts"))
    old, facts = last["payload"], [tuple(f) for f in last["facts"]]
    keep = {k: old.get(k) for k in ("claims", "hits", "confidence")} | {"facts": facts}
    if not st.provider:
        return _talk("I can only do that with a connected model. Without one, I answer with exact quotes from your documents.", r, [{"state": "failed", "text": "Changing the wording needs a language model, and none is connected."}], tid, limited=True) | {"facts": facts}
    task = {"shorten": "Shorten this to one or two sentences.", "translate": f"Translate this into {r.get('language')}.", "rephrase": "Change the wording as the user asks."}[r["sort"]]
    emit("progress", "Rewording the last answer")
    try:
        out, problem = cv.reword(facts, f"{task} The user's words: {text}", agent, st, last["question"])
    except (LLMError, ValueError, KeyError, TypeError, AttributeError) as e:
        out, problem = None, str(e) if isinstance(e, LLMError) else "the model did not return usable text"
    steps = [{"state": "skipped", "text": "No new search: the facts are the ones already checked for the last answer."}]
    if problem:
        return _talk(last["answer"], r, [*steps, {"state": "failed", "text": f"The new version was not used: {problem}. This is the earlier answer."}], tid) | keep
    steps.append({"state": "done", "text": "Reworded the verified answer, then checked that names, numbers and sources stayed the same."})
    open_ = [] if cv.is_english(out) and r.get("language") in (None, "English") else ["The translation itself was not checked word for word, only its numbers and sources."]
    return _talk(out, r, steps, tid, open_) | keep


def _dress(res, facts, question, agent, st, emit):
    """Word a checked answer, or a refusal, the way the agent's prompt asks. Falls back to the plain text."""
    emit("progress", f"Wording the answer as {agent['name']}")
    steps = res["account"]["steps"]
    try:
        if facts:
            text, problem = cv.reword(facts, "Answer the question from these statements, in the manner of the role description.", agent, st, question)
        else:
            text = json.loads(complete_json(st.provider, st.model, cv.RULES + cv._role(agent), f"The documents do not contain an answer to this question: {question}\nTell the user so, kindly, in one sentence. Do not answer it.", cv.REPLY, st.base_url))["reply"].strip()
            problem = "it contained claims" if not text or cv.new_facts(text, question, agent["name"]) else None
    except (LLMError, ValueError, KeyError, TypeError, AttributeError) as e:
        text, problem = None, str(e).rstrip(".") if isinstance(e, LLMError) else "the model did not return usable text"
    if problem:
        steps.append({"state": "failed", "text": f"The wording in the agent's style was not used: {problem}."})
        return
    res["plain"], res["answer"] = res["answer"], text
    steps.append({"state": "done", "text": f"Worded the {'checked answer' if facts else 'reply'} as {agent['name']}" + (", then checked that names, numbers and sources stayed the same." if facts else ".")})
    if facts and not cv.is_english(text):
        res["account"]["unconfirmed"].append("The answer was translated. Its numbers and sources were checked, but not every word.")
