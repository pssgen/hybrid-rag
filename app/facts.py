"""Properties of named things: what a question asks for, what a passage states, and whether the two are the same.

A fact is (thing, property, value, unit) read from the clause that states it. An answer to a question about a property is accepted only
if its clause states that property for that thing, in a unit of the right kind. Comparisons take one fact per thing and calculate."""
import re

from .entities import STOP, entities_in, sentence_spans
from .query import LOOKS, codes, stem

NUMERALS = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred".split(), [*range(1, 21), 30, 40, 50, 60, 70, 80, 90, 100]))
NUM = r"(?:\d[\d,]*(?:\.\d+)?|\.\d+|(?:" + "|".join(NUMERALS) + r")\b)"
# unit -> size in the base unit of its kind
UNITS = {
    "time": {"millisecond": .001, "ms": .001, "second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "h": 3600, "day": 86400, "week": 604800, "month": 2629800, "year": 31557600},
    "weight": {"milligram": 1e-6, "mg": 1e-6, "gram": .001, "gramme": .001, "g": .001, "kilogram": 1, "kilo": 1, "kg": 1, "tonne": 1000, "ton": 1000, "t": 1000, "pound": .45359, "lb": .45359, "ounce": .02835, "oz": .02835},
    "length": {"millimetre": .001, "millimeter": .001, "mm": .001, "centimetre": .01, "centimeter": .01, "cm": .01, "metre": 1, "meter": 1, "m": 1, "kilometre": 1000, "kilometer": 1000, "km": 1000, "inch": .0254, "foot": .3048, "feet": .3048, "ft": .3048, "yard": .9144, "mile": 1609.344},
    "speed": {"km/h": 1, "kmh": 1, "kph": 1, "kilometres per hour": 1, "kilometers per hour": 1, "mph": 1.609344, "miles per hour": 1.609344, "m/s": 3.6, "metres per second": 3.6, "meters per second": 3.6, "knot": 1.852, "metres per minute": .06},
    "volume": {"millilitre": .001, "milliliter": .001, "ml": .001, "centilitre": .01, "cl": .01, "litre": 1, "liter": 1, "l": 1, "gallon": 3.785, "cubic metre": 1000, "cubic meter": 1000},
    "power": {"watt": 1, "w": 1, "kilowatt": 1000, "kw": 1000, "horsepower": 745.7, "hp": 745.7}, "voltage": {"volt": 1, "v": 1, "kilovolt": 1000},
    "sound": {"decibel": 1, "db": 1}, "light": {"lumen": 1, "lm": 1}, "energy": {"kwh": 1, "kilowatt hour": 1, "wh": .001, "watt hour": .001}, "charge": {"mah": 1, "ah": 1000},
    "data": {"mb": 1, "megabyte": 1, "gb": 1000, "gigabyte": 1000, "tb": 1e6, "terabyte": 1e6}, "percent": {"%": 1, "percent": 1, "per cent": 1},
    "temperature": {"degrees celsius": 1, "degree celsius": 1, "°c": 1, "degree": 1, "° c": 1, "celsius": 1},
    "money": {"€": 1, "euro": 1, "eur": 1, "$": 1, "dollar": 1, "usd": 1, "£": 1, "gbp": 1, "rupee": 1, "inr": 1, "₹": 1}}
CURRENCY = {"€": "€", "euro": "€", "eur": "€", "$": "$", "dollar": "$", "usd": "$", "£": "£", "gbp": "£", "rupee": "₹", "inr": "₹", "₹": "₹"}
_ALL = {u: k for k, us in UNITS.items() for u in us}
_UNIT = "|".join(sorted(map(re.escape, _ALL), key=len, reverse=True))
QUANTITY = re.compile(rf"(?P<cur>[€$£₹])\s?(?P<cn>\d[\d,]*(?:\.\d+)?)|(?<![\w.,-])(?P<n>{NUM})[\s-]*(?P<u>{_UNIT})(?:e?s)?(?![\w/])(?!\s+per (?:second|minute|hour|day|week|month|year)\b)", re.I)

# property: kind of value, words that ask for it, words a clause uses to state it. The first match wins, so narrow ones come first.
PROPS = [
    ("warranty", "time", r"warrant\w*|guarantee\w*", r"warrant|guarantee|covered"),
    ("charging time", "time", r"(?:charging|recharging) time|(?:to|does|fully) (?:re)?charge\b(?! (?:last|hold))|take to (?:re)?charge", r"charging|recharg\w*|to charge|charges in|full charge takes"),
    ("running time", "time", r"battery life|run ?time|running time|endurance|\bruns?\b|\brunning\b|\blasts?\b|(?:on|per) (?:one |a (?:single )?)?(?:full )?charge|operat\w+ (?:time|for)", r"battery life|run ?time|endurance|\bruns?\b|\blasts?\b|\boperates\b|per charge|on one charge"),
    ("price", "money", r"\bprices?\b|\bcosts?\b|\bcostly|costlier|\bexpensive\b|\bcheap\w*|\bpric(?:ey|ier|iest|ed)\b|\bsells? for\b|^how much (?:is|are|was|were) (?:the |a |an )?(?: ?[a-z-]+)?\s*\??$|\bto buy\b", r"\bprices?d?\b|\bcosts?\b|\bsells?\b|\bsold for\b|\bretails?\b|\bcharged?\b|\bfee\b"),
    ("payload", "weight", r"\bpayload|\bload\b|\bcarr(?:y|ies|ied|ying)\b|\blifts?\b|\bhauls?\b|\blifting\b|\btransports?\b", r"payload|\bload\b|\bcarr(?:y|ies|ied)\b|\blifts?\b|\bhauls?\b|\btransports?\b"),
    ("weight", "weight", r"\bweigh\w*|\bmass\b|\bheav(?:y|ier|iest)\b|\blight(?:er|est|weight)\b|\btips? the scales", r"\bweigh\w*|\bmass\b|\bheavy\b|\bscales\b"),
    ("height", "length", r"\bheights?\b|\btall(?:er|est)?\b|^how high\b|\bhow high\b", r"\bheight\b|\btall\b|\bhigh\b"),
    ("width", "length", r"\bwidths?\b|\bwid(?:e|er|est)\b|\bnarrow\w*|\bbreadth\b|\bbroad\w*", r"\bwidth\b|\bwide\b|\bbreadth\b|\bbroad\b"),
    ("depth", "length", r"\bdepths?\b|\bdeep(?:er|est)?\b", r"\bdepth\b|\bdeep\b"), ("thickness", "length", r"\bthick\w*|\bthin(?:ner|nest)?\b", r"\bthick\w*"),
    ("diameter", "length", r"\bdiameter\b", r"\bdiameter\b"), ("range", "length", r"\bhow far\b|\brange\b|\bdistance\b|\bfurther\b|\bfarther\b|\bfarthest\b|\bfurthest\b", r"\brange\b|\bdistance\b|\bup to .* away\b|\breach\w*|\bflies\b|\btravels\b"),
    ("speed", "speed", r"\bspeeds?\b|\bfast(?:er|est)?\b|\bslow(?:er|est)?\b|\bquick(?:er|est)\b", r"\bspeed\b|\btravels?\b|\bfast\b|\breach\w*|\bmoves?\b|\bdrives?\b|\bflies\b"),
    ("temperature", "temperature", r"\btemperatures?\b|\bhot(?:ter|test)?\b|\bcold(?:er|est)?\b|\bhow warm\b|\bheat\b", r"\btemperature\b|\bwithstands?\b|\bhot\b|\bcold\b|\bheat\w*"),
    ("voltage", "voltage", r"\bvoltage\b|\bvolts?\b", r"voltage|volt|\bruns on\b|\bneeds\b"), ("power", "power", r"\bpower\b|\bwatts?\b|\bwattage\b|\bkilowatts?\b|\bconsum\w+", r"\bpower\b|\bdraws?\b|\bconsum\w+|\bwattage\b|\buses?\b|\brated\b"),
    ("loudness", "sound", r"\bloud\w*|\bnois\w+|\bquiet\w*|\bdecibels?\b|\bsound level\b", r"\bnoise\b|\bloud\b|\bsound\b|\bdecibel|\bquiet"), ("brightness", "light", r"\bbright\w*|\blumens?\b|\bdim(?:mer|mest)?\b|\bluminous", r"\bbright\w*|\blumen|\bshines\b|\blight output\b|\bgives\b|\bemits\b"),
    ("capacity", "volume", r"\bcapacit(?:y|ies)\b|\bholds?\b|\bvolume\b|\blit(?:re|er)s?\b|\bcontains?\b|\broom(?:y|ier|iest)\b", r"\bcapacity\b|\bholds?\b|\bvolume\b|\bcontains?\b|\btakes\b"),
    ("colour", "colour", r"\bcolou?rs?\b", r"\bcolou?rs?\b|\bpainted\b|\bcomes? in\b|\bavailable in\b|\bis\b|\bfinish\w*"),
    ("year of sale", "date", r"\bon sale\b|\bcome out\b|\bcame out\b|\breleased?\b|\blaunch\w*|\bintroduc\w+|\bon the market\b|\bavailable since\b", r"\bsale\b|\bcame out\b|\breleased\b|\blaunch\w*|\bintroduc\w+|\bmarket\b|\bdebut\w*"),
    ("year built", "date", r"\b(?:built|manufactured|produced|made)\b(?=.*$)(?<!\bin which country)", r"\bbuilt\b|\bmanufactured\b|\bproduced\b|\bproduction\b|\bmade\b"),
    ("age", "date", r"\bhow old\b|\bold(?:er|est)\b|\bnew(?:er|est)\b|\byoung(?:er|est)\b|\bage\b", r"\bbuilt\b|\bsale\b|\breleased\b|\blaunch\w*|\bintroduc\w+|\bcame out\b|\bfounded\b|\bborn\b|\bproduced\b|\bdates from\b|\bproduction\b|\bsince\b|\bestablished\b"),
]
ASK = {n: re.compile(a, re.I) for n, _, a, _ in PROPS}
SAY = {n: re.compile(s, re.I) for n, _, _, s in PROPS}
KIND = {n: k for n, k, _, _ in PROPS}
# comparative -> (+1 more wins / -1 less wins, property it implies or None when the question has to name one)
WORDS = {"heavier": (1, "weight"), "heaviest": (1, "weight"), "lighter": (-1, "weight"), "lightest": (-1, "weight"), "taller": (1, "height"), "tallest": (1, "height"), "wider": (1, "width"), "widest": (1, "width"), "broader": (1, "width"), "narrower": (-1, "width"), "narrowest": (-1, "width"),
         "deeper": (1, "depth"), "deepest": (1, "depth"), "shallower": (-1, "depth"), "thicker": (1, "thickness"), "thickest": (1, "thickness"), "thinner": (-1, "thickness"), "thinnest": (-1, "thickness"), "faster": (1, "speed"), "fastest": (1, "speed"), "quicker": (1, "speed"), "quickest": (1, "speed"), "slower": (-1, "speed"), "slowest": (-1, "speed"),
         "cheaper": (-1, "price"), "cheapest": (-1, "price"), "pricier": (1, "price"), "priciest": (1, "price"), "dearer": (1, "price"), "costlier": (1, "price"), "older": (-1, "age"), "oldest": (-1, "age"), "newer": (1, "age"), "newest": (1, "age"), "younger": (1, "age"), "youngest": (1, "age"),
         "louder": (1, "loudness"), "loudest": (1, "loudness"), "quieter": (-1, "loudness"), "quietest": (-1, "loudness"), "brighter": (1, "brightness"), "brightest": (1, "brightness"), "dimmer": (-1, "brightness"), "roomier": (1, "capacity"), "farther": (1, "range"), "further": (1, "range"),
         **{w: (1, None) for w in ("more", "most", "higher", "highest", "greater", "greatest", "longer", "longest", "larger", "largest", "bigger", "biggest", "better", "best", "stronger", "strongest")}, **{w: (-1, None) for w in ("less", "least", "lower", "lowest", "shorter", "shortest", "smaller", "smallest", "fewer", "fewest", "worse", "worst")}}
COMPARATIVE = re.compile(r"\b(" + "|".join(WORDS) + r")\b(?! than \d)", re.I)
DIFFER = re.compile(r"\b(?:difference|differ|compare[ds]?|comparison|versus|vs)\b", re.I)
GAP = re.compile(r"\bby how (?:much|many)\b|\bhow (?:much|many) (?:\w+ )?(?:" + "|".join(WORDS) + r")\b|\bdifference\b|\bdiffer\b", re.I)
LIGHT = {stem(w) for w in """maximum max top much many long have has had need needs use uses used get gets go goes come comes reach reaches one single time times first last can could may might must will would allow allowed possible exact exactly current
currently total overall rated stated say says according document documents tell name number year years month date day type kind sort two both each between either or than compare compared difference differ model thing item which one ones give given set size level up""".split()}
SAME = [{"found", "establish", "start", "begin", "creat"}, {"lead", "led", "head", "manag", "run", "chief", "director"}, {"mak", "mad", "manufactur", "produc", "built", "build"}, {"bas", "locat", "situat", "headquarter", "office", "sit"}, {"design", "draw", "drew"}, {"buy", "bought", "purchas"}, {"sell", "sold", "sal"}, {"writ", "wrote", "written", "author"},
        {"own", "belong"}, {"repair", "fix", "servic"}, {"end", "terminat", "cancel"}, {"cost", "pric"}, {"employ", "work", "staff", "hir"}, {"countr", "mad", "com"}]


def root(w):
    w = stem(w)
    for suf in ("er", "or", "ion", "ment", "e"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[:-len(suf)]
            break
    return w


def roots(text):
    return {root(t) for t in re.findall(r"[^\W_]+", text) if t.lower() not in STOP and len(t) > 1}


def known(r, have):
    return r in have or any(r in g and g & have for g in SAME)


# --- the question -----------------------------------------------------------------------------------------------
def things(q):
    """Named things in the question, in order: 'Ember 400', 'HX-200', 'K7'."""
    names = {n for n in codes(q)}
    for m in re.finditer(r"\b[A-Z][\w&-]*(?: [A-Z][\w&-]*)* \d[\w-]*\b", q):  # a word and a number form one name
        names = {n for n in names if n not in m.group()} | {re.sub(r"^(?:Which|What|Who|When|Where|How|Is|Are|Does|Do|Did|Can|The|Between|Of|Compare|Model) ", "", m.group())}
    for n in entities_in("x " + q).values():
        if not any(n in k or k in n for k in names):
            names.add(n)
    return sorted((n for n in names if not n.isdigit()), key=q.find)


def prop_of(text):
    return next((n for n, *_ in PROPS if ASK[n].search(text)), None)


def asked_unit(q):
    # a unit at the end decides: 'For how many hours does it run, in minutes?'
    m = re.search(rf"\bin ({_UNIT})(?:e?s)?\s*[?.]?$", q, re.I) or re.search(rf"\bhow many ({_UNIT})(?:e?s)?\b", q, re.I)
    return m[1].lower() if m else None


FORM = re.compile(r"^(?:(?:and|so|ok|please|tell me|do you know|can you tell me|i need to know|i want to know)[, ]+)*(?:what|which|how|who|whose|whom|when|where|since when|in (?:what|which)|on (?:what|which)|up to what|from what|for how|at what|with what|the|is|are|does|do)\b", re.I)


def understand(q):
    """{prop, kind, things, left, part, unit, form}; form: value | compare | None when this is not about a property."""
    names = things(q)
    rest = q
    for n in names:
        rest = re.sub(rf"(?<![\w-]){re.escape(n)}(?:'s|’s)?(?![\w-])", " ", rest)
    low = re.sub(r"\s+", " ", rest).strip()
    out = {"things": names, "unit": asked_unit(q), "gap": bool(GAP.search(q)), "sign": 0, "word": None, "noun": None, "part": set(), "form": None, "prop": prop_of(low), "q": q}
    words = [m[1].lower() for m in COMPARATIVE.finditer(re.sub(r"\bat (?:most|least)\b|\bmost of\b|\b(?:higher|lower) education\b", " ", low))]
    picked = re.match(r"^(?:and |so )?(?:which|what)\b(?! (?:is|was|are|were) the (?!\w+(?:er|est)\b|most|least))", low, re.I) or re.search(r"\bof the (?:two|three|four|\d+)\b|\bwhich (?:one|of)\b", low, re.I)
    if words and (len(names) >= 2 or picked) or (DIFFER.search(low) and len(names) == 2):
        w = next((x for x in words if WORDS[x][1]), words[0] if words else "difference")
        sign, implied = WORDS.get(w, (1, None))
        prop = implied or out["prop"]
        if not implied and w in ("longer", "longest", "shorter", "shortest") and not prop:
            prop = "length"
        noun = re.search(r"\b(?:which|what|of the (?:two|three|four|\d+)|which of the)\s+(?!is\b|one\b|of\b|has\b|are\b|does\b|thing)([a-z][\w-]+)", low, re.I)
        age = prop in ("age", "year of sale", "year built") and w in ("more", "most", "longer", "longest")
        return {**out, "form": "compare", "prop": prop, "kind": KIND.get(prop), "sign": -sign if age else sign, "word": w, "noun": root(noun[1]) if noun else None, "nounword": noun[1] if noun else None}
    if not FORM.match(q.strip()):
        return out
    out["kind"] = KIND.get(out["prop"])
    if re.match(r"^(?:in |from )?(?:what|which) countr", low, re.I) or re.match(r"^where\b", low, re.I):
        out["prop"], out["kind"] = None, "country" if "countr" in low.lower() else None
    elif re.match(r"^who(?:se|m)?\b", low, re.I):
        out["prop"], out["kind"] = None, "person"
    elif re.match(r"^(?:when|since when|in (?:what|which) year|what year|on (?:what|which) date)\b", low, re.I):
        out["kind"] = "date"
        if out["prop"] and KIND[out["prop"]] != "date":
            out["prop"] = None
    elif out["kind"] == "date" and not re.search(r"\bhow old\b|\bage\b", low, re.I):
        out["prop"], out["kind"] = None, None
    used = {root(w) for m in (ASK[out["prop"]].finditer(low) if out["prop"] else ()) for w in re.findall(r"\w+", m.group())}
    if re.match(r"^(?:in |at |from )?(?:what|which) (?:city|town|place|location|region|building)\b", low, re.I):
        used |= {root(w) for w in ("city", "town", "place", "location", "region", "building")}
    if out["kind"] == "country":
        used |= {"country", "countri", "countr"}
    unit_words = {root(w) for w in _ALL if w.isalpha() and len(w) > 2}
    out["left"] = {r for r in roots(low) if r not in used and r not in {root(w) for w in LIGHT} and r not in LIGHT and r not in unit_words and not r.isdigit()}
    # 'How long is the cable of the X', 'How old is the designer of the X': it is about the part, not about the thing
    if names and (m := re.search(r"\bthe ([a-z][\w-]+(?: [a-z][\w-]+)?) (?:of|on|in|for) (?:the |a )?" + re.escape(names[0]), q)):
        out["part"] = {r for r in roots(m[1]) if r not in used and r not in LIGHT}
    if not names and re.match(r"^how (?:fast|quick|quickly)\b", low, re.I):  # 'How fast does it stop' asks for a time, 'how fast is it' for a speed
        return out
    # 'What is the serial number of X' and 'What voltage does X need' name a property even if it is none of the known ones
    nominal = names and (re.match(r"^(?:what|which) (?:is|was|are|were) (?:the |its )?[\w -]{2,40} (?:of|for)\b", low, re.I) or re.match(r"^(?:what|which) (?:is|was|are|were)\s+[\w-]+(?: [\w-]+)?\s*\??$", low, re.I)
                         or re.match(r"^(?:what|which|how many) (?!should|would|could|can|do|does|did|is|are|was|were|will|may|must)[\w-]+(?: [\w-]+)? (?:does|do|did|has|have|can|is|are)\b", low, re.I) or re.match(r"^how (?!is\b|are\b|do\b|does\b|did\b|can\b|to\b|much\b|many\b)[\w-]+", low, re.I))
    out["form"] = "value" if out["prop"] or out["kind"] or nominal else None
    return out


# --- the passages -----------------------------------------------------------------------------------------------
def sibling_pattern(name):
    """Other things named the same way: 'Ember 400' -> 'Ember 150', 'HP-340' -> 'HP-120'."""
    if m := re.fullmatch(r"(.*?[A-Za-z&]) ?(\d[\w-]*)", name):
        sep = " " if " " + m[2] in name else ""
        return re.escape(m[1]) + re.escape(sep) + r"\d[\w-]*"
    if m := re.fullmatch(r"([A-Za-z]+)(-?)(\d+)([A-Za-z]*)", name):
        return m[1] + m[2] + r"\d+[A-Za-z]*"
    return re.escape(name)


def mentions(text, patterns):
    return sorted({(m.start(), m.end(), m.group()) for p in patterns for m in re.finditer(rf"(?<![\w-])(?:{p})(?![\w-])", text)})


def about(h, pos, name, patterns):
    """Is the text at this position about `name`? The last thing named before it counts, then the section, then a later mention in the sentence."""
    text, same = h["text"], lambda n: n.lower() == name.lower()
    before = [m for m in mentions(text, patterns) if m[0] <= pos]
    if before:
        return same(before[-1][2])
    for where in (h["heading"].split(" > ")[-1], h["title"], h["heading"]):
        found = mentions(where, patterns)
        if found:
            return any(same(m[2]) for m in found) and len({m[2].lower() for m in found}) == 1
    a, b = next(((a, b) for a, b in sentence_spans(text) if a <= pos < b), (pos, pos))
    # 'founded in 1987 by Mara' says nothing about Mara's age
    later = [m for m in mentions(text, patterns) if a <= m[0] < b and not re.search(r"\b(?:by|of|from|to|for|with|at|in)\s+(?:the |a |an )?$", text[a:m[0]], re.I)]
    return bool(later) and same(later[0][2])


def clause_at(text, pos):
    a, b = next(((a, b) for a, b in sentence_spans(text) if a <= pos < b), (0, len(text)))
    cuts = [a] + [a + m.end() for m in re.finditer(r"[,;]\s+|\s(?:and|but|while|whereas)\s", text[a:b])] + [b]
    i = max(k for k, c in enumerate(cuts) if c <= pos)
    return cuts[i], cuts[min(i + 1, len(cuts) - 1)], (a, b)


def quantities(text, kind=None):
    for m in QUANTITY.finditer(text):
        unit = (m["cur"] or m["u"]).lower()
        k = _ALL.get(unit) or next((kk for kk, us in UNITS.items() if unit in us), None)
        if kind and k != kind:
            continue
        n = m["cn"] or m["n"]
        v = float(NUMERALS.get(n.lower()) or n.replace(",", ""))
        yield {"kind": k, "value": v, "unit": unit, "base": v * UNITS[k][unit], "shown": m.group().strip(), "start": m.start(), "end": m.end()}


def stated(h, prop, name=None, patterns=()):
    """Facts for one property in a passage, each with the sentence that states it."""
    out, kind, text = [], KIND[prop], h["text"]
    if h["kind"].startswith("table") or h["kind"] == "code":
        return out
    if kind in ("date", "colour"):
        pat = re.compile(r"\b(?:1[5-9]|20)\d\d\b" if kind == "date" else LOOKS["colour"], re.I)
        found = [{"kind": kind, "value": float(m.group()) if kind == "date" else 0.0, "unit": "", "base": float(m.group()) if kind == "date" else 0.0, "shown": m.group(), "start": m.start(), "end": m.end()} for m in pat.finditer(text)]
    else:
        found = list(quantities(text, kind))
    for f in found:
        a, b, (sa, sb) = clause_at(text, f["start"])
        part = text[a:b]
        if not SAY[prop].search(part):
            continue
        # a clause that states a narrower property of the same kind does not state this one
        rival = next((n for n, k, *_ in PROPS if k == kind and n != prop and SAY[n].search(part) and kind in ("weight", "length", "time")), None)
        if rival and prop != "age":
            near = lambda n: min(abs(m.start() + a - f["start"]) for m in SAY[n].finditer(part))
            if near(rival) < near(prop):
                continue
        if name and not about(h, f["start"], name, patterns):
            continue
        out.append({**f, "sentence": text[sa:sb], "clause": part, "h": h})
    return out


# --- single values ----------------------------------------------------------------------------------------------
def convert(f, unit):
    """'3 years (36 months)' or None if the units do not fit together."""
    kind = _ALL.get(unit)
    if kind != f["kind"] or (kind == "money" and CURRENCY.get(unit) != CURRENCY.get(f["unit"])) or kind == "temperature":
        return None
    per = UNITS[kind][unit]
    v = f["base"] / per
    if unit == "year" and f["unit"] == "month":
        v = f["value"] / 12
    elif unit == "month" and f["unit"] == "year":
        v = f["value"] * 12
    v = round(v, 4) if abs(v) < 1000 else round(v, 1)
    return f"{v:,.4f}".rstrip("0").rstrip(".") + f" {unit}{'' if v == 1 or len(unit) < 3 and unit.isalpha() else 's' if not unit.endswith('s') and unit != 'feet' else ''}"


def lookup(u, passages):
    """Facts that answer a question for one value, best passage first."""
    if u["form"] != "value" or not u["prop"] or len(u["things"]) > 1 or u["part"]:
        return []
    name = u["things"][0] if u["things"] else None
    pats = [sibling_pattern(name)] if name else []
    out = []
    for h in passages:
        whole = roots(f"{h['title']} {h['heading']} {h['text']}")
        if all(known(r, whole) for r in u["left"]):
            out += stated(h, u["prop"], name, pats)
    return out


def accept(u, answer, start, h):
    """Does the passage state this answer as the property asked for, about the thing asked for? start: where the answer stands."""
    if u["form"] != "value":
        return True
    text = h["text"]
    whole = roots(f"{h['title']} {h['heading']} {h['text']}")
    table = h["kind"].startswith("table") or h["kind"] == "code"
    name = u["things"][0] if len(u["things"]) == 1 else None
    a, b, (sa, sb) = clause_at(text, start)
    clause, sentence = text[a:b], text[sa:sb]
    if u["prop"] and not table:
        facts = [f for f in lookup({**u, "left": set() if not name else u["left"]}, [h]) if f["start"] < start + len(answer) and f["end"] > start]
        if name:
            return bool(facts)
        return bool(facts) or bool(SAY[u["prop"]].search(sentence) and not any(True for _ in quantities(answer)) and u["kind"] is None)
    if u["kind"] in LOOKS and not re.search(LOOKS[u["kind"]], answer, 0 if u["kind"] == "person" else re.I):
        return False
    if name and not table and re.search(r"\d", name) and not about(h, start, name, [sibling_pattern(name)]):
        return False
    if u["part"] and not table and not all(known(r, roots(clause)) for r in u["part"]):
        return False
    if not u["left"]:
        return True
    here = roots(sentence) | roots(h["heading"].split(" > ")[-1])
    if name and re.search(r"\d", name) and not table:  # a property of one exact thing: every word has to be accounted for
        return any(known(r, roots(clause)) for r in u["left"]) and all(known(r, whole) for r in u["left"])
    return any(known(r, here if not table else whole) for r in u["left"])


def backed(u, claim, h):
    """Does a statement written by a model rest on a passage that states the property asked for?"""
    if u["form"] != "value":
        return True
    at, end = claim.get("quote_start"), claim.get("quote_end")
    if at is None:
        return False
    if u["prop"]:
        facts = [f for f in lookup(u, [h]) if f["start"] < end and f["end"] > at] or [f for f in lookup(u, [h]) if h["text"][at:end] in f["sentence"]]
        nums = {f"{v['base']:.6g}" for v in quantities(claim["text"], u["kind"])} if u["kind"] in UNITS else set()
        return bool(facts) and (not nums or any(f"{f['base']:.6g}" in nums for f in facts))
    _, _, (a, b) = clause_at(h["text"], at)
    return accept(u, h["text"][at:end], at, h) or accept(u, h["text"][a:b], a, h)


# --- comparisons ------------------------------------------------------------------------------------------------
def compare(u, passages):
    """None if this is no comparison, else {answer, facts, ...} or {missing: why not}. Never a winner without a value for every thing."""
    if u["form"] != "compare":
        return None
    prop, names = u["prop"], u["things"]
    if not prop:
        return {"missing": "I cannot tell which property to compare."}
    if KIND[prop] == "colour":
        return {"missing": "These values cannot be ranked."}
    if len(names) < 2:
        names = members(u, passages, names)
        if len(names) < 2:
            return {"missing": "I could not find two things to compare."}
    pats = list(dict.fromkeys(sibling_pattern(n) for n in names))
    got = {n: [f for h in passages for f in stated(h, prop, n, pats)] for n in names}
    gone = [n for n in names if not got[n]]
    if gone:
        return {"missing": f"The documents give no {prop} for {' or '.join(gone[:3])}, so I cannot compare."}
    sets = {n: {f["base"]: f for f in reversed(fs)} for n, fs in got.items()}
    if KIND[prop] == "money" and len({CURRENCY[f["unit"]] for fs in got.values() for f in fs}) > 1:
        return {"missing": "The prices are in different currencies."}
    best = lambda n: max(u["sign"] * v for v in sets[n])
    worst = lambda n: min(u["sign"] * v for v in sets[n])
    order = sorted(names, key=best, reverse=True)
    win, second = order[0], order[1]
    shown = lambda n: " or ".join(f["shown"] for f in sets[n].values())
    listing = "; ".join(f"{n}: {shown(n)}" for n in order[:6])
    facts = [f for n in order for f in sets[n].values()]
    vary = any(len(s) > 1 for s in sets.values())
    if vary and not worst(win) > best(second):
        return {"missing": f"The documents give different values ({listing}), so the result is not certain."}
    if best(win) == best(second):
        tie = [n for n in order if best(n) == best(win)]
        return {"answer": f"{' and '.join(tie)} are equal ({shown(win)})" if len(tie) == len(order) else f"{' and '.join(tie)} ({shown(win)})", "facts": facts, "prop": prop}
    x, y = (next(iter(sets[n].values())) for n in (win, second))
    gap = difference(x, y)
    if u["word"] == "difference" and not vary:
        return {"answer": f"{gap} ({listing})", "facts": facts, "prop": prop}
    if vary:
        return {"answer": f"{win} ({listing}, depending on the source)", "facts": facts, "prop": prop}
    return {"answer": f"{win}, by {gap} ({listing})", "facts": facts, "prop": prop}


def difference(x, y):
    d = abs(x["base"] - y["base"])
    if x["kind"] == "date":
        return f"{d:.0f} year{'' if d == 1 else 's'}"
    small = x if UNITS[x["kind"]][x["unit"]] <= UNITS[y["kind"]][y["unit"]] else y
    v = d / UNITS[small["kind"]][small["unit"]] if x["unit"] != y["unit"] else abs(x["value"] - y["value"])
    num = f"{round(v, 4):,.4f}".rstrip("0").rstrip(".")
    if small["shown"][0] in "€$£₹":
        return small["shown"][0] + num
    return f"{num} {re.sub(rf'^{NUM}[ -]*', '', small['shown'], flags=re.I)}"


def bare(name):
    """'The Model K7' is written 'K7' elsewhere."""
    return re.sub(r"^(?:(?:The|A|An|Our|Each|Both|Model|Type|Series|Version|Item|Product) )+(?=\S)", "", name)


def members(u, passages, names):
    """All things of the kind asked about: 'Which lantern ...' -> every named lantern in the passages."""
    found, noun = {}, u.get("noun")
    if not noun and not names:
        return []
    for h in passages:
        for m in re.finditer(r"(?<![\w-])((?:[A-Z][\w&-]*|[A-Z]*\d[\w-]*)(?: (?:[A-Z][\w&-]*|\d[\w-]*))*) ([a-z][\w-]+)", f"{h['text']}"):
            name = bare(m[1])
            if root(m[2]) == noun and re.search(r"\d", name):
                found.setdefault(name.lower(), name)
    if not found and u.get("nounword") and u["prop"] and ASK[u["prop"]].search(u["nounword"]):  # 'Which warranty is shorter': whatever has one
        for h in passages:
            if stated(h, u["prop"]):
                for m in re.finditer(r"(?<![\w-])(?:[A-Z][\w&-]*(?: [A-Z][\w&-]*)* \d[\w-]*|[A-Z]+-?\d[\w-]*)(?![\w-])", h["text"]):
                    name = bare(m.group())
                    found.setdefault(name.lower(), name)
    seeds = list(found.values()) + names
    for h in passages:  # the noun is usually written only once per thing
        for _, _, n in mentions(f"{h['heading']}\n{h['text']}", list(dict.fromkeys(map(sibling_pattern, seeds)))):
            found.setdefault(n.lower(), n)
    return sorted(found.values())
