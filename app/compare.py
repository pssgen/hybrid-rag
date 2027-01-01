"""Comparisons between two named things: 'Which runs longer, the K7 or the K9, and by how many hours?'
Both values are taken from sentences about exactly that thing, then compared by calculation. If one is missing, it says which."""
import re

from .entities import entities_in, sentence_spans
from .query import codes, stem

UNITS = {"time": {"ms": .001, "millisecond": .001, "s": 1, "sec": 1, "second": 1, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600, "day": 86400, "week": 604800, "month": 2629800, "year": 31557600},
         "weight": {"mg": 1e-6, "g": .001, "gram": .001, "kg": 1, "kilogram": 1, "kilo": 1, "t": 1000, "ton": 1000, "tonne": 1000, "lb": .4536, "pound": .4536, "oz": .02835, "ounce": .02835},
         "length": {"mm": .001, "millimetre": .001, "millimeter": .001, "cm": .01, "centimetre": .01, "centimeter": .01, "m": 1, "metre": 1, "meter": 1, "km": 1000, "kilometre": 1000, "kilometer": 1000, "inch": .0254, "ft": .3048, "foot": .3048, "feet": .3048, "mile": 1609.3},
         "speed": {"km/h": 1 / 3.6, "kmh": 1 / 3.6, "mph": .44704, "m/s": 1, "metres per second": 1, "meters per second": 1, "metre per second": 1},
         "money": {"€": 1, "eur": 1, "euro": 1, "$": 1, "usd": 1, "dollar": 1, "£": 1, "gbp": 1}}
# word -> (+1 if more wins, kinds that can be meant)
WORDS = {**{w: (1, ["time", "length"]) for w in ("longer", "longest")}, **{w: (-1, ["time", "length"]) for w in ("shorter", "shortest")}, **{w: (1, ["weight"]) for w in ("heavier", "heaviest")}, **{w: (-1, ["weight"]) for w in ("lighter", "lightest")},
         **{w: (1, ["speed"]) for w in ("faster", "fastest", "quicker")}, **{w: (-1, ["speed"]) for w in ("slower", "slowest")}, "cheaper": (-1, ["money"]), "cheapest": (-1, ["money"]), "pricier": (1, ["money"]), "expensive": (1, ["money"]),
         **{w: (1, ["length"]) for w in ("taller", "wider", "higher", "deeper", "further", "farther")}, "stronger": (1, ["weight"])}
KIND_OF = [(r"\b(?:weigh|weight|carry|carries|payload|load|lift|kg|kilos?)\b", ["weight"]), (r"\b(?:run|runs|last|lasts|charge|battery|hours?|minutes?|days?)\b", ["time"]), (r"\b(?:speed|fast)\b", ["speed"]), (r"\b(?:price|cost|costs|expensive|euros?|dollars?)\b", ["money"]), (r"\b(?:long|length|height|metres?|meters?)\b", ["length"])]
DIFFER = ("difference", "differ", "compare", "comparison", "versus", "vs")
TRIGGER = re.compile(r"\b(" + "|".join(WORDS) + r"|more|less|difference|differ|compare|comparison|versus|vs)\b", re.I)


NUMERALS = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred".split(), [*range(1, 21), 30, 40, 50, 60, 70, 80, 90, 100]))
NUM = r"\d[\d,]*(?:\.\d+)?|(?:" + "|".join(NUMERALS) + r")\b"


def things(q):
    names = sorted(codes(q), key=q.find)
    rest = [n for k, n in entities_in("x " + q).items() if not any(c in n for c in names)]
    return list(dict.fromkeys(names + sorted(rest, key=q.find)))


def parse(q):
    """{things, sign, kinds, by} or None if this is not a comparison of two named things."""
    m = TRIGGER.search(q)
    if not m:
        return None
    two = things(q)
    if len(two) != 2:
        return None
    w = m[1].lower()
    sign, kinds = WORDS.get(w, (-1 if w == "less" else 1, []))
    named = next((k for p, k in KIND_OF if re.search(p, q, re.I)), None)
    if named and (not kinds or named[0] in kinds):
        kinds = named
    if not kinds:
        return None
    return {"things": two, "sign": sign, "kinds": kinds, "difference": w in ("difference", "differ") or bool(re.search(r"\bby how (?:much|many)\b|\bhow (?:much|many) (?:\w+ )?(?:more|less|longer|heavier|faster|lighter|shorter)\b", q, re.I)), "word": w}


