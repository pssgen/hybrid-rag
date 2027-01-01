"""Reranking, near-duplicate removal and diversity."""
import re

from .models import cosine_matrix, embed, rerank_scores
from .observability import span


def passage(h):
    return f"{h['title']} > {h['heading']}\n{h['text']}"


def rerank(question, hits, cfg):
    """cross-encoder: its order alone. blend: its order fused with the retrieval order, which limits the damage
    when the cross-encoder misjudges a passage that several retrievers agree on."""
    pool = hits[:cfg.rerank_pool]
    if cfg.reranker == "none" or not pool:
        return pool
    with span("rerank", "reranking", model=cfg.rerank_model, strategy=cfg.reranker, candidates=len(pool)):
        for h, s in zip(pool, rerank_scores(question, [passage(h) for h in pool], cfg.rerank_model)):
            h["rerank"] = s
        pool.sort(key=lambda h: (-h["rerank"], h["id"]))
        for i, h in enumerate(pool, 1):
            h["ce_rank"] = i
        if cfg.reranker == "blend":
            pool.sort(key=lambda h: (-(1 / (10 + h["ce_rank"]) + 0.35 / (10 + h["fused_rank"])), h["id"]))
            # the retrievers' joint favourite always stays in view, so one reranker mistake cannot hide it
            first = next(i for i, h in enumerate(pool) if h["fused_rank"] == min(x["fused_rank"] for x in pool))
            if first > 3:
                pool.insert(3, pool.pop(first))
        return pool


def shingles(t):
    w = re.findall(r"\w+", t.lower())
    return {tuple(w[i:i + 4]) for i in range(max(len(w) - 3, 1))}


def deduplicate(hits, threshold):
    """Drop passages that mostly repeat a better one (overlapping windows, copied documents)."""
    keep, dropped, seen = [], [], []
    for h in hits:
        s = shingles(h["text"])
        same = next((k for k, t in zip(keep, seen) if len(s & t) / max(min(len(s), len(t)), 1) >= threshold), None)
        # a copy in another document is still a second source, so it is reported, not hidden
        if same:
            dropped.append({"id": h["id"], "duplicate_of": same["id"], "title": h["title"]})
            same.setdefault("also_in", []).append(h["title"]) if h["doc"] != same["doc"] else None
        else:
            keep.append(h)
            seen.append(s)
    return keep, dropped


def diversify(hits, lam, k, model):
    """Maximal marginal relevance over rank positions."""
    if lam <= 0 or len(hits) <= k:
        return hits
    sim = cosine_matrix(*[embed([h["text"] for h in hits], model)] * 2)
    picked, rest = [0], list(range(1, len(hits)))
    while rest:
        best = max(rest, key=lambda i: (1 - lam) / (1 + i) * 2 - lam * max(sim[i][j] for j in picked))
        picked.append(best)
        rest.remove(best)
    return [hits[i] for i in picked]
