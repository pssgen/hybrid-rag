"""Local ONNX models: embeddings, cross-encoder, NLI (entailment) and extractive QA. Loaded on first use."""
import os
import threading
from functools import lru_cache

import numpy as np

from .settings import EMBED_MODELS, ROOT

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
CACHE = str(ROOT / "models")
NLI_REPO, NLI_FILE = "cross-encoder/nli-deberta-v3-small", "onnx/model_quint8_avx2.onnx"
QA_REPO, QA_FILE = "onnx-community/tinyroberta-squad2-ONNX", "onnx/model_fp16.onnx"
# ONNX defaults to every core, which on laptops with mixed core types is about three times slower than a few
THREADS = int(os.getenv("MODEL_THREADS", "0")) or max(2, min(6, (os.cpu_count() or 4) // 2))
_load = threading.Lock()       # lru_cache alone would let two threads load the same model twice
_cpu = threading.Semaphore(2)  # more parallel sessions than this only thrash the CPU


@lru_cache
def _embedder(model):
    from fastembed import TextEmbedding
    return TextEmbedding(model, cache_dir=CACHE, threads=THREADS)


@lru_cache
def _reranker(model):
    from fastembed.rerank.cross_encoder import TextCrossEncoder
    return TextCrossEncoder(model, cache_dir=CACHE, threads=THREADS)


def _hub(repo, file):
    from huggingface_hub import hf_hub_download
    try:
        return hf_hub_download(repo, file, cache_dir=CACHE, local_files_only=True)
    except Exception:
        return hf_hub_download(repo, file, cache_dir=CACHE)


@lru_cache
def _onnx(repo, file):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    opts.intra_op_num_threads = THREADS
    tok = Tokenizer.from_file(_hub(repo, "tokenizer.json"))
    # set once here: changing it per call is not safe when several threads share the tokenizer
    tok.enable_truncation(512, strategy="only_first" if repo == NLI_REPO else "only_second")
    return ort.InferenceSession(_hub(repo, file), opts, providers=["CPUExecutionProvider"]), tok


@lru_cache
def _counter():
    from tokenizers import Tokenizer
    tok = Tokenizer.from_str(_get(_embedder, next(iter(EMBED_MODELS))).model.tokenizer.to_str())
    tok.no_truncation()
    tok.no_padding()
    return tok


def _get(loader, *args):
    with _load:
        return loader(*args)


def token_offsets(text):
    return _counter().encode(text, add_special_tokens=False).offsets


def count_tokens(text):
    return len(token_offsets(text))


def _by_length(texts, fn):
    """Run fn on texts sorted by length, so short ones are not padded to the longest, and restore the order."""
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out = [None] * len(texts)
    for i, r in zip(order, fn([texts[i] for i in order])):
        out[i] = r
    return out


def embed(texts, model=next(iter(EMBED_MODELS))):
    texts = list(texts)
    if not texts:
        return []
    m = _get(_embedder, model)
    with _cpu:
        return _by_length(texts, lambda xs: [v.tolist() for v in m.embed(xs, batch_size=16)])


@lru_cache(maxsize=512)
def embed_query(text, model=next(iter(EMBED_MODELS))):
    m = _get(_embedder, model)
    with _cpu:
        return tuple(next(iter(m.query_embed([text]))).tolist())


def _remember(kind, keys, fn):
    """Reuse scores within one question: retries and later hops often see the same passages again. fn gets the missing positions."""
    from .observability import current
    t = current()
    memo = t.memo if t else {}
    todo = list(dict.fromkeys(k for k in keys if (kind, k) not in memo))
    pos = {k: i for i, k in reversed(list(enumerate(keys)))}
    for k, v in zip(todo, fn([pos[k] for k in todo]) if todo else []):
        memo[kind, k] = v
    return [memo[kind, k] for k in keys]


def rerank_scores(query, texts, model="Xenova/ms-marco-MiniLM-L-6-v2"):
    texts = list(texts)
    return _remember("rerank", [(model, query, t) for t in texts], lambda idx: _rerank(query, [texts[i] for i in idx], model))


def _rerank(query, texts, model):
    m = _get(_reranker, model)
    with _cpu:
        return _by_length(list(texts), lambda xs: [float(s) for s in m.rerank(query, xs, batch_size=4)])


def _run(sess, encs, pad_id):
    n = max(len(e.ids) for e in encs)
    feeds = {"input_ids": np.array([e.ids + [pad_id] * (n - len(e.ids)) for e in encs], np.int64),
             "attention_mask": np.array([e.attention_mask + [0] * (n - len(e.ids)) for e in encs], np.int64),
             "token_type_ids": np.array([e.type_ids + [0] * (n - len(e.ids)) for e in encs], np.int64)}
    names = {i.name for i in sess.get_inputs()}
    with _cpu:
        return sess.run(None, {k: v for k, v in feeds.items() if k in names})


def _softmax(x):
    e = np.exp(x - x.max(-1, keepdims=True))
    return e / e.sum(-1, keepdims=True)


def nli(pairs):
    """[(premise, hypothesis)] -> [{contradiction, entailment, neutral}] probabilities."""
    if not pairs:
        return []
    order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][0]) + len(pairs[i][1]))
    return [r for _, r in sorted(zip(order, _nli([pairs[i] for i in order])), key=lambda x: x[0])]


def _nli(pairs):
    sess, tok = _get(_onnx, NLI_REPO, NLI_FILE)
    out = []
    for i in range(0, len(pairs), 4):
        batch = [tok.encode(p, h) for p, h in pairs[i:i + 4]]
        probs = _softmax(_run(sess, batch, 0)[0].astype(np.float32))
        out += [{"contradiction": float(a), "entailment": float(b), "neutral": float(c)} for a, b, c in probs]
    return out


def qa(question, texts, max_answer=40):
    return [dict(a) for a in _remember("qa", [(question, t) for t in texts], lambda idx: _qa(question, [texts[i] for i in idx], max_answer))]


def _qa(question, texts, max_answer):
    """Best answer span per text. `margin` > 0 means the model prefers the span over 'no answer' (SQuAD 2)."""
    sess, tok = _get(_onnx, QA_REPO, QA_FILE)
    out = []
    for i in range(0, len(texts), 3):
        encs = [tok.encode(question, t) for t in texts[i:i + 3]]
        start, end = (x.astype(np.float32) for x in _run(sess, encs, 1)[:2])
        for j, e in enumerate(encs):
            n = len(e.ids)
            ctx = np.array([s == 1 for s in e.sequence_ids])
            s, d = np.where(ctx, start[j][:n], -1e9), np.where(ctx, end[j][:n], -1e9)
            score = np.triu(s[:, None] + d[None, :]) + np.tril(np.full((n, n), -1e9), -1)
            score = np.where(np.triu(np.ones((n, n)), max_answer) > 0, -1e9, score)
            a, b = np.unravel_index(score.argmax(), score.shape)
            null = float(start[j][0] + end[j][0])
            cs, ce = e.offsets[a][0], e.offsets[b][1]
            raw = texts[i + j][cs:ce]
            lead = len(raw) - len(raw.lstrip())
            out.append({"answer": raw.strip(), "start": cs + lead, "end": ce, "margin": float(score[a, b]) - null})
    return out


def cosine_matrix(a, b):
    a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
    a /= np.linalg.norm(a, axis=1, keepdims=True) + 1e-9
    b /= np.linalg.norm(b, axis=1, keepdims=True) + 1e-9
    return a @ b.T
