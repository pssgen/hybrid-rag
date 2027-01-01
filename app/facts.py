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
    ("length", "length", r"\blengths?\b", r"\blong\b|\blength\b"),
    ("diameter", "length", r"\bdiameter\b", r"\bdiameter\b"), ("range", "length", r"\bhow far\b|\brange\b|\bdistance\b|\bfurther\b|\bfarther\b|\bfarthest\b|\bfurthest\b", r"\brange\b|\bdistance\b|\bup to .* away\b|\breach\w*|\bflies\b|\btravels\b"),
    ("speed", "speed", r"\bspeeds?\b|\bfast(?:er|est)?\b|\bslow(?:er|est)?\b|\bquick(?:er|est)\b", r"\bspeed\b|\btravels?\b|\bfast\b|\breach\w*|\bmoves?\b|\bdrives?\b|\bflies\b|\bcruis\w+|\bsails?\b|\bruns? at\b|\bgoes\b|\bdoes\b|\bmanages\b|\bmakes\b|\bsteams?\b"),
    ("temperature", "temperature", r"\btemperatures?\b|\bhot(?:ter|test)?\b|\bcold(?:er|est)?\b|\bhow warm\b|\bheat\b", r"\btemperature\b|\bwithstands?\b|\bhot\b|\bcold\b|\bheat\w*"),
    ("voltage", "voltage", r"\bvoltage\b|\bvolts?\b", r"voltage|volt|\bruns on\b|\bneeds\b"), ("power", "power", r"\bpower\b|\bwatts?\b|\bwattage\b|\bkilowatts?\b|\bconsum\w+", r"\bpower\b|\bdraws?\b|\bconsum\w+|\bwattage\b|\buses?\b|\brated\b"),
    ("loudness", "sound", r"\bloud\w*|\bnois\w+|\bquiet\w*|\bdecibels?\b|\bsound level\b", r"\bnoise\b|\bloud\b|\bsound\b|\bdecibel|\bquiet"), ("brightness", "light", r"\bbright\w*|\blumens?\b|\bdim(?:mer|mest)?\b|\bluminous", r"\bbright\w*|\blumen|\bshines\b|\blight output\b|\bgives\b|\bemits\b"),
    ("capacity", "volume", r"\bcapacit(?:y|ies)\b|\bholds?\b|\bvolume\b|\blit(?:re|er)s?\b|\bcontains?\b|\broom(?:y|ier|iest)\b", r"\bcapacity\b|\bholds?\b|\bvolume\b|\bcontains?\b|\btakes\b"),
    ("colour", "colour", r"\bcolou?rs?\b", r"\bcolou?rs?\b|\bpainted\b|\bcomes? in\b|\bavailable in\b|\bis\b|\bfinish\w*"),
    ("year of sale", "date", r"\bon sale\b|\bcome out\b|\bcame out\b|\breleased?\b|\blaunch\w*|\bintroduc\w+|\bon the market\b|\bavailable since\b", r"\bsale\b|\bcame out\b|\breleased\b|\blaunch\w*|\bintroduc\w+|\bmarket\b|\bdebut\w*"),
    ("year built", "date", r"\b(?:built|manufactured|produced|made)\b(?=.*$)(?<!\bin which country)", r"\bbuilt\b|\bmanufactured\b|\bproduced\b|\bproduction\b|\bmade\b|\bdat(?:es|ing) (?:from|back)\b"),
    ("age", "date", r"\bhow old\b|\bold(?:er|est)\b|\bnew(?:er|est)\b|\byoung(?:er|est)\b|\bage\b", r"\bbuilt\b|\bsale\b|\breleased\b|\blaunch\w*|\bintroduc\w+|\bcame out\b|\bfounded\b|\bborn\b|\bproduced\b|\bdates from\b|\bproduction\b|\bsince\b|\bestablished\b"),
]
ASK = {n: re.compile(a, re.I) for n, _, a, _ in PROPS}
SAY = {n: re.compile(s, re.I) for n, _, _, s in PROPS}
KIND = {n: k for n, k, _, _ in PROPS}


