"""Plain text, Markdown, HTML, XML, JSON, CSV and source code."""
import csv
import io
import json
import re

from .model import Block, Extracted, ExtractionError, attach_captions, clean, make_table, table_block

CODE = {".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript", ".java": "java",
        ".go": "go", ".rs": "rust", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".cs": "csharp", ".rb": "ruby", ".php": "php",
        ".sh": "shell", ".ps1": "powershell", ".sql": "sql", ".kt": "kotlin", ".swift": "swift", ".scala": "scala", ".lua": "lua",
        ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".ini": "ini", ".css": "css", ".cypher": "cypher", ".tf": "terraform"}


def decode(data):
    for enc in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


PIPE = re.compile(r"^\s*\|?(.+\|.+?)\|?\s*$")
RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _pipe_cells(line):
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))]


def extract_markdown(text, cfg=None):
    doc, lines, i, buf = Extracted([]), text.replace("\r\n", "\n").split("\n"), 0, []

    def flush():
        if buf:
            body = clean(" ".join(buf))
            doc.blocks.append(Block("list" if re.match(r"([-*+]|\d+[.)])\s", body) else "paragraph", body))
            buf.clear()
    while i < len(lines):
        ln = lines[i]
        if m := re.match(r"^\s*(```+|~~~+)\s*(\w*)", ln):
            flush()
            j = next((k for k in range(i + 1, len(lines)) if lines[k].strip().startswith(m.group(1))), len(lines))
            doc.blocks.append(Block("code", "\n".join(lines[i + 1:j]), meta={"language": m.group(2)}))
            i = j + 1
            continue
        if m := re.match(r"^(#{1,6})\s+(.+?)\s*#*$", ln):
            flush()
            doc.blocks.append(Block("heading", m.group(2), level=len(m.group(1))))
        elif i + 1 < len(lines) and "|" in ln and RULE.match(lines[i + 1]) and "|" in lines[i + 1]:
            flush()
            j = i + 2
            while j < len(lines) and PIPE.match(lines[j]):
                j += 1
            grid = [_pipe_cells(ln)] + [_pipe_cells(x) for x in lines[i + 2:j]]
            if t := make_table(grid, refs=[f"line {i + 1}"] + [f"line {k + 1}" for k in range(i + 2, j)], source="markdown"):
                doc.blocks.append(table_block(t))
            i = j
            continue
        elif not ln.strip():
            flush()
        else:
            if re.match(r"^\s*([-*+]|\d+[.)])\s", ln):
                flush()
            buf.append(ln)
        i += 1
    flush()
    attach_captions(doc.blocks)
    return doc


def extract_csv(data, cfg=None, name="Data"):
    text = decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if name.lower().endswith(".tsv") else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    t = make_table(rows, title=re.sub(r"\.\w+$", "", name), refs=[f"line {i + 1}" for i in range(len(rows))], source="csv")
    return Extracted([table_block(t)] if t else [])


def _json_blocks(v, path, name):
    if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
        keys = list(dict.fromkeys(k for x in v for k in x))
        flat = lambda x: x if isinstance(x, str) else "" if x is None else json.dumps(x, ensure_ascii=False)
        t = make_table([keys] + [[flat(x.get(k)) for k in keys] for x in v], title=path or name, refs=["keys"] + [f"{path}[{i}]" for i in range(len(v))], source="json")
        if t and t["has_header"] is False:  # keys are always the header, even if they look numeric
            t = None
        return [table_block(t)] if t else []
    if isinstance(v, dict):
        out, scalars = [], []
        for k, x in v.items():
            if isinstance(x, (dict, list)) and x and not (isinstance(x, list) and not any(isinstance(y, (dict, list)) for y in x)):
                out += _json_blocks(x, f"{path}.{k}" if path else str(k), name)
            else:
                scalars.append(f"{k}: {', '.join(map(str, x)) if isinstance(x, list) else x}")
        head = [Block("heading", path, level=min(path.count(".") + 1, 6))] if path else []
        return head + ([Block("paragraph", "\n".join(scalars))] if scalars else []) + out
    return [Block("paragraph", f"{path}: {json.dumps(v, ensure_ascii=False)}" if path else json.dumps(v, ensure_ascii=False))]


def extract_json(data, cfg=None, name="Data", lines=False):
    text = decode(data)
    try:
        v = [json.loads(x) for x in text.splitlines() if x.strip()] if lines else json.loads(text)
    except (ValueError, RecursionError) as e:
        raise ExtractionError(f"Invalid JSON: {e}") from e
    return Extracted(_json_blocks(v, "", re.sub(r"\.\w+$", "", name)))


def extract_xml(data, cfg=None):
    from defusedxml import ElementTree as ET
    try:
        root = ET.fromstring(data)
    except Exception as e:  # malformed, or blocked by defusedxml (entity expansion)
        raise ExtractionError(f"Could not read this XML file: {type(e).__name__}") from e
    tag = lambda e: re.sub(r"\{.*?\}", "", e.tag)
    blocks = []

    def walk(e, depth):
        kids = list(e)
        if kids and len(kids) > 1 and len({tag(k) for k in kids}) == 1 and all(len(k) or k.attrib for k in kids) and not any(len(g) for k in kids for g in k):
            recs = [{**k.attrib, **{tag(g): clean(g.text) for g in k}} for k in kids]  # repeated records are a table
            blocks.extend(_json_blocks(recs, tag(e), tag(e)))
            return
        attrs = " ".join(f"{k}={v}" for k, v in e.attrib.items())
        if kids:
            blocks.append(Block("heading", clean(f"{tag(e)} {attrs}"), level=min(depth, 6)))
            if clean(e.text):
                blocks.append(Block("paragraph", clean(e.text)))
            for k in kids:
                walk(k, depth + 1)
        elif clean(e.text) or attrs:
            blocks.append(Block("paragraph", clean(f"{tag(e)}: {clean(e.text)} {attrs}")))
    walk(root, 1)
    return Extracted(blocks)


