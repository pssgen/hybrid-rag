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


_N = r"(?:\d[\d.,]*|an?|half an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|ninety|hundred)[\s-]*"
MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# What an answer of each kind has to look like
LOOKS = {
    "money": r"[$€£¥₹]|\b(?:eur|usd|gbp|inr|chf|euros?|dollars?|pounds?|cents?|rupees?|free of charge|free|no (?:charge|cost))\b",
    "time": _N + r"(?:milli|micro|nano)?(?:s|ms|secs?|seconds?|mins?|minutes?|h|hrs?|hours?|days?|weeks?|months?|years?|nights?|shifts?|decades?)\b|\b(?:overnight|daily|weekly|monthly|yearly|annually|hourly|immediately)\b",
    "weight": _N + r"(?:mg|g|kg|kgs|t|lbs?|oz|grams?|kilograms?|kilos?|tons?|tonnes?|pounds?|ounces?)\b",
    "length": _N + r"(?:nm|mm|cm|m|km|ft|in|mi|inch(?:es)?|feet|foot|yards?|miles?|(?:milli|centi|kilo)?met(?:er|re)s?)\b",
    "speed": r"\b(?:km/h|kmh|kph|mph|m/s|knots?|rpm)\b|\bper (?:second|minute|hour)\b|" + _N + r"(?:milli)?seconds?\b|" + _N + r"(?:minutes?|hours?)\b",
    "temperature": r"°|\bdegrees?\b|\bcelsius\b|\bfahrenheit\b|\d\s*[CFK]\b",
    "percent": r"%|\bper ?cent\b|\bpercentage\b",
    "date": r"\b(?:1[5-9]|20)\d\d\b|\b" + MONTH + r"\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{1,2}:\d{2}\b|\b(?:today|tomorrow|yesterday|spring|summer|autumn|winter|morning|noon|midnight|evening|night)\b|\bafter\b|\bbefore\b|\bonce\b|\bwhen\b",
    "person": r"(?!^(?:the )?[\d€$£])[A-Z][\w'-]+|\b(?:staff|engineers?|employees?|operators?|managers?|officers?|everyone|anyone|nobody|customers?|drivers?|parents?|team|contractor|technicians?)\b",
    "count": r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|hundred|thousand|none|no|once|twice|half|dozen|single)\b",
    "colour": r"\b(?:red|blue|green|yellow|black|white|gr[ae]y|orange|purple|pink|brown|silver|gold|beige|turquoise)\b",
    "country": r"\b(?:argentina|australia|austria|bangladesh|belgium|brazil|bulgaria|canada|chile|china|colombia|croatia|czech(?:ia| republic)|denmark|egypt|england|estonia|finland|france|germany|greece|hungary|iceland|india|indonesia|iran|iraq|ireland|israel|italy|japan|kenya|korea|latvia|lithuania|luxembourg|malaysia|mexico|morocco|nepal|netherlands|new zealand|nigeria|norway|pakistan|peru|philippines|poland|portugal|qatar|romania|russia|saudi arabia|scotland|serbia|singapore|slovakia|slovenia|south africa|spain|sri lanka|sweden|switzerland|taiwan|thailand|tunisia|turkey|türkiye|ukraine|emirates|uae|uk|united kingdom|usa?|united states|vietnam|wales)\b",
    "contact": r"@|\d{3,}|\bextension\b|https?:|www\.",
}
# First match wins. Several kinds mean any of them will do.
ASKED = [(r"^(?:who|whom|whose)\b|\bwhich (?:person|employee|engineer)\b|\bwhat (?:is|was) the name of the (?:person|ceo|cto|founder|manager|head)", ["person"]),
         (r"\b(?:phone|telephone|fax|mobile) ?(?:number)?\b|\be-?mail(?: address)?\b|\bwebsite\b|\bextension\b", ["contact"]),
         (r"\b(?:percentage|percent|per cent|margin|turnover rate|pass rate|uptime|interest rate|discount)\b", ["percent"]),
         (r"\b(?:retail |sale |selling |purchase |share |unit |list )?(?:price|prices|cost|costs|fee|fees|salary|wage|wages|rent|deposit|dividend|revenue|budget|profit|fine)\b|\bhow much (?:money|does .{1,60} (?:cost|earn|charge)|do .{1,60} (?:cost|pay|earn)|is .{1,40} (?:paid|sold for)|was (?:spent|paid|raised|invested))|\bhow (?:expensive|cheap)\b", ["money"]),
         (r"\b(?:what|which) countr(?:y|ies)\b", ["country"]), (r"\b(?:what|which) colou?r\b|\bcolou?r of\b", ["colour"]), (r"\b(?:temperature|how (?:hot|cold|warm))\b", ["temperature"]),
         (r"^when\b|\b(?:what|which|on what|in which|in what) (?:date|year|day|month)\b|\b(?:date|birthday|deadline) of\b|\brelease date\b", ["date"]),
         (r"\bhow (?:heavy)\b|\b(?:weight|payload|mass|load capacity)\b|\bhow much .{0,40}\b(?:weigh|carry|lift)\b", ["weight"]),
         (r"\b(?:top |maximum |max |average )?speed\b|\bhow fast\b", ["speed"]), (r"\bhow (?:far|tall|wide|deep|high|big|large|thick)\b|\b(?:height|width|length|depth|diameter|distance|range|dimensions?)\b", ["length", "count"]),
         (r"\bhow (?:long|soon|quickly|old)\b|\b(?:duration|lifetime|lifespan|battery life|warranty period|notice period|heartbeat interval|interval|delay|age)\b", ["time", "date", "length"]),
         (r"^how (?:many|much|often)\b|\bnumber of\b", ["count", "time"])]