def kind_of(prop):
    return "count" if prop and prop[0] == "#" else KIND.get(prop)


def label(prop):
    return f"number of {prop[1:]}" if prop[0] == "#" else prop


COUNTED = re.compile(r"\b(?:how many|number of|more|most|fewer|fewest|less|least|all(?: the)?|many)\s+((?:[a-z][a-z-]+ )??[a-z][a-z-]+?)(?=\s*(?:$|[?,.]|\b(?:does|do|did|has|have|had|can|could|will|is|are|was|were|in|on|at|fit|there|the|than|for|altogether|together|combined|or|and|all|of|a|an)\b))", re.I)
TOTAL = re.compile(r"\btotal\b|\baltogether\b|\bcombined\b|\btogether\b|\bin all\b|\bsum of\b", re.I)


def counted(low):
    """'#passengers' for a question about a number of something that is not a unit of measurement."""
    for m in COUNTED.finditer(low):
        noun = re.sub(r"^(?:total|different|available|more|of) ", "", m[1].lower())
        last = noun.split()[-1]
        if last.rstrip("s") in _ALL or last in _ALL or stem(last) in STOP or noun in ("expensive", "recent", "power", "weight", "time", "money", "often", "likely") or last.endswith(("er", "est")) and last not in ("passengers",) and not last.endswith("ers"):
            continue
        return "#" + noun
    return None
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
number numbers carry carries fit fits hold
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