def html_grid(table):
    """Expand rowspan and colspan so each value sits in every position it covers."""
    grid, merged = {}, []
    rows = [r for r in table.find_all("tr") if r.find_parent("table") is table]
    for r, tr in enumerate(rows):
        c = 0
        for cell in tr.find_all(["td", "th"], recursive=False):
            while (r, c) in grid:
                c += 1
            span = lambda k: min(int(v), 200) if (v := str(cell.get(k, "1"))).isdigit() and int(v) else 1
            rs, cs = span("rowspan"), span("colspan")
            if rs * cs > 1:
                merged.append([r, c, r + rs - 1, c + cs - 1])
            for y in range(r, min(r + rs, len(rows))):
                for x in range(c, c + cs):
                    grid[y, x] = clean(cell.get_text(" "))
            c += cs
    w = max((c for _, c in grid), default=-1) + 1
    return [[grid.get((r, c), "") for c in range(w)] for r in range(len(rows))], merged


def extract_html(data, cfg=None):
    from bs4 import BeautifulSoup, NavigableString
    soup = BeautifulSoup(decode(data), "lxml")
    for t in soup(["script", "style", "noscript", "template", "nav", "footer"]):
        t.decompose()
    blocks, buf = [], []
    block_tags = {"p", "div", "section", "article", "main", "body", "ul", "ol", "header", "blockquote", "figure", "dl", "aside", "html", "details"}

    def flush():
        if text := clean(" ".join(buf)):
            blocks.append(Block("paragraph", text))
        buf.clear()

    def walk(node):
        for n in node.children:
            if isinstance(n, NavigableString):
                if type(n) is NavigableString:
                    buf.append(str(n))
                continue
            if re.fullmatch(r"h[1-6]", n.name or ""):
                flush()
                blocks.append(Block("heading", clean(n.get_text(" ")), level=int(n.name[1])))
            elif n.name == "table":
                flush()
                grid, merged = html_grid(n)
                cap = n.find("caption")
                if t := make_table(grid, title=clean(cap.get_text(" ")) if cap else "", merged=merged, source="html"):
                    blocks.append(table_block(t))
            elif n.name == "pre":
                flush()
                blocks.append(Block("code", n.get_text()))
            elif n.name in ("li", "dt", "dd"):
                flush()
                walk(n)
                if text := clean(" ".join(buf)):
                    blocks.append(Block("list", text))
                buf.clear()
            elif n.name in block_tags:
                flush()
                walk(n)
                flush()
            elif n.name not in ("head",):
                walk(n)
    walk(soup.body or soup)
    flush()
    doc = Extracted([b for b in blocks if b.text])
    attach_captions(doc.blocks)
    if soup.title and soup.title.string:
        doc.meta["title"] = clean(soup.title.string)
    return doc


DEF = re.compile(r"^(?:export\s+|default\s+|pub(?:\([^)]*\))?\s+|public\s+|private\s+|protected\s+|internal\s+|static\s+|async\s+|abstract\s+|final\s+|unsafe\s+)*"
                 r"(?:def|class|function\*?|func|fn|interface|struct|enum|trait|impl|type|module|namespace|object|record|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE)|resource|const\s+\w+\s*=\s*(?:async\s*)?\()\s*([\w.:<>]*)", re.I)


def code_units(text, language):
    """(name, start_line, end_line) for each top-level definition; leftover lines become their own unit."""
    lines = text.split("\n")
    starts = []
    if language == "python":
        import ast
        try:
            for n in ast.parse(text).body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    first = min([n.lineno] + [d.lineno for d in n.decorator_list])
                    starts.append((first - 1, n.name, n.end_lineno))
        except (SyntaxError, ValueError, RecursionError):
            starts = []
    if not starts:
        hits = [(i, m.group(1) or ln.strip()[:40]) for i, ln in enumerate(lines) if (m := DEF.match(ln))]
        starts = [(i, n, hits[k + 1][0] if k + 1 < len(hits) else len(lines)) for k, (i, n) in enumerate(hits)]
    out, pos = [], 0
    for s, name, e in starts:
        if s > pos and any(x.strip() for x in lines[pos:s]):
            out.append(("", pos, s))
        out.append((name, s, e))
        pos = e
    if pos < len(lines) and any(x.strip() for x in lines[pos:]):
        out.append(("", pos, len(lines)))
    return out


def extract_code(text, name, cfg=None):
    lang = CODE.get(re.sub(r".*(\.\w+)$", r"\1", name.lower()), "")
    lines = text.replace("\r\n", "\n").split("\n")
    blocks = [Block("heading", name, level=1)]
    for unit, a, b in code_units("\n".join(lines), lang):
        if unit:
            blocks.append(Block("heading", unit, level=2))
        blocks.append(Block("code", "\n".join(lines[a:b]).strip("\n"), meta={"language": lang, "name": unit, "lines": [a + 1, b]}))
    return Extracted(blocks, meta={"language": lang})