def quantities(text, kind):
    """[(value, unit, base value, start, end)]"""
    out = []
    units = "|".join(sorted(map(re.escape, UNITS[kind]), key=len, reverse=True))
    pat = rf"([€$£])\s?(\d[\d,]*(?:\.\d+)?)|(?<![\w.])({NUM})[\s-]*({units})(?:e?s)?(?![\w/])" if kind == "money" else rf"(?<![\w.])({NUM})[\s-]*({units})(?:e?s)?(?![\w/])"
    for m in re.finditer(pat, text, re.I):
        g = [x for x in m.groups() if x]
        num, unit = (g[1], g[0]) if g[0] in "€$£" else (g[0], g[1])
        v = float(NUMERALS.get(num.lower()) or num.replace(",", ""))
        if kind == "length" and re.match(r"\s+per\b", text[m.end():]):
            continue
        out.append((v, text[m.start():m.end()], v * UNITS[kind][unit.lower()], m.start(), m.end()))
    return out


def find_value(thing, other, kinds, ctx, q):
    """The one quantity of the right kind in a sentence about `thing` and not about the other one."""
    has = lambda n, s: re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", s, re.I)
    hints = {stem(w) for w in re.findall(r"[a-z]{3,}", q.lower())}
    found = []
    for i, h in enumerate(ctx, 1):
        if h["kind"].startswith("table") or h["kind"] == "code":
            continue
        about = bool(has(thing, h["heading"]) or has(thing, h["title"])) and not has(other, h["text"])
        for a, b in sentence_spans(h["text"]):
            s = h["text"][a:b]
            if has(other, s) or not (has(thing, s) or about):
                continue
            for k in kinds:
                qs = quantities(s, k)
                if qs:
                    near = lambda x: len(hints & {stem(w) for w in re.findall(r"[a-z]{3,}", s[max(x[3] - 40, 0):x[4] + 15].lower())})
                    best = max(qs, key=near)
                    if len(qs) == 1 or near(best) > sorted(map(near, qs))[-2]:
                        found.append({"kind": k, "value": best[0], "shown": best[1], "base": best[2], "sentence": s, "source": i, "score": (bool(has(thing, s)), near(best))})
    return sorted(found, key=lambda f: f["score"], reverse=True)


def solve(q, ctx):
    """None if not a comparison; otherwise {answer, sentence, facts, op} or {missing: reason}."""
    p = parse(q)
    if not p:
        return None
    a, b = p["things"]
    fa, fb = find_value(a, b, p["kinds"], ctx, q), find_value(b, a, p["kinds"], ctx, q)
    pair = next(((x, y) for x in fa for y in fb if x["kind"] == y["kind"]), None)
    what = {"time": "duration", "weight": "weight", "length": "length", "speed": "speed", "money": "price"}[p["kinds"][0]]
    if not pair:
        gone = [n for n, f in ((a, fa), (b, fb)) if not f]
        return {"missing": f"The documents give no {what} for {' or '.join(gone or [a, b])}, so the two cannot be compared."}
    x, y = pair
    # sources may give several values for the same thing; the comparison still stands if it comes out the same for all of them
    rivals = lambda best, fs: [f for f in fs if f["kind"] == best["kind"] and f["score"] == best["score"]]
    xs, ys = rivals(x, fa), rivals(y, fb)
    if len({f["base"] for f in xs}) > 1 or len({f["base"] for f in ys}) > 1:
        wins = {(f["base"] > g["base"]) - (f["base"] < g["base"]) for f in xs for g in ys}
        shown = lambda fs: " or ".join(dict.fromkeys(f["shown"] for f in fs))
        if len(wins) > 1 or 0 in wins or p["word"] in DIFFER:
            return {"missing": f"The documents give different {what} values ({a}: {shown(xs)}; {b}: {shown(ys)}), so the two cannot be compared reliably."}
        win = a if wins.pop() * p["sign"] > 0 else b
        facts = list({f["sentence"]: f for f in xs + ys}.values())
        return {"answer": f"{win} ({a}: {shown(xs)}; {b}: {shown(ys)}, depending on the source)", "sentence": "", "facts": facts, "op": "comparison"}
    d = x["base"] - y["base"]
    unit = re.sub(rf"^[€$£]?\s?(?:{NUM})[\s-]*", "", x["shown"], flags=re.I)
    scale = x["base"] / x["value"] if x["value"] else 1
    diff = f"{abs(d) / scale:,.2f}".rstrip("0").rstrip(".")
    gap = f"{x['shown'][0]}{diff}" if x["shown"][0] in "€$£" else f"{diff} {unit}"
    if d == 0:
        answer = f"Neither: both have {x['shown']}"
    elif p["word"] in DIFFER:
        answer = f"{gap} ({a}: {x['shown']}, {b}: {y['shown']})"
    else:
        win = a if d * p["sign"] > 0 else b
        answer = f"{win}, by {gap}"
    return {"answer": answer, "sentence": f"{a}: {x['shown']}. {b}: {y['shown']}. Difference: {gap}.", "facts": [x, y], "op": "comparison"}