def pairs(low):
    """[(2, 'adult tickets'), (1, 'child ticket')] from 'two adult tickets and one child ticket'"""
    out = []
    for m in re.finditer(rf"\b({NUM})\s+((?:[a-z][a-z-]+ ){{0,2}}?[a-z][a-z-]+?)(?=\s*(?:$|[?,.]|\b(?:and|cost|costs|for|in|together|altogether|plus|with)\b))", low, re.I):
        last = m[2].split()[-1].lower()
        if last.rstrip("s") in _ALL or last in _ALL:
            continue
        out.append((float(NUMERALS.get(m[1].lower()) or m[1].replace(",", "")), m[2].lower()))
    return out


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
    out = {"things": names, "unit": asked_unit(q), "gap": bool(GAP.search(q)), "sign": 0, "word": None, "noun": None, "part": set(), "form": None, "prop": counted(low) or prop_of(low), "total": bool(TOTAL.search(low)), "q": q}
    words = [m[1].lower() for m in COMPARATIVE.finditer(re.sub(r"\bat (?:most|least)\b|\bmost of\b|\b(?:higher|lower) education\b", " ", low))]
    picked = re.match(r"^(?:and |so )?(?:which|what)\b(?! (?:is|was|are|were) the (?!\w+(?:er|est)\b|most|least))", low, re.I) or re.search(r"\bof the (?:two|three|four|\d+)\b|\bwhich (?:one|of)\b", low, re.I)
    if words and (len(names) >= 2 or picked) or (DIFFER.search(low) and len(names) == 2):
        w = next((x for x in words if WORDS[x][1]), words[0] if words else "difference")
        sign, implied = WORDS.get(w, (1, None))
        prop = implied or out["prop"]
        if not implied and w in ("longer", "longest", "shorter", "shortest") and not prop:
            prop = "length"
        noun = re.search(r"\b(?:(?:which|what) of the(?: two| three| four| \d+)?|of the (?:two|three|four|\d+)|which|what)\s+(?!is\b|one\b|of\b|has\b|are\b|does\b|was\b|thing|two\b|three\b)([a-z][\w-]+)", low, re.I) or re.search(r"\b(?:\w+est|(?:most|least) \w+)\s+([a-z][\w-]+)\s*\??$", low, re.I)
        age = prop in ("age", "year of sale", "year built") and w in ("more", "most", "longer", "longest")
        return {**out, "form": "compare", "prop": prop, "kind": kind_of(prop), "sign": -sign if age else sign, "word": w, "noun": root(noun[1]) if noun else None, "nounword": noun[1] if noun else None}
    if not FORM.match(q.strip()):
        return out
    basket = pairs(low)
    if basket and (out["prop"] == "price" or re.search(r"\bpay\b|\bcosts?\b|\bprices?\b", low, re.I)):
        return {**out, "form": "basket", "prop": "price", "kind": "money", "pairs": basket}
    if out["total"] and out["prop"] and len(names) != 1:
        return {**out, "form": "total", "kind": kind_of(out["prop"])}
    out["kind"] = kind_of(out["prop"])
    if names and not out["prop"] and re.match(r"^how long (?:is|are|was|were) (?:the )?\s*\??$", low, re.I):
        out["prop"], out["kind"] = "length", "length"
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
    if out["kind"] == "count" and not names:
        return out  # 'How many people work in Lisbon' is for the reader, which has its own checks
    used = {root(w) for m in (re.finditer(re.escape(out["prop"][1:]), low, re.I) if out["kind"] == "count" else ASK[out["prop"]].finditer(low) if out["prop"] else ()) for w in re.findall(r"\w+", m.group())}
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
NAME = r"(?:[A-Z][\w&'-]*|[A-Z]*\d[\w-]*)(?: (?:[A-Z][\w&'-]*|\d[\w-]*))*"
VERB = r"(?:is|are|was|were|has|have|had|can|comes?|costs?|sells?|weighs?|runs?|holds?|carr(?:y|ies)|offers?|reach(?:es)?|travels?|cruises?|draws?|uses?|withstands?|stands?|measures?|lasts?|dates?|opened|opens|went|goes|seats?|houses?|contains?|provides?|includes?|takes?|needs?|gives?|produces?|employs?|moves?|sleeps?|serves?|features?|makes?|does|began|started|belongs?|will|may|must|should|tips?|lies|sits|covers?|spans?)"
LEADIN = re.compile(r"^(?:(?:however|also|in addition|meanwhile|by contrast|today|then|finally|moreover|besides|still|overall|in total)[, ]+)", re.I)
NOT_SUBJECT = re.compile(r"\b(?:by|of|from|to|for|with|at|in|on|than|near|like|behind|beside|and its|called|named)\s+(?:the |a |an |our )?$", re.I)


def bare(name):
    """'The Model K7' is written 'K7' elsewhere."""
    return re.sub(r"^(?:(?:The|A|An|Our|Each|Both|Model|Type|Series|Version|Item|Product) )+(?=\S)", "", name)


def same(a, b):
    a, b = bare(a).lower(), bare(b).lower()
    if a == b:
        return True
    x, y = codes(a), codes(b)
    return bool(x & y)


def sibling_pattern(name):
    """Other things named the same way: 'Ember 400' -> 'Ember 150', 'HP-340' -> 'HP-120'."""
    if m := re.fullmatch(r"(.*?[A-Za-z&]) ?(\d[\w-]*)", name):
        sep = " " if " " + m[2] in name else ""
        return re.escape(m[1]) + re.escape(sep) + r"\d[\w-]*"
    if m := re.fullmatch(r"([A-Za-z]+)(-?)(\d+)([A-Za-z]*)", name):
        return m[1] + m[2] + r"\d+[A-Za-z]*"
    return re.escape(name)


