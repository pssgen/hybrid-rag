"""Rule-based names, product codes and acronyms. No LLM, so ingestion stays fast and repeatable."""
import re
from collections import Counter

STOP = set("""a an the this that these those it its he she they we you i his her their our your my me us them if when while after
before on in at by for from to of and or but not no nobody everyone each every all once new what who whom which how why where whose
is are was were be been do does did can could may might must should would will shall there here then than with without as so because
some any most however also during since until unless both either such one two three have has had about into over under between per via
please tell show give many much""".split())
NAME = re.compile(r"[A-Z][A-Za-z0-9]*(?:[-'&.][A-Za-z0-9]+)*(?:[ \t]+(?:of[ \t]+)?[A-Z0-9][A-Za-z0-9]*(?:[-'&][A-Za-z0-9]+)*){0,5}")
CODE_ID = re.compile(r"\b(?=[A-Za-z-]*\d)(?=[\d-]*[A-Za-z])[A-Za-z]{1,8}-?\d[\w-]*\b")
MONTHS = set("january february march april may june july august september october november december monday tuesday wednesday thursday friday saturday sunday table figure page section chapter appendix step note".split())
ABBREV = r"(?<!\bMr)(?<!\bMs)(?<!\bDr)(?<!\bvs)(?<!\bNo)(?<!\be\.g)(?<!\bi\.e)(?<!\bFig)(?<!\bInc)(?<!\bLtd)(?<!\betc)(?<!\b[A-Z])"
SENT = re.compile(ABBREV + r"(?<=[.!?])[\"')\]]?\s+(?=[A-Z0-9\"'(\[])|\n+")


def sentence_spans(text):
    """(start, end) of each sentence, without surrounding whitespace."""
    out, pos = [], 0
    for m in [*SENT.finditer(text), None]:
        a, b = pos, m.start() if m else len(text)
        seg = text[a:b]
        lead = len(seg) - len(seg.lstrip())
        if seg.strip():
            out.append((a + lead, a + len(seg.rstrip())))
        pos = m.end() if m else len(text)
    return out


def sentences(text):
    return [text[a:b] for a, b in sentence_spans(text)]


def entities_in(sentence, known=frozenset()):
    """A lone capitalised word opening a sentence only counts if it is seen mid-sentence elsewhere (`known`)."""
    found = {}
    for m in NAME.finditer(sentence):
        words = m.group().split()
        moved = False
        while words and words[0].lower() in STOP:
            words.pop(0)
            moved = True
        while words and (words[-1].lower() in STOP or words[-1].isdigit() and len(words) == 1):
            words.pop()
        if not words or words[0].lower() in MONTHS:
            continue
        name = " ".join(words).rstrip(".")
        if len(name) < 2 or name.isdigit():
            continue
        distinctive = any(ch.isdigit() for ch in name) or name.isupper()
        if len(words) == 1 and m.start() == 0 and not moved and not distinctive and name.lower() not in known:
            continue
        found[name.lower()] = name
    for m in CODE_ID.finditer(sentence):
        found.setdefault(m.group().lower(), m.group())
    return found


def kind_of(name):
    return "code" if any(c.isdigit() for c in name) else "acronym" if name.isupper() else "name"


def document_entities(units):
    """units: [(text, heading)] -> per unit {key: name}. The heading names the subject, so it belongs to each unit."""
    known = Counter(k for text, _ in units for s in sentences(text) for k in entities_in(s))
    out = []
    for text, heading in units:
        ents = {k: v for k, v in entities_in("x " + heading, known).items() if k in known or any(c.isdigit() for c in k)} if heading else {}
        for s in sentences(text):
            ents |= entities_in(s, known)
        out.append(ents)
    return out, known
