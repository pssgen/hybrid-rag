"""Answers table questions by computing on the stored cells instead of letting a language model do arithmetic.
Returns nothing when the question does not clearly match rows and columns."""
import json
import re

from .entities import STOP
from .query import codes, stem

OPS = [("pct", r"\bpercent(?:age)?\b.*\b(change|increase|decrease|growth|grow|grew|rise|fall)|\bgrowth rate\b|\bby what percent"),
       ("diff", r"\bdifference\b|\bhow much (?:more|less|higher|lower|bigger|larger|did)\b|\b(?:change|increase|decrease|grow|grew|rise|rose|fall|fell) (?:\w+ ){0,4}(?:between|from|by)\b"),
       ("avg", r"\baverage\b|\b(?:the|arithmetic) mean\b"), ("sum", r"\btotal\b|\bsum\b|\bcombined\b|\baltogether\b|\bin all\b"),
       ("max", r"\b(highest|largest|biggest|most|maximum|greatest|best|top|heaviest|longest|fastest|most expensive)\b"), ("min", r"\b(lowest|smallest|least|minimum|fewest|cheapest|lightest|shortest|slowest|worst)\b"),
       ("count", r"\bhow many\b|\bnumber of\b|\bcount\b")]
OP_WORDS = """total sum combined altogether average mean highest largest biggest most maximum greatest best top heaviest longest fastest lowest smallest least minimum
fewest cheapest lightest shortest slowest worst difference change increase decrease growth grow grew percent percentage many much number count more less over under above below across""".split()
COMPARE = re.compile(r"\b(more than|over|above|greater than|at least|exceed(?:s|ed|ing)?|less than|under|below|fewer than|at most)\s+[€$£]?([\d][\d,.]*)", re.I)
TOTAL = re.compile(r"^(grand |sub)?-?\s?total|^sum$|^overall$|^all\b", re.I)


def number(s):
    s = s.strip()
    m = re.fullmatch(r"([(\-−–]?)\s*[€$£¥]?\s*(-?\d[\d,\s]*(?:\.\d+)?|-?\.\d+)\s*(%|[A-Za-z€$£]{0,4})?\s*\)?", s)
    if not m:
        return None
    v = float(re.sub(r"[,\s]", "", m.group(2)))
    return -v if m.group(1) else v


def toks(s):
    return [stem(t) for t in re.findall(r"[A-Za-z]+|\d[\d,.]*\d|\d", re.sub(r"[(\[].*?[)\]]", " ", s)) if t.lower() not in STOP]


def fmt(v):
    return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v - round(v)) > 1e-9 else f"{round(v):,}"


def _cover(cell, q):
    t = toks(cell)
    return sum(x in q for x in t) / len(t) if t else 0.0