def names_in(passages, known_=()):
    """Everything these passages introduce by name: 'The Osprey carries', 'Model K7', 'HX-200'."""
    found = {bare(n).lower(): bare(n) for n in known_}
    lower = {w for h in passages for w in re.findall(r"\b[a-z]{3,}\b", h["text"])}
    for h in passages:
        for m in re.finditer(rf"\b(?:The|Our|the|our) ({NAME})(?= [a-z])|(?:^|(?<=[.!?\n] ))({NAME})(?= (?:[a-z]+ )?{VERB}\b)", h["text"], re.M):
            n = bare(m[1] or m[2])
            first = n.split()[0].lower()
            if first in STOP or len(n) < 2 or n.isdigit() or (not m[1] and " " not in n and not re.search(r"\d", n) and (first in lower or first.rstrip("s") in lower)) or prop_of(n):
                continue
            found.setdefault(n.lower(), n)
    for n in list(found.values()):  # numbered things are recognised by their pattern, wherever they stand
        if re.search(r"\d", n):
            for h in passages:
                for m in re.finditer(rf"(?<![\w-])(?:{sibling_pattern(n)})(?![\w-])", f"{h['heading']}\n{h['text']}"):
                    found.setdefault(m.group().lower(), m.group())
    return list(found.values())


class Reading:
    """Who or what each part of a passage is about. 'It' continues with the last subject; a sentence about the platform does not."""

    def __init__(self, h, names):
        self.parts, text = [], h["text"]   # (start, subject, is_name)
        self.names = sorted(names, key=len, reverse=True)
        self.pat = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, self.names)) + r")(?![\w-])") if names else None
        cur = self._heading(h)
        home = cur
        for a, b in sentence_spans(text):
            sent = text[a:b]
            if not re.search(r"[.!?:;]$", sent) and len(sent.split()) <= 9 and "|" not in sent and not re.search(rf"\b{VERB}\b", sent):  # a heading line
                found = self._find(sent)
                cur = home = (found[0][1], True) if found else home
                continue
            lead = LEADIN.match(sent)
            off = lead.end() if lead else 0
            subj = self._subject(sent[off:], cur, home)
            inner = self._find(sent)
            if subj is None:  # 'In 2008 the Osprey was built'
                free = [x for x in inner if not NOT_SUBJECT.search(sent[:x[0]])]
                subj = (free[0][1], True) if free else (None, False)
            self.parts.append((a, *subj))
            last = subj
            for at, n in inner:  # 'The A weighs 5 kg and the B weighs 6 kg'
                before = sent[:at]
                if at > off and re.search(r"(?:\b(?:and|but|while|whereas|then)|[,;:])\s+(?:the |our )?$", before, re.I) and re.match(rf"(?: [a-z][\w-]+)? {VERB}\b", sent[at + len(n):]) and not (last[1] and same(n, last[0])):
                    last = (bare(n), True)
                    self.parts.append((a + at, *last))
            if last[0]:
                cur = last

    def _find(self, t):
        return [(m.start(), m.group()) for m in self.pat.finditer(t)] if self.pat else []

    def _heading(self, h):
        for w in (h["heading"].split(" > ")[-1], h["title"]):
            found = {bare(n).lower(): bare(n) for _, n in self._find(w)}
            if len(found) == 1:
                return next(iter(found.values())), True
        return None, False

    def _subject(self, t, cur, home):
        if re.match(r"(?:It|They|He|She|Its|Their|His|Her|This|These)\b(?! (?!" + VERB + r"\b)[a-z]+ (?:of|from)\b)", t):
            return cur if cur[0] else home
        if m := (self.pat and re.match(rf"(?:(?:The|Our|A|An|Both|Each) )?(?:Model |Type )?({self.pat.pattern})", t)):
            return bare(m[1]), True
        if m := re.match(rf"(?:(The|Our|A|An|One|Each|Every|Any) )?((?:[A-Za-z][a-z-]+ ){{0,3}}?[A-Za-z]?[a-z-]+) (?={VERB}\b)", t):
            np = m[2].lower()
            if (m[1] or "").lower() in ("the", "") and (prop_of(np) or re.fullmatch(r"(?:unit|device|machine|model|product|vehicle|battery|body|frame|whole thing)", np)) and not re.search(r" (?:of|for) ", np):
                return cur if cur[0] else home  # 'The warranty period is 36 months'
            if (m[1] or "").lower() == "the" and cur[1] and self._class(np, cur[0]):
                return cur
            return np, False
        return None

    def _class(self, np, name):
        return bool(self.classes.get(name.lower()) == root(np.split()[-1])) if hasattr(self, "classes") else False

    def at(self, pos):
        best = (None, False)
        for start, subj, is_name in self.parts:
            if start > pos:
                break
            best = (subj, is_name)
        return best


