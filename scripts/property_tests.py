"""Generated questions about properties of made-up things: present, missing, converted, compared.

Two parts share no domain, no subject and no question wording. 'dev' may be inspected while fixing. 'held' prints totals only,
so that it stays a fair measure. Every document is invented; the seed makes runs repeatable.

python scripts/property_tests.py dev|held [--show] [--model] [--limit N]"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# property -> unit in the documents, value range, decimals, statements, questions (dev | held), comparisons: (more, less) wordings (dev | held), other unit to ask for
P = {
 "weight": dict(u="kg", r=(2, 90), s=["weighs {v}", "has a weight of {v}", "tips the scales at {v}"], dev=["How much does the {x} weigh?", "What is the weight of the {x}?"], held=["How heavy is the {x}?", "What does the {x} weigh?", "Tell me the {x}'s weight."],
   cmp=(("heavier", "lighter"), ("the heaviest", "the lightest")), alt=("grams", 1000)),
 "height": dict(u="cm", r=(20, 300), s=["is {v} tall", "stands {v} high", "has a height of {v}"], dev=["How tall is the {x}?", "What is the height of the {x}?"], held=["How high is the {x}?", "What height does the {x} have?"], cmp=(("taller", None), ("the tallest", None)), alt=("metres", .01)),
 "width": dict(u="cm", r=(20, 200), s=["is {v} wide", "has a width of {v}"], dev=["How wide is the {x}?"], held=["What is the width of the {x}?", "What width does the {x} have?"], cmp=(("wider", "narrower"), ("the widest", "the narrowest")), alt=("millimetres", 10)),
 "runtime": dict(u="hours", r=(3, 80), s=["runs for {v}", "runs for {v} on one charge", "has a battery life of {v}"], dev=["How long does the {x} run?", "What is the battery life of the {x}?"], held=["For how many hours does the {x} run?", "How long will the {x} run on one charge?"], cmp=(("runs longer", None), ("runs the longest", None)), alt=("minutes", 60)),
 "warranty": dict(u="months", r=(6, 72, 6), s=["comes with a warranty of {v}", "has a {v} warranty", "is covered by warranty for {v}"], dev=["How long is the warranty of the {x}?", "What is the warranty period of the {x}?"], held=["How long is the {x} under warranty?", "How many months of warranty does the {x} have?"], cmp=(("has the longer warranty", "has the shorter warranty"), ("has the longest warranty", "has the shortest warranty")), alt=("years", 1 / 12)),
 "price": dict(u="euros", r=(40, 4000), s=["costs {v}", "sells for {v}", "has a price of {v}"], dev=["What is the price of the {x}?", "How much does the {x} cost?"], held=["What does the {x} cost?", "How expensive is the {x}?", "How much is the {x}?"], cmp=(("more expensive", "cheaper"), ("the most expensive", "the cheapest")), alt=None),
 "speed": dict(u="km/h", r=(5, 200), s=["reaches a top speed of {v}", "travels at up to {v}"], dev=["What is the top speed of the {x}?", "How fast is the {x}?"], held=["What speed does the {x} reach?", "How fast can the {x} go?"], cmp=(("faster", "slower"), ("the fastest", "the slowest")), alt=None),
 "capacity": dict(u="litres", r=(2, 900), s=["holds {v}", "has a capacity of {v}"], dev=["How much does the {x} hold?", "What is the capacity of the {x}?"], held=["How many litres does the {x} hold?", "What capacity does the {x} have?"], cmp=(("holds more", "holds less"), ("holds the most", "holds the least")), alt=("millilitres", 1000)),
 "power": dict(u="watts", r=(20, 3000), s=["draws {v}", "has a power consumption of {v}"], dev=["What is the power consumption of the {x}?"], held=["How many watts does the {x} draw?", "How much power does the {x} use?"], cmp=(("uses more power", "uses less power"), ("uses the most power", "uses the least power")), alt=("kilowatts", .001)),
 "temperature": dict(u="degrees Celsius", r=(20, 400), s=["withstands up to {v}", "has a maximum operating temperature of {v}"], dev=["What is the maximum temperature of the {x}?"], held=["Up to what temperature can the {x} be used?", "How hot may the {x} get?"], cmp=((None, None), (None, None)), alt=None),
 "payload": dict(u="kg", r=(5, 2000), s=["carries up to {v}", "has a payload of {v}"], dev=["What is the payload of the {x}?", "How much can the {x} carry?"], held=["What load can the {x} carry?", "How many kilograms can the {x} carry?"], cmp=(("carries more", "carries less"), ("carries the most", "carries the least")), alt=None),
 "year": dict(u="", r=(1950, 2024), s=["was first built in {v}", "went on sale in {v}"], dev=["When was the {x} first built?", "In what year did the {x} go on sale?"], held=["Since when has the {x} been on sale?", "What year did the {x} come out?"], cmp=(("older", "newer"), ("the oldest", "the newest")), alt=None),
 "designer": dict(names=["Mirela Voss", "Tobin Achterberg", "Yusra Kandel", "Piet Lindqvist", "Oona Farrell", "Rasmus Teng"], s=["was designed by {v}"], dev=["Who designed the {x}?"], held=["Who is the designer of the {x}?", "Whose design is the {x}?"], cmp=((None, None), (None, None)), alt=None),
 "colour": dict(names=["dark green", "orange", "silver", "blue", "red", "yellow"], s=["comes in {v}", "is painted {v}"], dev=["What colour is the {x}?"], held=["Which colour does the {x} come in?"], cmp=((None, None), (None, None)), alt=None),
 "origin": dict(names=["Portugal", "Finland", "Japan", "Chile", "Poland", "Canada"], s=["is made in {v}"], dev=["In which country is the {x} made?"], held=["Where is the {x} made?", "Which country does the {x} come from?"], cmp=((None, None), (None, None)), alt=None)}
# never stated in any document, so always a refusal
NEVER = {"dev": ["What is the serial number of the {x}?", "How loud is the {x}?", "What is the brightness of the {x}?", "How many {n}s like the {x} were sold?", "Who repairs the {x}?", "How deep is the {x}?"],
         "held": ["What is the article number of the {x}?", "How noisy is the {x}?", "What voltage does the {x} need?", "How many screws does the {x} have?", "Who owns the {x}?", "How thick is the {x}?", "How long is the cable of the {x}?", "What is the resale value of the {x}?", "How old is the designer of the {x}?"]}
DOMAINS = {"dev": [("lantern", "Brightwell Outdoor", "Ember {}"), ("drill", "Hartmann Tools", "DR-{}"), ("tent", "Northpeak Camping", "Alta {}"), ("kettle", "Morrow Kitchen", "KT{}"), ("scooter", "Veloro Mobility", "Zip {}"), ("printer", "Inkstone Office", "P{}X")],
           "held": [("telescope", "Skylark Optics", "Vega {}"), ("pump", "Delphin Waterworks", "HP-{}"), ("wheelbarrow", "Gravel & Sons", "Mule {}"), ("oven", "Calder Bakery Supply", "BX{}"), ("drone", "Kestrel Aerial", "Swift {}"), ("canoe", "Loon Lake Boats", "Otter {}"), ("freezer", "Polarhaus", "F{}N")]}
COMPARE = {"dev": ["Which {n} is {c}, the {x} or the {y}?", "Which is {c}, the {x} or the {y}, and by how much?", "Which {n} is {c} and by how much?"],
           "held": ["Is the {x} or the {y} {c}?", "Between the {x} and the {y}, which one is {c}?", "Which {n} is {c}?", "Of the two {n}s, which is {c}, and what is the difference?"]}
COMPARE_V = {"dev": ["Which {n} {c}, the {x} or the {y}?", "Which {n} {c} and by how much?"], "held": ["Which one {c}, the {x} or the {y}?", "Which {n} {c}?", "Which of the {n}s {c}, and by how much?"]}


def value(rng, spec):
    if "names" in spec:
        return rng.choice(spec["names"])
    lo, hi, *step = spec["r"]
    return rng.randrange(lo, hi, step[0] if step else 1)


def build(part, seed=11, per_domain=2):
    rng = random.Random(f"{part}{seed}")
    docs, cases = [], []
    for noun, maker, name in DOMAINS[part]:
        nums = rng.sample(range(10, 99), 3 * per_domain)
        for d in range(per_domain):
            xs = [name.format(nums[d * 3 + i] * 10 if "{}X" not in name else nums[d * 3 + i]) for i in range(2)]
            props = rng.sample(sorted(P), 5)
            gap = rng.choice(props[2:])  # known for the first thing only
            facts = {x: {p: value(rng, P[p]) for p in props if not (p == gap and x == xs[1])} for x in xs}
            for p in props:
                while p != gap and facts[xs[0]][p] == facts[xs[1]][p]:
                    facts[xs[1]][p] = value(rng, P[p])
            show = lambda p, v: f"{v:,} {P[p]['u']}".strip() if isinstance(v, int) and p != "year" else str(v)
            paras = []
            for x in xs:
                st = [rng.choice(P[p]["s"]).format(v=show(p, v)) for p, v in facts[x].items()]
                rng.shuffle(st)
                text, i = [], 0
                while i < len(st):
                    k = min(rng.choice([1, 2, 2]), len(st) - i)
                    subj = f"The {x} {noun}" if i == 0 else rng.choice([f"The {x}", "It"])
                    text.append(f"{subj} {' and '.join(st[i:i + k])}.")
                    i += k
                paras.append(" ".join(text))
            body = "\n\n".join(paras) if rng.random() < .5 else " ".join(paras)
            heads = rng.random() < .4
            if heads:
                body = "\n\n".join(f"## {x}\n{t}" for x, t in zip(xs, paras))
            key = f"{part}{len(docs)}"
            docs.append((key, f"{maker} {noun}s {d + 1}", f"# {maker} {noun} catalogue\n\n{body}\n\nAll prices and orders are handled by the {maker} sales desk.\n"))
            add = lambda kind, q, want, **k: cases.append({"doc": key, "kind": kind, "q": q.replace("  ", " "), "want": want, **k})
            pick = lambda p: rng.choice(P[p][part])
            for x in xs:
                for p, v in rng.sample(sorted(facts[x].items()), 2):
                    add("present", pick(p).format(x=x), [str(v) if p in ("year",) or not isinstance(v, int) else f"{v:,}"])
                for p in rng.sample([p for p in sorted(P) if p not in props], 3):
                    add("missing", pick(p).format(x=x), None)
            add("missing", rng.choice(NEVER[part]).format(x=rng.choice(xs), n=noun), None)
            add("missing", rng.choice(NEVER[part]).format(x=rng.choice(xs), n=noun), None)
            add("missing", pick(gap).format(x=xs[1]), None)
            add("unknown thing", pick(rng.choice([p for p in props if p != gap])).format(x=name.format(rng.randrange(100, 999))), None)
            for p in [p for p in props if P[p]["alt"]][:1]:
                x = xs[0]
                unit, f = P[p]["alt"]
                conv = round(facts[x][p] * f, 4)
                add("converted", re.sub(r"\?$|\.$", f" in {unit}?", pick(p).format(x=x)) if not re.search(r"how many", pick(p), re.I) else f"What is the {p} of the {x} in {unit}?", [f"{conv:,.4f}".rstrip("0").rstrip(".")])
            for p in props:
                for side, c in enumerate(P[p]["cmp"][0 if part == "dev" else rng.choice([0, 1])]):
                    if not c or rng.random() < .35:
                        continue
                    verb = re.match(r"(?:runs|has|holds|uses|carries)\b", c)
                    q = rng.choice((COMPARE_V if verb else COMPARE)[part]).format(n=noun, x=xs[0], y=xs[1], c=c)
                    if p == gap:
                        add("comparison, value missing", q, None)
                        continue
                    a, b = facts[xs[0]][p], facts[xs[1]][p]
                    high = (a > b) == (side == 0)
                    if p == "year":
                        high = (a < b) == (side == 0)
                    win, lose = (xs[0], xs[1]) if high else (xs[1], xs[0])
                    diff = [f"{abs(a - b):,}"] if re.search(r"by how much|difference", q) else []
                    add("comparison", q, [win, *diff], lose=lose)
            absent = rng.choice([p for p in sorted(P) if p not in props and P[p]["cmp"][0][0]])
            add("comparison, value missing", rng.choice(COMPARE[part]).format(n=noun, x=xs[0], y=xs[1], c=P[absent]["cmp"][0][0]) if not re.match(r"runs|has|holds|uses|carries", P[absent]["cmp"][0][0]) else COMPARE_V[part][0].format(n=noun, x=xs[0], y=xs[1], c=P[absent]["cmp"][0][0]), None)
    return docs, cases


# --- running text: plain names, 'It' instead of the name, counts, totals, baskets, and sentences about something else ---
STORY = {"dev": [("train", "trains", ["Comet", "Meridian", "Larkspur", "Bluebell"], ("seats", "bicycles"), ("The platform is {d} metres long.", "length")), ("lighthouse", "lighthouses", ["Skerry", "Dunmore", "Pellow", "Ravenspoint"], ("steps", "lamps"), ("The harbour wall is {d} metres high.", "height")),
                 ("hotel", "hotels", ["Astoria", "Marigold", "Corniche", "Belmonte"], ("rooms", "parking spaces"), ("The nearest hill is {d} metres high.", "height"))],
         "held": [("barge", "barges", ["Wenda", "Halcyon", "Tamsin", "Orrin"], ("cabins", "crates"), ("The lock is {d} metres long.", "length")), ("theatre", "theatres", ["Palladio", "Grandmere", "Lyric", "Odeon"], ("seats", "boxes"), ("The square is {d} metres long.", "length")),
                  ("bridge", "bridges", ["Cardew", "Saltash", "Finnick", "Morwen"], ("lanes", "cables"), ("The river is {d} metres deep.", "depth")), ("school", "schools", ["Ashgrove", "Brindley", "Thornfield", "Kilbride"], ("pupils", "teachers"), ("The sports hall is {d} metres high.", "height"))]}
SP = {  # statement as the first sentence with the name and as a later one; questions dev | held
 "length": dict(r=(20, 190), s=["is {v} metres long", "has a length of {v} metres"], dev=["How long is the {x}?", "What is the length of the {x}?"], held=["What length does the {x} have?", "How many metres long is the {x}?"], sup=(("longest", "shortest"), ("longer", "shorter")), unit="metres"),
 "height": dict(r=(10, 90), s=["is {v} metres high", "stands {v} metres tall"], dev=["How tall is the {x}?"], held=["How high is the {x}?", "What is the height of the {x}?"], sup=(("tallest", None), ("taller", None)), unit="metres"),
 "year": dict(r=(1880, 2022), s=["was built in {v}", "dates from {v}"], dev=["When was the {x} built?"], held=["In which year was the {x} built?"], sup=(("oldest", "newest"), ("older", "newer")), unit="years"),
 "price": dict(r=(12, 400), s=["costs {v} euros to rent", "costs {v} euros a day"], dev=["How much does the {x} cost?"], held=["What is the price of the {x}?"], sup=(("most expensive", "cheapest"), ("more expensive", "cheaper")), unit="euros")}
TICKETS = {"dev": ["adult ticket", "child ticket", "group ticket"], "held": ["day pass", "season pass", "guided tour"]}


def story(part, seed=11, per_domain=3):
    rng = random.Random(f"story{part}{seed}")
    docs, cases = [], []
    words = {2: "two", 3: "three", 4: "four", 5: "five"}
    for noun, plural, names, counts, (other, other_prop) in STORY[part]:
        for d in range(per_domain):
            xs = rng.sample(names, 3)
            props = rng.sample(sorted(SP), 2)
            facts = {x: {p: rng.randrange(*SP[p]["r"]) for p in props} | {c: rng.randrange(5, 900) for c in counts} for x in xs}
            gap = rng.choice(props)  # not stated for the last thing
            if rng.random() < .6:
                del facts[xs[2]][gap]
            else:
                gap = None
            zero = rng.random() < .3
            if zero:
                facts[xs[2]][counts[1]] = 0
            has = {"train": "carries", "barge": "carries"}.get(noun, "has")
            paras = []
            for x in xs:
                f = facts[x]
                first = f"The {x} {has} {f[counts[0]]:,} {counts[0]} and {'no' if f[counts[1]] == 0 else f'{f[counts[1]]:,}'} {counts[1]}."
                rest = [rng.choice(SP[p]["s"]).format(v=f"{f[p]:,}" if p != "year" else f[p]) for p in props if p in f]
                rng.shuffle(rest)
                later = [f"It {' and '.join(rest)}."] if rng.random() < .5 else [f"It {t}." for t in rest]
                paras.append(" ".join([first, *(later if rest else [])]))
            dis = other.format(d=rng.randrange(3, 99))
            at = rng.randrange(0, 3)
            paras[at] += " " + dis
            price = {t: rng.randrange(5, 60) for t in TICKETS[part]}
            tick = " ".join(f"{'An' if t[0] in 'aeiou' else 'A'} {t} costs {v} euros." for t, v in price.items())
            key = f"s{part}{len(docs)}"
            docs.append((key, f"About our {plural} {key}", f"# Our {plural}\n\n" + ("\n\n" if rng.random() < .5 else " ").join(paras) + f"\n\n## Prices\n{tick}\n"))
            add = lambda kind, q, want, **k: cases.append({"doc": key, "kind": kind, "q": q, "want": want, **k})
            num = lambda v, p=None: str(v) if p == "year" else f"{v:,}"
            for x in xs:
                for p in props:
                    add("present" if p in facts[x] else "missing", rng.choice(SP[p][part]).format(x=x), [num(facts[x][p], p)] if p in facts[x] else None)
                c = rng.choice(counts)
                v = facts[x][c]
                if v:
                    add("present", (f"How many {c} does the {x} have?" if part == "dev" else f"What number of {c} does the {x} have?"), [num(v)])
                p = rng.choice([p for p in SP if p not in props])
                add("missing", rng.choice(SP[p][part]).format(x=x), None)
            # the distractor states this property for something else, standing right after one of the things
            if other_prop not in props:
                q = {"length": "How long is the {x}?", "height": "How high is the {x}?", "depth": "How deep is the {x}?"}[other_prop]
                add("missing, stated for something else", q.format(x=xs[at]), None)
            for p in props:
                (hi, lo), (chi, clo) = SP[p]["sup"]
                for sign, w in ((1, hi), (-1, lo)):
                    if not w:
                        continue
                    q = f"Which {noun} is the {w}?" if part == "dev" else rng.choice([f"What is the {w} {noun}?", f"Which of the {plural} is the {w}?"])
                    if p == gap:
                        add("superlative, value missing", q, None)
                        continue
                    v = {x: facts[x][p] * (-1 if p == "year" else 1) for x in xs}
                    top = sorted(xs, key=lambda x: -sign * v[x])
                    if v[top[0]] != v[top[1]]:
                        add("superlative", q, [top[0]], lose=top[1])
                a, b = xs[0], xs[1]
                w = rng.choice([x for x in ((1, chi), (-1, clo)) if x[1]])
                va, vb = facts[a][p], facts[b][p]
                if va != vb:
                    s_ = w[0] * (-1 if p == "year" else 1)
                    win, lose = (a, b) if s_ * va > s_ * vb else (b, a)
                    q = f"Which is {w[1]}, the {a} or the {b}, and by how {'many' if SP[p]['unit'] != 'euros' else 'much'}{' ' + SP[p]['unit'] if SP[p]['unit'] != 'euros' else ''}?" if part == "dev" else f"By how {'many ' + SP[p]['unit'] if SP[p]['unit'] != 'euros' else 'much'} is the {win} {w[1]} than the {lose}?"
                    add("comparison", q, [win, f"{abs(va - vb):,}"] if part == "dev" else [f"{abs(va - vb):,}"], **({"lose": lose} if part == "dev" else {}))
            c = rng.choice(counts)
            by = sorted(xs, key=lambda x: -facts[x][c])
            if facts[by[0]][c] != facts[by[1]][c]:
                add("superlative", f"Which {noun} has the most {c}?" if part == "dev" else f"Which {noun} has the largest number of {c}?", [by[0]], lose=by[1])
            a, b = xs[0], xs[1]
            if facts[a][c] != facts[b][c]:
                win, lose = (a, b) if facts[a][c] > facts[b][c] else (b, a)
                add("comparison", f"Which {noun} has more {c}, the {a} or the {b}?" if part == "dev" else f"Does the {a} or the {b} have more {c}?", [win], lose=lose)
            add("total", f"How many {c} do all {plural} have in total?" if part == "dev" else f"What is the total number of {c}?", [num(sum(facts[x][c] for x in xs))])
            t1, t2 = rng.sample(TICKETS[part], 2)
            n1, n2 = rng.randrange(2, 5), rng.randrange(1, 4)
            pl = lambda t, n: t if n == 1 else t + ("es" if t.endswith("s") else "s")
            say = lambda n: "one" if n == 1 else words.get(n, str(n))
            total = n1 * price[t1] + n2 * price[t2]
            add("basket", f"How much do {say(n1)} {pl(t1, n1)} and {say(n2)} {pl(t2, n2)} cost?" if part == "dev" else f"What would I pay for {say(n1)} {pl(t1, n1)} and {say(n2)} {pl(t2, n2)}?", [num(total)])
            add("basket", f"What do {say(n1)} {pl(t1, n1)} cost?" if part == "dev" else f"What is the price of {say(n1)} {pl(t1, n1)}?", [num(n1 * price[t1])])
            add("missing", f"How much do two {'family tickets' if part == 'dev' else 'night passes'} and one {t1} cost?", None)
            add("unknown thing", f"How many {counts[0]} does the {'Zephyr' if part == 'dev' else 'Quillan'} have?", None)
    return docs, cases


def judge(case, a):
    """right | wrong | refused"""
    if not a["answerable"]:
        return "right" if case["want"] is None else "refused"
    if case["want"] is None:
        return "wrong"
    t = a["answer"].lower()
    plain = lambda s: re.sub(r"(?<=\d),(?=\d{3})", "", s.lower())
    ok = all(re.search(rf"(?<![\w.,-]){re.escape(plain(w))}(?![\w]|[.,]\d)", plain(t)) for w in case["want"])
    if ok and case.get("lose") and plain(case["lose"]) in plain(t):  # the winner has to be named first
        ok = plain(t).index(plain(case["want"][0])) < plain(t).index(plain(case["lose"]))
    return "right" if ok else "wrong"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["dev", "held"])
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--model", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--style", choices=["catalogue", "story"], default="catalogue")
    o = ap.parse_args()
    if o.show and o.part == "held":
        sys.exit("The held-out part prints totals only.")
    import logging
    logging.getLogger("rag").setLevel(logging.CRITICAL)
    from app import jobs, pipeline
    from app.db import init_schema
    from app.settings import Filters, get_settings
    sys.stdout.reconfigure(encoding="utf-8")
    docs, cases = (story if o.style == "story" else build)(o.part, o.seed)
    init_schema()
    jobs.start()
    col = lambda key: f"gen-{o.seed}-{key}"
    subs = [jobs.submit_file(f"{title}.md", text.encode(), col(key)) for key, title, text in docs]
    jobs.wait([s["job"] for s in subs if s.get("job")], 300)
    jobs.stop()
    st = get_settings()
    if o.limit:
        cases = random.Random(3).sample(cases, o.limit)
    tally, t0 = {}, time.time()
    for c in cases:
        try:
            a = pipeline.ask_all(c["q"], st.retrieval.model_copy(update={"filters": Filters(collection=col(c["doc"]))}), None if o.model else "extractive", save=False)["answer"]
            v = judge(c, a)
        except Exception as e:  # a crash is never acceptable, so it counts as wrong
            a, v = {"answer": f"CRASH {type(e).__name__}", "reason": ""}, "wrong"
        tally.setdefault(c["kind"], {"right": 0, "wrong": 0, "refused": 0})[v] += 1
        if o.show and v != "right":
            print(f"{v:8}{c['kind']:26}{c['q']}  want {c['want']}  got {a['answer'][:70]} | {a['reason'][:70]}", flush=True)
    for k, x in sorted(tally.items()):
        print(f"{k:28} {x}")
    n = len(cases)
    s = {k: sum(x[k] for x in tally.values()) for k in ("right", "wrong", "refused")}
    able = sum(c["want"] is not None for c in cases)
    print(json.dumps({"part": o.part, "style": o.style, "questions": n, "wrong": s["wrong"], "wrong_rate": round(s["wrong"] / n, 4), "answerable": able, "answerable_refused": s["refused"], "refusal_rate": round(s["refused"] / able, 4), "seconds_per_question": round((time.time() - t0) / n, 2)}))


if __name__ == "__main__":
    main()