def solve(question, table):
    """-> {op, answer, sentence, cells, score} or None. cells hold row and column positions in the source."""
    q = set(toks(question))
    H, rows, refs = table["headers"], table["rows"], table["row_refs"]
    if not rows:
        return None
    nums = [[number(c) for c in r] for r in rows]
    n_col = [sum(x[c] is not None for x in nums) >= max(1, 0.6 * sum(bool(r[c]) for r in rows)) for c in range(len(H))]
    labels = [c for c in range(len(H)) if not n_col[c]] or [0]
    op = next((o for o, p in OPS if re.search(p, question, re.I)), "lookup")
    # the question has to be about this table: its words must occur in the title, headers or cells
    about = {t for s in [table["title"], *H, *(c for r in rows for c in r)] for t in toks(s)} | {stem(w) for w in OP_WORDS}
    if not q or len(q & about) / len(q) < 0.6 or any(c.lower() not in json.dumps([table["title"], H, rows], ensure_ascii=False).lower() for c in codes(question)):
        return None
    cond = COMPARE.search(question)
    if cond and op not in ("count",):
        op = "filter"
    title_hit = _cover(table["title"], q)

    # rows named in the question: every word of a label must be there, so 'North' never matches 'North East'
    named = []
    for i, r in enumerate(rows):
        best = [(len(toks(r[c])), c) for c in labels if r[c] and toks(r[c]) and _cover(r[c], q) == 1]
        if best:
            named.append((max(best)[0], i, [c for _, c in best]))
    if named:  # 'North East' in the question rules out the plain 'North' row
        text = " ".join(toks(question))
        longest = [x for x in named if not any(set(toks(rows[x[1]][x[2][0]])) < set(toks(rows[y[1]][y[2][0]])) and text.count(toks(rows[x[1]][x[2][0]])[0]) < 2 for y in named if y is not x)]
        named = longest or named
    rows_named = [i for _, i, _ in named]
    label_words = {t for _, i, cs in named for c in cs for t in toks(rows[i][c])}

    # columns named in the question, ignoring words already used for rows
    col = {c: _cover(H[c], q - label_words) for c in range(len(H)) if c not in {x for _, _, cs in named for x in cs}}
    full = [c for c, s in col.items() if s == 1]
    full = [c for c in full if not any(set(toks(H[c])) < set(toks(H[o])) for o in full)]
    partial = sorted((c for c, s in col.items() if 0 < s < 1), key=lambda c: -col[c])
    value_cols = [c for c in full if n_col[c]] or [c for c in partial if n_col[c] and col[c] == col[partial[0]]]
    only_num = [c for c in range(len(H)) if n_col[c]]
    # the only number column stands in only if the question names nothing else: 'top speed' is not about battery cycles
    if not value_cols and len(only_num) == 1 and op != "lookup" and q <= about:
        value_cols = only_num
    name = lambda i: next((rows[i][c] for c in labels if rows[i][c]), f"row {i + 1}")
    unit = lambda c: table["units"].get(H[c], "")
    val = lambda v, c: fmt(v) + (("" if unit(c) == "%" else " ") + unit(c) if unit(c) and len(unit(c)) < 12 else "%" if any("%" in rows[i][c] for i in range(len(rows))) else "")
    cell = lambda i, c: {"row": i, "column": c, "header": H[c], "label": name(i), "value": rows[i][c], "ref": refs[i], "page": table["row_pages"][i]}
    plain = [i for i in range(len(rows)) if not TOTAL.match(name(i))]
    where = f" in {table['title']}" if table["title"] else ""

    def done(answer, sentence, cells, score, **extra):
        return {"op": op, "answer": answer, "sentence": sentence, "cells": cells, "score": round(min(score + 0.15 * title_hit, 1.0), 3), **extra}

    def group():
        """Rows to aggregate: the named ones if several rows share the label, otherwise every non-total row."""
        picked = [i for i in rows_named if i in plain]
        return picked if len(picked) > 1 else plain if not rows_named else picked

    if op == "filter" or (op == "count" and cond):
        limit, word = float(cond.group(2).rstrip(".,").replace(",", "")), cond.group(1).lower()
        cols = value_cols or only_num
        if len(cols) != 1:
            return None
        c, up, eq = cols[0], not re.match(r"less|under|below|fewer|at most", word), word in ("at least", "at most")
        hit = [i for i in group() if nums[i][c] is not None and ((nums[i][c] > limit if up else nums[i][c] < limit) or (eq and nums[i][c] == limit))]
        names = ", ".join(name(i) for i in hit) or "none"
        ans = str(len(hit)) if op == "count" else names
        return done(ans, f"{len(hit)} rows have {H[c]} {word} {fmt(limit)}{where}: {names}.", [cell(i, c) for i in hit], 0.8)
    if op == "count" and len(rows_named) == 1 and value_cols:
        op = "lookup"  # 'How many X are in stock?' asks for a cell, not for a number of rows
    if op == "count":
        subject = [c for c in labels if any(t in q for t in toks(H[c]))]
        if not subject:
            return None
        other = [i for i in rows_named if i in plain]
        hit = other if other else plain
        if len(hit) < 2 and not other:
            return None
        return done(str(len(hit)), f"There are {len(hit)} matching rows{where}.", [cell(i, subject[0]) for i in hit], 0.6)
    if op in ("max", "min"):
        if len(value_cols) != 1:
            return None
        c = value_cols[0]
        pool = [i for i in group() if nums[i][c] is not None]
        if len(pool) < 2:
            return None
        pick = (max if op == "max" else min)(nums[i][c] for i in pool)
        hit = [i for i in pool if nums[i][c] == pick]
        names = " and ".join(name(i) for i in hit)
        return done(names, f"{names} {'has' if len(hit) == 1 else 'have'} the {'highest' if op == 'max' else 'lowest'} {H[c]}{where}: {val(pick, c)}.", [cell(i, c) for i in hit], 0.7 + 0.15 * (col.get(c, 0) == 1), compared=len(pool))
    if op in ("sum", "avg"):
        if len(rows_named) == 1 and len(value_cols) < 2 and op == "sum" and TOTAL.match(name(rows_named[0])) and value_cols:
            i, c = rows_named[0], value_cols[0]
            return done(val(nums[i][c], c), f"{name(i)} {H[c]}{where} is {val(nums[i][c], c)}.", [cell(i, c)], 0.85) if nums[i][c] is not None else None
        if len(rows_named) == 1 and rows_named[0] in plain and (len(value_cols) > 1 or not value_cols):
            i, cs = rows_named[0], value_cols or only_num
            cs = [c for c in cs if nums[i][c] is not None and not TOTAL.match(H[c])]
            if len(cs) < 2 or len({unit(c) for c in cs}) > 1:
                return None
            v = sum(nums[i][c] for c in cs) / (len(cs) if op == "avg" else 1)
            return done(val(v, cs[0]), f"The {'average' if op == 'avg' else 'total'} for {name(i)} across {', '.join(H[c] for c in cs)}{where} is {val(v, cs[0])}.", [cell(i, c) for c in cs], 0.7)
        if len(value_cols) != 1:
            return None
        c = value_cols[0]
        pool = [i for i in group() if nums[i][c] is not None]
        if len(pool) < 2:
            return None
        v = sum(nums[i][c] for i in pool) / (len(pool) if op == "avg" else 1)
        stated = next((nums[i][c] for i in range(len(rows)) if i not in plain and nums[i][c] is not None), None)
        extra = {"stated_total": stated} if op == "sum" and len(pool) == len(plain) and stated is not None and abs(stated - v) > 0.01 * max(abs(v), 1) else {}
        return done(val(v, c), f"The {'average' if op == 'avg' else 'total'} {H[c]} over {len(pool)} rows{where} is {val(v, c)}.", [cell(i, c) for i in pool], 0.65 + 0.15 * (col.get(c, 0) == 1), **extra)
    if op in ("diff", "pct"):
        pair = None
        if len(rows_named) == 2 and len(value_cols) == 1:
            pair = [(rows_named[0], value_cols[0]), (rows_named[1], value_cols[0])]
        elif len(rows_named) == 1 and len(value_cols) == 2:
            pair = [(rows_named[0], value_cols[0]), (rows_named[0], value_cols[1])]
        if not pair or any(nums[i][c] is None for i, c in pair):
            return None
        (i, a), (j, b) = pair
        x, y = nums[i][a], nums[j][b]
        describe = lambda i, c: f"{name(i)} {H[c]} {val(nums[i][c], c)}"
        if op == "pct":
            if x == 0:
                return None
            r = (y - x) / abs(x) * 100
            return done(f"{fmt(round(r, 1))}%", f"The change from {describe(i, a)} to {describe(j, b)}{where} is {fmt(round(r, 1))}%.", [cell(i, a), cell(j, b)], 0.85)
        return done(val(abs(y - x), a), f"The difference between {describe(i, a)} and {describe(j, b)}{where} is {val(abs(y - x), a)}.", [cell(i, a), cell(j, b)], 0.85)
    # lookup: exactly one row and one column
    if len(rows_named) == 1:
        target = [c for c in full if rows[rows_named[0]][c]] or [c for c in partial[:1] if rows[rows_named[0]][c] and (len(partial) < 2 or col[partial[0]] > col[partial[1]])]
        if len(target) == 1:
            i, c = rows_named[0], target[0]
            v = rows[i][c] + (f" {unit(c)}" if unit(c) and nums[i][c] is not None and unit(c) not in rows[i][c] else "")
            return done(v, f"{name(i)}: {H[c]} is {v}{where}.", [cell(i, c)], 0.6 + 0.3 * col[c])
    # the reverse: 'Which region had revenue of 120?'
    return None


def answer_from_tables(question, tables):
    """Best computed answer over the candidate tables; refuses when two tables disagree equally well."""
    found = []
    for t in tables:
        r = solve(question, json.loads(t["data"]) if isinstance(t["data"], str) else t["data"])
        if r and r["score"] >= 0.6:
            found.append({**r, "table": t["id"], "title": t["title"], "doc": t["doc"], "document": t["document"], "page": t["page"], "order": t.get("order", 0)})
    found.sort(key=lambda r: (-r["score"], r["order"]))
    if len(found) > 1 and found[0]["score"] - found[1]["score"] < 0.05 and found[0]["answer"] != found[1]["answer"]:
        found[0]["rival"] = {"answer": found[1]["answer"], "document": found[1]["document"], "title": found[1]["title"], "sentence": found[1]["sentence"]}
    return found[0] if found else None


def recompute(result, question, table):
    """Citation check for a computed claim: run it again on the stored cells and compare every cited value."""
    again = solve(question, table)
    return bool(again and again["answer"] == result["answer"] and all(table["rows"][c["row"]][c["column"]] == c["value"] for c in result["cells"]))