def read(passages, known_=()):
    """[(passage, Reading)] with one shared list of names."""
    names = names_in(passages, known_)
    classes = {}
    for n in names:  # 'The Ember 400 lantern' makes 'The lantern' a way to refer to it
        for h in passages:
            if m := re.search(rf"(?<![\w-]){re.escape(n)} ([a-z][\w-]+)", h["text"]):
                if not re.match(rf"{VERB}$|(?:and|or|but|by|in|on|at|for|with)$", m[1]):
                    classes.setdefault(n.lower(), root(m[1]))
    Reading.classes = classes
    return [(h, Reading(h, names)) for h in passages], names, classes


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


def stated(h, prop, reading, name=None):
    """Facts for one property in a passage: value, sentence, and what it is about."""
    out, kind, text = [], kind_of(prop), h["text"]
    if h["kind"].startswith("table") or h["kind"] == "code":
        return out
    plain = lambda m, v: {"kind": kind, "value": v, "unit": "", "base": v, "shown": re.sub(r"\s+", " ", m.group()), "start": m.start(), "end": m.end()}
    if kind == "count":
        words = prop[1:].split()
        noun = r"[\s-]+".join([re.escape(w) for w in words[:-1]] + [re.escape(words[-1].rstrip("s")) + r"(?:e?s)?"])
        found = [plain(m, 0.0 if m[1].lower() in ("no", "zero") else float(NUMERALS.get(m[1].lower()) or m[1].replace(",", ""))) for m in re.finditer(rf"(?<![\w.,-])({NUM}|no|zero)\s+(?:[a-z-]+\s+)?{noun}(?![\w-])", text, re.I)]
    elif kind in ("date", "colour"):
        found = [plain(m, float(m.group()) if kind == "date" else 0.0) for m in re.finditer(r"\b(?:1[5-9]|20)\d\d\b" if kind == "date" else LOOKS["colour"], text, re.I)]
    else:
        found = list(quantities(text, kind))
    for f in found:
        a, b, (sa, sb) = clause_at(text, f["start"])
        part = text[a:b]
        if kind != "count":
            if not SAY[prop].search(part) or (prop == "speed" and re.search(r"\bwinds?\b|\bgusts?\b", part, re.I)):
                continue
            # a clause that states a narrower property of the same kind does not state this one
            rival = next((n for n, k, *_ in PROPS if k == kind and n != prop and SAY[n].search(part) and kind in ("weight", "length", "time")), None)
            if rival:
                near = lambda n: min(abs(m.start() + a - f["start"]) for m in SAY[n].finditer(part))
                if near(rival) < near(prop):
                    continue
        subject, is_name = reading.at(f["start"])
        if name and not (subject and same(name, subject)):
            # 'Released on 4 March' has no subject of its own: it belongs to its section or document
            if subject or not re.search(rf"(?<![\w-]){re.escape(bare(name))}(?![\w-])", f"{h['heading']} {h['title']}", re.I):
                continue
        out.append({**f, "sentence": text[sa:sb], "clause": part, "h": h, "subject": subject, "named": is_name})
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
    out = []
    for h, reading in read(passages, u["things"])[0]:
        whole = roots(f"{h['title']} {h['heading']} {h['text']}")
        if all(known(r, whole) for r in u["left"]):
            out += stated(h, u["prop"], reading, name)
    return out