# An interval or limit in code and data files often carries no unit, so a bare number is accepted for these words
BARE = re.compile(r"\b(?:interval|delay|revenue|budget|cost|uptime|margin|rate|range|length|width|height|depth|size)\b", re.I)


OPEN = re.compile(r"^(?:how (?!many|much|long|fast|far|old|heavy|often|big|large|high|quickly|soon|tall|wide|deep)|why\b|explain\b|describe\b|tell\b|summari[sz]e\b|what caused\b|what happen)", re.I)


def is_open(q):
    """Questions that need a statement, not a short span."""
    return bool(OPEN.match(q))


def asked_kinds(q):
    """What kind of thing the question wants, or [] if its words do not say."""
    return next((t for p, t in ASKED if re.search(p, q, re.I)), [])


# Two properties with the same unit: what a thing weighs is not what it carries. The sentence has to name the right one.
CUES = [(r"\b(?:payload|load capacity|carry|carries|lift)\b", r"carr(?:y|ies|ied)|lift|payload|load|capacity|haul|hold"), (r"\b(?:weigh|weighs|weight|heavy|heavier|mass)\b", r"weigh|weight|mass|heavy|light")]


def fits(q, answer, context=""):
    """Does the answer have the kind of value asked for? 'What is the price' is not answered by '2.4 kg'.
    The unit may stand right next to the answer in the sentence, or in a table header."""
    kinds = asked_kinds(q)
    if not kinds or not answer:
        return bool(answer)
    # only the part of the sentence that holds the value counts: 'does not lift anything and weighs 38 kg' gives no payload
    clause = next((c for c in re.split(r"[,;]\s|\s(?:and|but|while)\s", context) if answer in c), context)
    for ask, say in CUES:
        if context and "|" not in context and re.search(ask, q, re.I) and not re.search(say, clause, re.I):
            return False
    near = answer
    if (i := context.find(answer)) >= 0:
        near = context[max(i - 12, 0):i] + answer + re.split(r"[,;.](?:\s|$)", context[i + len(answer):])[0][:22]
    if any(re.search(LOOKS[k], answer if k in ("person", "colour", "date") else near, 0 if k == "person" else re.I) for k in kinds):
        return True
    # a plain number without any unit, where data files leave the unit out; a number with another unit is a different quantity
    return bool(BARE.search(q) and re.fullmatch(r"[\w_]*[:=]?\s*-?[\d.,]+", answer.strip()) and not re.match(r"\s*[A-Za-z%°]{1,12}\b", context[i + len(answer):] if i >= 0 else ""))


def topic_names(q):
    return [w for n in _names(q) for w in re.findall(r"[\w-]{3,}", n)] + sorted(codes(q))


def on_topic(q, passage):
    """A question that names something needs a source that mentions at least one of the names."""
    names = topic_names(q)
    low = passage.lower()
    return not names or any(n.lower() in low for n in names)


ATTR = [re.compile(r"^(?:what|which)(?: is| was| are| were|'s) (?:the |a |an )?(.+?) (?:of|for|on) (.+?)\??$", re.I), re.compile(r"^(?:what|which)(?: is| was| are| were|'s) (.+?)(?:'s|’s) (.+?)\??$", re.I)]


def attribute(q):
    """('serial number', 'the K7 lantern') from 'What is the serial number of the K7 lantern?'"""
    if m := ATTR[0].match(q):
        return m[1], m[2]
    if m := ATTR[1].match(q):
        return m[2], m[1]
    return None
