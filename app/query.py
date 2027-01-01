"""Query understanding without an LLM: cleaning, decomposition, nested clauses for multi-hop, and expansion terms."""
import re
from collections import Counter

from .entities import CODE_ID, NAME, STOP

WH = r"(?:who|what|which|when|where|why|how|is|are|was|were|does|do|did|can|in|on|at|for|of)\b"
REL = r"(?:that|which|who|whose|where|(?:\w+ed|run|led|built|made|held|sold|won|kept|hit) (?:by|in|at|on|for|from|to|with)|responsible for|in charge of)"
NESTED = re.compile(rf"\b(?:the|a|an)\s+((?:[a-z][\w-]*\s+){{1,3}}?)({REL})\s+(.+?)\s*\??$")
REDUCED = re.compile(r"\bthe (person|team|company|customer|supplier|manager|product|project|department) ((?:[A-Z][\w-]*\s?)+?) ([a-z]+(?:s|ed))((?: to| for| with| by| on)?)(?= |\?|$)(.*)$")


def stem(w):
    w = w.lower().replace(",", "") if re.fullmatch(r"[\d,.]+", w) else w.lower()
    for suf, keep in (("ies", 3), ("ing", 4), ("ed", 3), ("es", 4), ("s", 3)):
        if w.endswith(suf) and len(w) - len(suf) >= keep and not w.endswith("ss"):
            return w[:-len(suf)] + ("y" if suf == "ies" else "")
    return w.rstrip("e") if len(w) > 4 else w


def content_terms(q):
    return {stem(t) for t in re.findall(r"[\w]+(?:[-.][\w]+)*", q) if t.lower() not in STOP and len(t) > 1}


def codes(q):
    return {m.group() for m in CODE_ID.finditer(q)}


def clean_query(q):
    return re.sub(r"\s+", " ", q).strip()


def follow_up(q, previous):
    """Resolve 'What about the HX-350?' or 'Who leads it?' against the previous question."""
    if not previous:
        return q
    if m := re.match(r"^(?:and\s+)?(?:what|how) about\s+(.+?)\??$", q, re.I):
        new = re.sub(r"^the\s+", "", m.group(1))
        old = [c for c in codes(previous)] or [n for n in _names(previous)]
        if old:
            return previous.replace(old[-1], new)
        return f"{previous.rstrip('?')} ({new})?"
    if re.search(r"\b(it|its|they|them|their|he|she|his|her|this|that)\b", q, re.I) and not codes(q) and not _names(q):
        subj = (list(codes(previous)) or _names(previous))[-1:]
        if subj:
            return re.sub(r"\b(it|they|them|he|she|this|that)\b", subj[0], re.sub(r"\b(its|their|his|her)\b", subj[0] + "'s", q, flags=re.I), count=1, flags=re.I)
    return q


def _names(q):
    out = []
    for m in NAME.finditer(q):
        words = m.group().split()
        while words and words[0].lower() in STOP:
            words.pop(0)
        if words:
            out.append(" ".join(words))
    return out


def nested(q):
    """'Who leads the team that built X?' -> ('Which team built X?', 'Who leads {}?')"""
    if m := REDUCED.search(q):
        noun, name, verb, prep, rest = m.groups()
        return f"Which {noun} does {name.strip()} {verb}{prep}?", f"{q[:m.start()]}{{}}{rest}".strip()
    m = NESTED.search(q)
    if not m or m.start() == 0:
        return None
    noun, rel, rest = m.group(1).strip(), m.group(2), m.group(3).rstrip("?")
    if {w.lower() for w in noun.split()} <= STOP or not (codes(rest) or _names(rest) or len(content_terms(rest)) >= 2):
        return None
    sub = {"where": f"At which {noun} did {rest}?", "whose": f"Which {noun} had {rest}?"}.get(rel)
    sub = sub or (f"Which {noun} {rest}?" if rel in ("that", "which", "who") else f"Which {noun} was {rel} {rest}?")
    return sub, f"{q[:m.start()]}{{}}?"


def decompose(q):
    """Independent parts of a compound question or a comparison."""
    parts = [p.strip() + "?" for p in q.split("?") if len(p.split()) > 2]
    if len(parts) > 1:
        return parts[:4]
    m = re.match(r"^(.+?)[,;]?\s+and\s+((?:who|what|which|when|where|why|how)\b.+)$", q, re.I)
    if m and len(m.group(1).split()) > 2:
        return [m.group(1).rstrip("?") + "?", m.group(2).rstrip("?") + "?"]
    if re.search(r"\b(compare|difference|differ|versus|vs|higher|lower|more|less|larger|smaller|faster|heavier|longer|than)\b", q, re.I):
        names = list(dict.fromkeys([*codes(q), *[n for n in _names(q) if not any(c in n for c in codes(q))]]))
        if len(names) == 2:
            return [q.replace(names[1], "").strip(), q.replace(names[0], "").strip()]
    return []


def expansion_terms(q, texts, n=4):
    """Pseudo relevance feedback: terms frequent in the best passages but missing from the question."""
    have, tf, df = content_terms(q), Counter(), Counter()
    form = {}
    for t in texts:
        seen = set()
        for w in re.findall(r"[A-Za-z][\w-]{3,}", t):
            s = stem(w)
            if w.lower() in STOP or s in have:
                continue
            tf[s] += 1
            form.setdefault(s, w.lower())
            seen.add(s)
        df.update(seen)
    return [form[s] for s, _ in sorted(tf.items(), key=lambda x: (-df[x[0]], -x[1], x[0]))[:n] if df[s] > 1]


TYPES = [(r"^who\b|\bwhose\b|which person", "person"), (r"^when\b|what (?:date|year|day|month)", "date"),
         (r"\b(price|cost|how much money|salary|budget|revenue|fee)\b", "amount"), (r"^how (?:many|much|long|fast|far|old|heavy|often|big|large|high|quickly|soon|tall|wide|deep)\b", "number")]


OPEN = re.compile(r"^(?:how (?!many|much|long|fast|far|old|heavy|often|big|large|high|quickly|soon|tall|wide|deep)|why\b|explain\b|describe\b|tell\b|summari[sz]e\b|what caused\b|what happen)", re.I)


def is_open(q):
    """Questions that need a statement, not a short span."""
    return bool(OPEN.match(q))


def answer_type(q):
    return next((t for p, t in TYPES if re.search(p, q, re.I)), "any")


def fits_type(kind, text):
    if kind in ("number", "amount"):
        return bool(re.search(r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|once|twice|daily|weekly|yearly|dozen)\b", text, re.I))
    if kind == "date":
        return bool(re.search(r"\d|january|february|march|april|may|june|july|august|september|october|november|december|monday|tuesday|wednesday|thursday|friday|saturday|sunday|night|day|week|year", text, re.I))
    return True