def q_without(u):
    rest = u["q"]
    for n in u["things"]:
        rest = rest.replace(n, " ")
    return rest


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
    # numbers in the question, such as a version, have to appear as well
    rest = q_without(u)
    if any(n.strip(".,") not in f"{h['title']} {h['heading']} {text}" for n in re.findall(r"(?<![\w-])\d[\d.,]*", rest)):
        return False
    if u["prop"] and not table:
        facts = [f for f in lookup({**u, "left": set() if not name else u["left"]}, [h]) if f["start"] < start + len(answer) and f["end"] > start]
        if name:
            return bool(facts)
        return bool(facts) or bool(SAY[u["prop"]].search(sentence) and not any(True for _ in quantities(answer)) and u["kind"] is None)
    if u["kind"] in LOOKS and not re.search(LOOKS[u["kind"]], answer, 0 if u["kind"] == "person" else re.I):
        return False
    if name and not table:
        subject, is_name = read([h], u["things"])[0][0][1].at(start)
        if is_name and not same(name, subject) or (re.search(r"\d", name) and not (subject and same(name, subject))):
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
    if not prop or not kind_of(prop):
        return {"missing": "I cannot tell which property to compare."}
    if kind_of(prop) == "colour":
        return {"missing": "These values cannot be ranked."}
    got, gone = collect(u, passages)
    if len(got) + len(gone) < 2:
        return {"missing": f"The documents do not give a {label(prop)} for two things, so there is nothing to compare."}
    if gone:
        return {"missing": f"The documents give no {label(prop)} for {' or '.join(gone[:3])}, so I cannot compare."}
    names = list(got)
    sets = {n: {f["base"]: f for f in reversed(fs)} for n, fs in got.items()}
    if kind_of(prop) == "money" and len({CURRENCY[f["unit"]] for fs in got.values() for f in fs}) > 1:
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
    gap = difference(next(iter(sets[win].values())), next(iter(sets[second].values())))
    if u["word"] == "difference" and not vary:
        return {"answer": f"{gap} ({listing})", "facts": facts, "prop": prop}
    if vary:
        return {"answer": f"{win} ({listing}, depending on the source)", "facts": facts, "prop": prop}
    return {"answer": f"{win}, by {gap} ({listing})", "facts": facts, "prop": prop}


def total(u, passages):
    """A sum over every thing, or the reason why there is none."""
    got, gone = collect(u, passages)
    if gone:
        return {"missing": f"The documents give no {label(u['prop'])} for {' or '.join(gone[:3])}, so I cannot add them up."}
    if len(got) < 2:
        return {"missing": "I could not find several values to add up."}
    if any(len({f["base"] for f in fs}) > 1 for fs in got.values()):
        return {"missing": "The documents give different values for the same thing, so the total is not certain."}
    if u["kind"] in ("date", "colour", "temperature", "speed"):
        return {"missing": "These values cannot be added up."}
    one = [fs[0] for fs in got.values()]
    if len({f["unit"] for f in one}) > 1:
        return {"missing": "The values are in different units."}
    unit = re.sub(rf"^(?:{NUM}|no|zero)[\s-]*", "", next((f["shown"] for f in one if f["value"] != 0), ""), flags=re.I)
    money = one[0]["shown"][0] if one[0]["shown"][0] in "€$£₹" else ""
    return {"answer": f"{money}{number(sum(f['value'] for f in one))} {'' if money else unit}".strip() + f" ({'; '.join(f'{n}: {fs[0]['shown']}' for n, fs in got.items())})", "facts": one, "prop": u["prop"]}


