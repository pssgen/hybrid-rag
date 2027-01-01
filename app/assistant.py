"""One chat message from start to finish: decide what it is, and answer it.

Questions always go through the documents. The agent's system prompt sets how the answer sounds; the rules that bind it to the
passages come after it, and the quotes are checked afterwards, so no prompt can switch off sources or checks."""
import threading
import time

from . import agents, conversation as cv, pipeline
from .answering import passages, result, system
from .observability import span, trace
from .providers import LLMError, complete, is_local
from .retrieval import Scope
from .settings import Filters, get_settings


def _talk(text, route, steps, trace_id, unconfirmed=(), **extra):
    return result(True, text, method="chat", doubts=list(unconfirmed)) | {"kind": "chat", "hits": [], "trace_id": trace_id,
            "account": {"summary": "No search was needed.", "steps": [{"state": "done", "text": f"Read this as {route['reason']}."}, *steps], "unconfirmed": list(unconfirmed)}, **extra}


_ready: dict = {}
_one = threading.Lock()


def prepare(agent_id=None):
    """A model on this computer needs most of its time to read. Let it read what every question starts with, and the documents if
    they are short, while the person is still typing. It keeps that in memory, so the answer then starts at once."""
    st = get_settings()
    if not st.provider or not is_local(st.provider, st.base_url) or not _one.acquire(blocking=False):
        return False
    try:
        agent = agents.get(agent_id)
        ids = agents.scope(agent)
        small = pipeline.library(Scope(Filters(documents=ids or []), pipeline.profile_id(st.chunking)), st.retrieval.context_local) if ids != [] else None
        text = f"{passages(small)}\n\nQuestion:" if small else "Question:"
        key = (st.provider, st.model, system(agent["prompt"]), text)
        if _ready.get("key") == key and time.time() - _ready["at"] < 240:
            return False
        complete(st, system(agent["prompt"]), [{"role": "user", "content": text}], None, 1)
        _ready.update(key=key, at=time.time())
        return True
    except LLMError:
        return False  # the question itself will report the problem
    finally:
        _one.release()


def respond(text, chat_id, agent_id, search, emit):
    """Yields ('answer', payload). `search(question, cfg, emit, **k)` yields the document pipeline's events."""
    st, agent = get_settings(), agents.get(agent_id)
    history = [{k: t.get(k) for k in ("question", "answer", "facts", "payload")} for t in (agents.chat_get(chat_id) or {"turns": []})["turns"]]
    r = cv.route(text, history)
    if (r.get("needs") == "reference" or r.get("unresolved")) and st.provider and history:
        # the rules cannot tell what this refers to; search with the last question added and let the model read the conversation
        last = next((h for h in reversed(history) if h.get("question")), None)
        if last:
            r = {"kind": "question", "follow_up": True, "reason": "a follow-up to the last question", "question": text, "other": f"{last['question']} {text}"}
    question, facts = r.get("question", text), False
    if r["kind"] == "question":
        ids = agents.scope(agent)
        if ids == []:
            res = _talk("This agent has no documents to use yet. Choose some in its settings, or upload a file.", {"reason": r["reason"]}, [{"state": "failed", "text": "The documents chosen for this agent no longer exist or were never uploaded."}], None)
        else:
            cfg = st.retrieval.model_copy(update={"filters": Filters(documents=ids or [])})
            last = history[-1] if history else None
            # only an unclear follow-up needs the conversation; otherwise the question already stands on its own
            talk = f"Earlier question: {last['question']}\nEarlier answer: {last['answer'][:300]}\n\n" if r.get("other") and last and last.get("answer") else ""
            for name, data in search(question, cfg, emit, role=agent["prompt"], talk=talk, other=r.get("other"), ask_as=text if talk else None):
                if name == "answer":
                    res = dict(data)
            res["kind"] = "document"
            first = {"state": "done", "text": f"Read this as {r['reason']}" + (f", and searched for “{question}”." if question.strip() != text.strip() else ".")}
            res["account"] = {**res["account"], "steps": [first, *res["account"]["steps"]]}
            facts = res["answerable"]
    else:
        with trace("conversation", text) as t:
            with span("route_message", "conversation", kind=r["kind"], sort=r.get("sort")):
                pass
            res = _converse(text, r, history, agent, st, emit, t.id)
            facts = res.pop("facts", False)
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
    keep = {"quotes": last["payload"].get("quotes") or [], "hits": last["payload"].get("hits") or [], "facts": True}
    if not st.provider:
        return _talk("I can only do that with a connected model.", r, [{"state": "failed", "text": "Changing the wording needs a language model, and none is connected."}], tid, limited=True) | {"facts": True}
    task = {"shorten": "Shorten this to one short sentence.", "translate": f"Translate this into {r.get('language')}.", "rephrase": "Change the wording as the user asks."}[r["sort"]]
    emit("progress", "Rewording the last answer")
    steps = [{"state": "skipped", "text": "No new search: this is the last answer in other words."}]
    try:
        out, open_ = cv.reword(last["answer"], f"{task} The user's words: {text}", agent, st, lambda t: emit("partial", t), r["sort"] == "translate" and (r.get("language") or "").lower() != "english")
    except LLMError as e:
        return _talk(last["answer"], r, [*steps, {"state": "failed", "text": f"The model could not be used: {e} This is the earlier answer."}], tid) | keep
    steps.append({"state": "failed" if open_ else "done", "text": "Compared names and numbers with the earlier answer" + (", and not everything could be confirmed." if open_ else ": nothing was added.")})
    return _talk(out, r, steps, tid, open_) | keep