def basket(u, passages):
    """'Two adult tickets and one child ticket': each price once, multiplied and added."""
    prices = {}
    for h, reading in read(passages)[0]:
        for f in stated(h, "price", reading):
            if f["subject"]:
                prices.setdefault(f["subject"].lower(), []).append(f)
    used, lines, sum_ = [], [], 0.0
    for n, item in u["pairs"]:
        want = [stem(w) for w in item.split()]
        hit = [k for k in prices if [stem(w) for w in k.split()] == want]
        if len(hit) != 1:
            return {"missing": f"The documents give no price for {item}, so I cannot work out the cost."}
        fs = prices[hit[0]]
        if len({(f["base"], CURRENCY[f["unit"]]) for f in fs}) > 1:
            return {"missing": f"The documents give different prices for {item}."}
        used.append(fs[0])
        sum_ += n * fs[0]["value"]
        lines.append(f"{number(n)} x {fs[0]['shown']}")
    if len({CURRENCY[f["unit"]] for f in used}) > 1:
        return {"missing": "The prices are in different currencies."}
    first = used[0]["shown"]
    out = first[0] + number(sum_) if first[0] in "€$£₹" else f"{number(sum_)} {re.sub(rf'^{NUM}[ -]*', '', first, flags=re.I)}"
    return {"answer": f"{out} ({' + '.join(lines)})", "facts": used, "prop": "price"}


def number(v):
    return f"{round(v, 4):,.4f}".rstrip("0").rstrip(".")


def difference(x, y):
    d = abs(x["base"] - y["base"])
    if x["kind"] == "date":
        return f"{d:.0f} year{'' if d == 1 else 's'}"
    if x["kind"] == "count":
        return number(d)
    small = x if UNITS[x["kind"]][x["unit"]] <= UNITS[y["kind"]][y["unit"]] else y
    v = d / UNITS[small["kind"]][small["unit"]] if x["unit"] != y["unit"] else abs(x["value"] - y["value"])
    if small["shown"][0] in "€$£₹":
        return small["shown"][0] + number(v)
    return f"{number(v)} {re.sub(rf'^{NUM}[ -]*', '', small['shown'], flags=re.I)}"


def collect(u, passages):
    """({thing: facts}, [things without a value]). Which things belong in the comparison is decided before looking at who has a value."""
    readings, names, classes = read(passages, u["things"])
    prop, noun = u["prop"], u.get("noun")
    facts = [f for h, r in readings for f in stated(h, prop, r)]
    if len(u["things"]) >= 2:
        items = [bare(t) for t in u["things"]]
    else:
        common = {f["subject"] for f in facts if f["subject"] and not f["named"] and noun and root(f["subject"].split()[-1]) == noun}
        if len(common) >= 2:
            items = sorted(common)
        else:
            have = {bare(f["subject"]).lower() for f in facts if f["named"]}
            docs = {f["h"]["doc"] if "doc" in f["h"] else None for f in facts if f["named"]}
            # everything described the same way takes part, whether or not it has this value: 'the shortest' needs all lengths
            described = {}
            for h, r in readings:
                if h.get("doc") not in docs:
                    continue
                for p in [n for n, k, *_ in PROPS if k not in ("colour",)]:
                    for f in stated(h, p, r):
                        if f["named"]:
                            described.setdefault(bare(f["subject"]), set()).add(p)
                for m in re.finditer(rf"(?<![\w.,-])(?:{NUM}|no)\s+([a-z][a-z-]+s)\b", h["text"]):
                    who, is_name = r.at(m.start())
                    if is_name and m[1].rstrip("s") not in _ALL and m[1] not in _ALL:
                        described.setdefault(bare(who), set()).add("#" + m[1])
            shared = set().union(*(v for k, v in described.items() if k.lower() in have)) if have else set()
            items = [k for k, v in described.items() if k.lower() in have or v & shared]
            if noun and any(classes.get(k.lower()) == noun for k in items):  # 'Which lantern' leaves out the drills
                items = [k for k in items if classes.get(k.lower(), noun) == noun]
    got = {i: [f for f in facts if f["subject"] and same(i, f["subject"])] for i in items}
    return {i: fs for i, fs in got.items() if fs}, [i for i, fs in got.items() if not fs]


def solve(u, passages):
    """Comparison, total or basket; None for other questions."""
    return {"compare": compare, "total": total, "basket": basket}.get(u["form"], lambda *_: None)(u, passages)
