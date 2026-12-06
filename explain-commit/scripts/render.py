#!/usr/bin/env python3
"""Render an explain-commit report: real git diff + explanation JSON -> one HTML file.

Fails (exit 1) when any changed line is not covered by a block, or when the
JSON refers to blocks, APIs or line ranges that do not exist.
Stdlib only.
"""
import argparse
import html
import json
import re
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "template.html"
SKIM_ROWS = 12  # rows shown for a skim block (generated / lock files)
KINDS = ("source", "test", "docs", "config", "generated")
CALL_KINDS = ("source", "config")  # files whose blocks appear in the "who calls whom" diagram


# ---------------------------------------------------------------- diff parsing

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, "-c", "core.quotepath=off", *args],
        check=True, capture_output=True, text=True, errors="replace",
    ).stdout


def parse_diff(text):
    """Return {path: {"rows": [...], "binary": bool, "status": str}} in diff order.

    Each row: {"kind": "+"|"-"|" "|"@", "old": int|None, "new": int|None, "text": str}
    """
    files, cur, old_n, new_n = {}, None, 0, 0
    for line in text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", line)
            path = m.group(2) if m else line.split()[-1]
            cur = files.setdefault(path, {"rows": [], "binary": False, "status": "modified"})
            continue
        if cur is None:
            continue
        if line.startswith("new file mode"):
            cur["status"] = "added"
        elif line.startswith("deleted file mode"):
            cur["status"] = "deleted"
        elif line.startswith("rename from "):
            cur["status"] = "renamed from " + line[len("rename from "):]
        elif line.startswith("Binary files"):
            cur["binary"] = True
        elif line.startswith(("--- ", "+++ ", "index ", "similarity ", "rename to ", "old mode", "new mode")):
            pass
        elif line.startswith("@@"):
            m = HUNK_RE.match(line)
            old_n, new_n = int(m.group(1)), int(m.group(2))
            cur["rows"].append({"kind": "@", "old": None, "new": None, "text": m.group(3)})
        elif line.startswith("+"):
            cur["rows"].append({"kind": "+", "old": None, "new": new_n, "text": line[1:]})
            new_n += 1
        elif line.startswith("-"):
            cur["rows"].append({"kind": "-", "old": old_n, "new": None, "text": line[1:]})
            old_n += 1
        elif line.startswith(" ") or line == "":
            cur["rows"].append({"kind": " ", "old": old_n, "new": new_n, "text": line[1:]})
            old_n += 1
            new_n += 1
        # "\ No newline at end of file" is ignored
    return files


# ---------------------------------------------------------------- validation

def as_list(v):
    return v if isinstance(v, list) else [v] if v else []


def in_range(n, rng):
    return rng is not None and n is not None and rng[0] <= n <= rng[1]


def row_in_block(row, block):
    if row["kind"] == "@":
        return False
    return in_range(row["new"], block.get("new")) or in_range(row["old"], block.get("old"))


def validate(diff, data):
    errors, warnings = [], []
    blocks = data.get("blocks", [])
    block_ids = {b["id"] for b in blocks}
    api_ids = {a["id"] for a in data.get("apis", [])}
    file_paths = {f["path"] for f in data.get("files", [])}

    if len(block_ids) != len(blocks):
        errors.append("duplicate block ids")
    for path in diff:
        if path not in file_paths:
            errors.append(f"files[]: no entry for changed file {path}")
    for p in file_paths - set(diff):
        errors.append(f"files[]: {p} is not in this commit")
    for f in data.get("files", []):
        if f.get("kind") not in KINDS:
            errors.append(f"files[]: {f['path']} kind must be one of {', '.join(KINDS)}")
    for i, st in enumerate(data.get("flow", []), 1):
        if st.get("block") and st["block"] not in block_ids:
            errors.append(f"flow step {i}: unknown block id {st['block']}")
    for i, alt in enumerate(data.get("alternatives", []), 1):
        where = f"alternative {i} ({alt.get('decision', '')[:40]})"
        if "chosen" in alt:
            errors.append(f"{where}: 'chosen' is replaced by 'block' + 'lines' + 'commit' (see references/schema.md)")
        b = next((x for x in blocks if x["id"] == alt.get("block")), None)
        if b is None:
            errors.append(f"{where}: 'block' must name the block whose code it discusses")
            continue
        if b.get("file") in diff:
            lo, hi = alt.get("lines") or b.get("new") or [0, 0]
            if not any(r["new"] is not None and lo <= r["new"] <= hi for r in diff[b["file"]]["rows"]):
                errors.append(f"{where}: lines {lo}-{hi} match no new-file line of {b['file']} in the diff")
        if not alt.get("options"):
            errors.append(f"{where}: needs at least one option")
    for fd in data.get("findings", []):
        for bid in as_list(fd.get("block")):
            if bid not in block_ids:
                errors.append(f"finding '{fd.get('title')}': unknown block id {bid}")

    for b in blocks:
        where = f"block {b['id']}"
        if b.get("file") not in diff:
            errors.append(f"{where}: file {b.get('file')} is not in this commit")
            continue
        if not b.get("new") and not b.get("old"):
            errors.append(f"{where}: needs a 'new' or 'old' line range")
            continue
        rows = [r for r in diff[b["file"]]["rows"] if row_in_block(r, b)]
        if not rows:
            errors.append(f"{where}: range new={b.get('new')} old={b.get('old')} matches no diff line")
        for note in b.get("line_notes", []):
            side = "new" if "new" in note else "old"
            if not any(r[side] == note.get(side) for r in rows):
                errors.append(f"{where}: line note {side}={note.get(side)} is outside the block")
        for ref in b.get("apis", []):
            if ref not in api_ids:
                errors.append(f"{where}: unknown api id {ref}")
        changed = sum(r["kind"] in "+-" for r in rows)
        kind = next((f.get("kind") for f in data.get("files", []) if f["path"] == b["file"]), None)
        if changed > 15 and not b.get("line_notes") and not b.get("skim") and kind not in ("test", "docs", "generated"):
            warnings.append(f"{where}: {changed} changed lines and no line notes - is every line explained?")

    for a in data.get("apis", []):
        if not any(r.get("url") for r in a.get("refs", [])):
            errors.append(f"api {a['id']}: needs at least one reference with a url")

    # inline references in any text field
    blob = json.dumps(data)
    for kind, ref, _ in re.findall(REF_RE, blob):
        if (kind == "api" and ref not in api_ids) or (kind == "block" and ref not in block_ids):
            errors.append(f"inline [[{kind}:{ref}]] refers to nothing")

    # coverage
    uncovered = {}
    for path, f in diff.items():
        fb = [b for b in blocks if b.get("file") == path]
        if f["binary"]:
            if not fb:
                uncovered[path] = ["binary file"]
            continue
        runs = []  # [side, first, last, first_text]
        for r in f["rows"]:
            if r["kind"] in "+-" and not any(row_in_block(r, b) for b in fb):
                side, n = ("new", r["new"]) if r["kind"] == "+" else ("old", r["old"])
                if runs and runs[-1][0] == side and runs[-1][2] == n - 1:
                    runs[-1][2] = n
                else:
                    runs.append([side, n, n, r["kind"] + r["text"][:60]])
        if runs:
            uncovered[path] = [f"{s} {a}-{b}: {t}" if a != b else f"{s} {a}: {t}" for s, a, b, t in runs]
    for path, lines in uncovered.items():
        errors.append(f"uncovered lines in {path}:\n    " + "\n    ".join(lines))
    return errors, warnings


# ---------------------------------------------------------------- text helpers

def make_inline(apis, blocks):
    api_by = {a["id"]: a for a in apis}
    block_by = {b["id"]: b for b in blocks}

    def inline(s):
        if not s:
            return ""
        stash = []

        def keep(h):
            stash.append(h)
            return f"\x00{len(stash) - 1}\x00"

        def code(m):  # short tokens like `--replace` must not break at their hyphens
            c = m.group(1)
            cls = ' class="nb"' if len(c) <= 28 and " " not in c else ""
            return keep(f"<code{cls}>{html.escape(c)}</code>")

        s = re.sub(r"`([^`]+)`", code, s)

        def ref(m):
            kind, rid, label = m.group(1), m.group(2), m.group(3)
            if kind == "api":
                return keep(api_link(api_by[rid], label))
            return keep(f'<a class="xref" href="#b-{rid}">{html.escape(label) if label else title_html(block_by[rid])}</a>')

        s = re.sub(REF_RE, ref, s)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                   lambda m: keep(f'<a href="{html.escape(m.group(2))}">{html.escape(m.group(1), quote=False)}</a>'), s)
        s = html.escape(s, quote=False)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
        while "\x00" in s:  # stashed pieces can contain other stashed pieces (code inside a link label)
            s = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], s)
        return s

    def api_link(a, label=None):
        text = label or a.get("short") or a["name"]
        url = next(r["url"] for r in a["refs"] if r.get("url"))
        return (f'<a class="api" href="{html.escape(url)}" target="_blank" rel="noopener" '
                f'data-tip="{html.escape(plain_text(a["plain"]))}"><code>{html.escape(text)}</code></a>')

    def title_html(b):
        return inline(b["title"])

    def prose(s):
        """Paragraphs split by blank lines; '- ' lines become a list."""
        if not s:
            return ""
        out = []
        for para in re.split(r"\n\s*\n", s.strip()):
            lines = para.splitlines()
            if all(l.lstrip().startswith("- ") for l in lines):
                out.append("<ul>" + "".join(f"<li>{inline(l.lstrip()[2:])}</li>" for l in lines) + "</ul>")
            else:
                out.append(f"<p>{inline(' '.join(l.strip() for l in lines))}</p>")
        return "".join(out)

    return inline, prose, api_link, title_html


REF_RE = r"\[\[(api|block):([^\]|]+)(?:\|([^\]]+))?\]\]"


def plain_text(s):
    """Markup stripped, for hover text."""
    s = re.sub(REF_RE, lambda m: m.group(3) or m.group(2), s or "")
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    return re.sub(r"`|\*\*|(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)", "", s)


PY_TOKEN = re.compile(
    r"(?P<com>#.*$)"
    r"|(?P<str>[rRbBfFuU]{0,2}(\"\"\"|'''|\"(?:\\.|[^\"\\])*\"?|'(?:\\.|[^'\\])*'?))"
    r"|(?P<dec>^\s*@[\w.]+)"
    r"|(?P<kw>\b(?:def|class|return|if|elif|else|for|while|in|not|and|or|is|None|True|False|"
    r"import|from|as|with|try|except|finally|raise|yield|lambda|pass|break|continue|async|await|global|nonlocal|assert|del)\b)"
    r"|(?P<num>\b\d+(?:\.\d+)?\b)"
)


def highlight(text, path):
    if not path.endswith(".py"):
        return html.escape(text)
    out, pos = [], 0
    for m in PY_TOKEN.finditer(text):
        out.append(html.escape(text[pos:m.start()]))
        cls = {"com": "c", "str": "s", "dec": "d", "kw": "k", "num": "n"}[m.lastgroup]
        out.append(f'<span class="t{cls}">{html.escape(m.group(0))}</span>')
        pos = m.end()
    out.append(html.escape(text[pos:]))
    return "".join(out)


def indent(text):
    """Leading whitespace width, so wrapped lines hang under the code, not at column 0."""
    stripped = text.lstrip(" \t")
    return len(text[: len(text) - len(stripped)].expandtabs(4)) if stripped else 0


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# ---------------------------------------------------------------- rendering

def render_rows(rows, path, notes, inline, skim):
    noted = {k for k in notes}
    shown = [r for i, r in enumerate(rows) if not skim or i < SKIM_ROWS
             or ("new", r["new"]) in noted or ("old", r["old"]) in noted]
    out, last = [], None
    for r in shown:
        if last is not None and r is not last["next"]:
            out.append('<tr class="gap"><td colspan="4">&#8942;</td></tr>')
        last = r
        cls = {"+": "add", "-": "del", " ": "ctx"}[r["kind"]]
        sign = {"+": "+", "-": "&minus;", " ": ""}[r["kind"]]
        key = ("new", r["new"]) if r["kind"] != "-" else ("old", r["old"])
        note = notes.get(key) or (notes.get(("old", r["old"])) if r["kind"] == " " else None)
        mark = f'<sup class="mk">{note[0]}</sup>' if note else ""
        out.append(
            f'<tr class="{cls}"><td class="ln">{r["old"] or ""}</td><td class="ln">{r["new"] or ""}</td>'
            f'<td class="sg">{sign}</td><td class="tx" style="--ind:{indent(r["text"])}ch">'
            f'{highlight(r["text"], path) or "&nbsp;"}{mark}</td></tr>')
        if note:
            out.append(f'<tr class="note"><td colspan="3"></td><td><span class="mk">{note[0]}</span>'
                       f'{inline(note[1])}</td></tr>')
    if len(shown) < len(rows):
        out.append(f'<tr class="gap"><td colspan="4">{len(rows) - len(shown)} more lines not shown, '
                   f'summarised beside this code</td></tr>')
    return "".join(out)


def link_list(items, block_by, inline):
    parts = []
    for it in items:
        if it in block_by:
            parts.append(f'<a class="xref" href="#b-{it}">{inline(block_by[it]["title"])}</a>')
        else:
            parts.append(inline(it))
    return "".join(f"<li>{p}</li>" for p in parts)


def wrap(text, width, max_lines):
    words = []
    for word in text.split():  # break long identifiers after "_", "/" or "." rather than mid-name
        while len(word) > width:
            cut = max((word.rfind(c, 0, width) for c in "_/."), default=-1)
            cut = cut + 1 if cut > 0 else width
            words.append(word[:cut])
            word = word[cut:]
        words.append(word)
    lines, cur = [], ""
    for word in words:
        if cur and len(cur) + 1 + len(word) > width:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: width - 1].rstrip() + "…"
    return [l if len(l) <= width else l[: width - 1] + "…" for l in lines]


def call_graph(blocks, block_by, in_graph):
    """Inline SVG of the call graph: one box per block (or per `node` shared by several
    blocks), one box per existing function named in calls/called_by, top-down layers."""
    nodes, edges = {}, set()

    def key_of(entry, owner=None):
        b = block_by.get(entry)
        if b is not None:
            if not in_graph(b):
                return None
            k = "n:" + (b.get("node") or b["id"])
            if k not in nodes:
                nodes[k] = {"label": plain_text(b.get("node") or b["title"]), "sub": "",
                            "href": f"#b-{b['id']}", "tip": plain_text(b["title"]), "ext": False}
            return k
        k = "x:" + entry
        if k not in nodes:
            names = re.findall(r"`([^`]+)`", entry)
            loc = re.sub(r"`[^`]*`", "", entry).strip()
            nodes[k] = {"label": " ".join(names) if names else entry, "sub": loc if names else "",
                        "href": None, "tip": plain_text(entry), "ext": True}
        return k

    for b in blocks:
        if not in_graph(b):
            continue
        for c in b.get("calls", []):
            src, dst = key_of(b["id"]), key_of(c)
            if dst and src != dst:
                edges.add((src, dst))
        for c in b.get("called_by", []):
            src, dst = key_of(c), key_of(b["id"])
            if src and src != dst:
                edges.add((src, dst))
    used = {k for e in edges for k in e}
    order = [k for k in nodes if k in used]
    if not order:
        return ""
    out_e = {k: [] for k in order}
    for s, t in sorted(edges, key=lambda e: (order.index(e[0]), order.index(e[1]))):
        out_e[s].append(t)

    # break cycles: drop edges that point back into the DFS stack
    state, dag = {}, set()

    def dfs(u):
        state[u] = 1
        for v in out_e[u]:
            if state.get(v) == 1:
                continue
            dag.add((u, v))
            if v not in state:
                dfs(v)
        state[u] = 2

    indeg = {k: 0 for k in order}
    for s, t in edges:
        indeg[t] += 1
    for k in sorted(order, key=lambda k: (indeg[k] > 0, order.index(k))):
        if k not in state:
            dfs(k)

    # longest-path layering, top-down
    layer = {k: 0 for k in order}
    for _ in order:
        changed = False
        for s, t in dag:
            if layer[t] < layer[s] + 1:
                layer[t] = layer[s] + 1
                changed = True
        if not changed:
            break
    rows = [[k for k in order if layer[k] == i] for i in range(max(layer.values()) + 1)]

    # an edge that spans several layers gets an invisible waypoint in each layer it
    # crosses, so the ordering below keeps it in a lane between the boxes
    chains = {}
    for e in sorted(dag, key=lambda e: (order.index(e[0]), order.index(e[1]))):
        chains[e] = []
        for i in range(layer[e[0]] + 1, layer[e[1]]):
            w = f"w{len(chains)}-{i}"
            rows[i].append(w)
            chains[e].append(w)
    up, down = {}, {}
    for e, ws in chains.items():
        pts = [e[0], *ws, e[1]]
        for u, v in zip(pts, pts[1:]):
            down.setdefault(u, []).append(v)
            up.setdefault(v, []).append(u)

    # reduce crossings: barycenter sweeps down and up
    def sweep(i, ref, nbrs):
        pos = {k: j for j, k in enumerate(ref)}
        cur = {k: j for j, k in enumerate(rows[i])}

        def key(k):
            ps = [pos[n] for n in nbrs.get(k, []) if n in pos]
            return (sum(ps) / len(ps) if ps else cur[k], cur[k])
        rows[i].sort(key=key)

    for _ in range(6):
        for i in range(1, len(rows)):
            sweep(i, rows[i - 1], up)
        for i in range(len(rows) - 2, -1, -1):
            sweep(i, rows[i + 1], down)

    # geometry
    W, WP, GAP_X, GAP_W, GAP_Y, PAD, LINE, SUB = 196, 10, 22, 8, 50, 8, 16, 14
    for k in order:
        n = nodes[k]
        n["lines"] = wrap(n["label"], 24, 3)
        # existing code: show file:line only, the full path is in the hover text
        n["subl"] = wrap(n["sub"].split("/")[-1], 30, 1) if n["sub"] else []
        n["h"] = 16 + LINE * len(n["lines"]) + SUB * len(n["subl"])

    def row_width(r):
        ws = [W if k in nodes else WP for k in r]
        gaps = [GAP_X if a in nodes and b in nodes else GAP_W for a, b in zip(r, r[1:])]
        return sum(ws) + sum(gaps)

    width = max(row_width(r) for r in rows) + 2 * PAD
    y, wpt, band = PAD, {}, []
    for r in rows:
        x = (width - row_width(r)) / 2
        hmax = max(nodes[k]["h"] for k in r if k in nodes)
        band.append((y, y + hmax))
        for j, k in enumerate(r):
            if j:
                x += GAP_X if r[j - 1] in nodes and k in nodes else GAP_W
            if k in nodes:
                nodes[k]["x"], nodes[k]["y"] = x, y + (hmax - nodes[k]["h"]) / 2
                x += W
            else:
                wpt[k] = x + WP / 2
                x += WP
        y += hmax + GAP_Y
    height = y - GAP_Y + PAD
    ids = {k: f"cg{i}" for i, k in enumerate(order)}

    svg = [f'<svg class="cg" viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" '
           f'style="min-width:{0.8 * width:.0f}px" role="img" aria-label="Call graph of the changed code">'
           '<defs><marker id="cg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
           'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="cg-head"/>'
           '</marker></defs><g class="cg-edges">']

    # ports: spread a box's outgoing edges along its bottom and incoming edges along its
    # top, ordered by where each edge heads next, so parallel edges do not overlap
    def xof(k):
        return wpt[k] if k in wpt else nodes[k]["x"] + W / 2

    port = {}
    for k in order:
        outs = [e for e in chains if e[0] == k]
        ins = [e for e in chains if e[1] == k]
        outs.sort(key=lambda e: xof((chains[e] or [e[1]])[0]))
        ins.sort(key=lambda e: xof((chains[e] or [e[0]])[-1]))
        for side, mine in (("out", outs), ("in", ins)):
            for i, e in enumerate(mine):
                port[(side, e)] = nodes[k]["x"] + W * (0.5 if len(mine) == 1 else 0.15 + 0.7 * i / (len(mine) - 1))

    def vcurve(x1, y1, x2, y2):
        dy = (y2 - y1) / 2
        return f" C{x1:.0f},{y1 + dy:.0f} {x2:.0f},{y2 - dy:.0f} {x2:.0f},{y2:.0f}"

    for s, t in sorted(edges, key=lambda e: (order.index(e[0]), order.index(e[1]))):
        a, b = nodes[s], nodes[t]
        back = (s, t) not in chains
        if back:  # loops round the right-hand side, dashed
            x1, y1, x2, y2 = a["x"] + W, a["y"] + a["h"] / 2, b["x"] + W, b["y"] + b["h"] / 2
            d = f"M{x1:.0f},{y1:.0f} C{x1 + 60:.0f},{y1:.0f} {x2 + 60:.0f},{y2:.0f} {x2 + 2:.0f},{y2:.0f}"
        else:
            x, yy = port[("out", (s, t))], a["y"] + a["h"]
            d = f"M{x:.0f},{yy:.0f}"
            for w in chains[(s, t)]:
                top, bottom = band[int(w.rsplit("-", 1)[1])]
                d += vcurve(x, yy, wpt[w], top) + f" L{wpt[w]:.0f},{bottom:.0f}"
                x, yy = wpt[w], bottom
            d += vcurve(x, yy, port[("in", (s, t))], b["y"] - 2)
        svg.append(f'<path class="cg-edge{" cg-back" if back else ""}" data-f="{ids[s]}" data-t="{ids[t]}" '
                   f'd="{d}" marker-end="url(#cg-arrow)"/>')
    svg.append('</g><g class="cg-nodes">')
    for k in order:
        n = nodes[k]
        cls = "cg-node cg-ext" if n["ext"] else "cg-node"
        inner = [f'<title>{html.escape(n["tip"])}</title>',
                 f'<rect x="{n["x"]:.0f}" y="{n["y"]:.0f}" width="{W}" height="{n["h"]:.0f}" rx="6"/>']
        ty = n["y"] + 8
        for line in n["lines"]:
            ty += LINE
            inner.append(f'<text x="{n["x"] + W / 2:.0f}" y="{ty - 4:.0f}" class="cg-l">{html.escape(line)}</text>')
        for line in n["subl"]:
            ty += SUB
            inner.append(f'<text x="{n["x"] + W / 2:.0f}" y="{ty - 3:.0f}" class="cg-s">{html.escape(line)}</text>')
        body = "".join(inner)
        if n["href"]:
            svg.append(f'<a class="{cls}" data-k="{ids[k]}" href="{n["href"]}">{body}</a>')
        else:
            svg.append(f'<g class="{cls}" data-k="{ids[k]}" tabindex="0">{body}</g>')
    svg.append("</g></svg>")
    return "".join(svg)


def render(diff, data, commit_meta):
    blocks, apis = data.get("blocks", []), data.get("apis", [])
    inline, prose, api_link, title_html = make_inline(apis, blocks)
    block_by = {b["id"]: b for b in blocks}
    api_by = {a["id"]: a for a in apis}

    def api_item(a):
        """One API in a block's sidebar: its name linked to the docs, what it does, and every source."""
        refs = " &middot; ".join(
            f'<a href="{html.escape(r["url"])}" target="_blank" rel="noopener">{inline(r["label"])}</a>'
            if r.get("url") else inline(r["label"]) for r in a["refs"])
        lib = f'<span class="lib">{html.escape(a["library"])}</span>' if a.get("library") else ""
        return (f'<li>{api_link(a, a["name"])}{lib}<p>{inline(a["plain"])}</p>'
                f'<p class="src">Sources: {refs}</p></li>')

    files = data["files"]
    kind_of = {f["path"]: f.get("kind") for f in files}
    toc, body = [], []

    def xref(b):
        return f'<a class="xref" href="#b-{b["id"]}">{title_html(b)}</a>'

    # tests that exercise a block: test blocks whose calls name it
    tested_by = {}
    for b in blocks:
        if kind_of.get(b["file"]) == "test":
            for c in b.get("calls", []):
                tested_by.setdefault(c, []).append(b["id"])

    # chain rows so render_rows can show gaps between non-adjacent lines
    for f in diff.values():
        for i, r in enumerate(f["rows"]):
            r["next"] = f["rows"][i + 1] if i + 1 < len(f["rows"]) else None

    # ---- summary
    s = data["summary"]
    body.append('<section id="summary"><h2>What this commit does</h2>')
    body.append(f'<div class="lede">{prose(s["what"])}</div>')
    if s.get("why"):
        body.append(f'<h3>Why it was needed</h3>{prose(s["why"])}')
    if s.get("before") or s.get("after"):
        body.append('<div class="ba"><div><h4>Before</h4>' + prose(s.get("before", "")) +
                    '</div><div><h4>After</h4>' + prose(s.get("after", "")) + '</div></div>')
    if s.get("mental_model"):
        body.append(f'<h3>The mental model</h3><div class="model">{prose(s["mental_model"])}</div>')
    if data.get("findings"):
        counts = {}
        for fd in data["findings"]:
            counts[fd.get("severity", "note")] = counts.get(fd.get("severity", "note"), 0) + 1
        parts = ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in counts.items())
        body.append(f'<p class="watch">Reading this commit turned up {len(data["findings"])} things to watch '
                    f'({html.escape(parts)}). <a href="#findings">See them</a>.</p>')
    body.append("</section>")
    toc.append('<a href="#summary">What this commit does</a>')

    # ---- where it fits
    if data.get("flow") or any(b.get("calls") or b.get("called_by") for b in blocks):
        body.append('<section id="fits"><h2>How it fits together</h2>')
        if data.get("flow_intro"):
            body.append(prose(data["flow_intro"]))
        if data.get("flow"):
            body.append('<ol class="flow">')
            for st in data["flow"]:
                extra = ""
                if st.get("block"):
                    extra += f' <a class="xref" href="#b-{st["block"]}">see the code</a>'
                if st.get("where"):
                    extra += f' <span class="where">{html.escape(st["where"])}</span>'
                body.append(f'<li>{inline(st["step"])}{extra}</li>')
            body.append("</ol>")
        rel = [b for b in blocks if (b.get("calls") or b.get("called_by")) and kind_of.get(b["file"]) in CALL_KINDS]
        graph = call_graph(blocks, block_by, lambda b: kind_of.get(b["file"]) in CALL_KINDS) if rel else ""
        if graph:
            body.append('<h3 id="calls">Who calls whom</h3><p class="hint">Arrows point from caller to callee. '
                        'Solid boxes are code in this commit (click one to jump to it); dashed grey boxes are '
                        'existing code. Hover a box to highlight its connections. Tests, docs and blocks '
                        'with no calls are left out.</p>'
                        f'<div class="callgraph">{graph}</div>')
        body.append("</section>")
        toc.append('<a href="#fits">How it fits together</a>')

    # ---- files
    body.append('<section id="files"><h2>The files</h2><table class="files"><thead><tr><th>File</th>'
                '<th>Change</th><th>What it is, and what changed</th></tr></thead><tbody>')
    for f in files:
        d = diff[f["path"]]
        add = sum(r["kind"] == "+" for r in d["rows"])
        rem = sum(r["kind"] == "-" for r in d["rows"])
        body.append(f'<tr><td><a href="#f-{slug(f["path"])}"><code>{html.escape(f["path"])}</code></a>'
                    f'<div class="kind">{html.escape(f.get("kind", ""))} &middot; {html.escape(d["status"])}</div></td>'
                    f'<td class="stat"><span class="a">+{add}</span> <span class="r">&minus;{rem}</span></td>'
                    f'<td>{prose(f["role"])}{prose(f.get("change", ""))}</td></tr>')
    body.append("</tbody></table></section>")
    toc.append('<a href="#files">The files</a>')

    # ---- walkthrough
    body.append('<section id="walk"><h2>Line by line</h2>')
    if data.get("walk_intro"):
        body.append(prose(data["walk_intro"]))
    toc.append('<a href="#walk">Line by line</a>')
    sub = []
    for f in files:
        path = f["path"]
        d = diff[path]
        fid = f"f-{slug(path)}"
        sub.append(f'<a href="#{fid}"><code>{html.escape(path.split("/")[-1])}</code></a>')
        body.append(f'<div class="file" id="{fid}"><h3 class="fh"><code>{html.escape(path)}</code></h3>'
                    f'<div class="frole">{prose(f["role"])}</div>')
        fb = [b for b in blocks if b["file"] == path]
        order = {id(r): i for i, r in enumerate(d["rows"])}
        fb.sort(key=lambda b: min((order[id(r)] for r in d["rows"] if row_in_block(r, b)), default=0))
        for b in fb:
            rows = [r for r in d["rows"] if row_in_block(r, b)]
            notes = {}
            for i, n in enumerate(b.get("line_notes", []), 1):
                side = "new" if "new" in n else "old"
                notes[(side, n[side])] = (i, n["note"])
            meta = []
            if b.get("apis"):
                meta.append('<div class="meta"><h5>APIs used</h5><ul class="apiused">' + "".join(
                    api_item(api_by[a]) for a in b["apis"]) + "</ul></div>")
            if b.get("called_by"):
                meta.append(f'<div class="meta"><h5>Called by</h5><ul>{link_list(b["called_by"], block_by, inline)}</ul></div>')
            if b.get("calls"):
                meta.append(f'<div class="meta"><h5>Calls</h5><ul>{link_list(b["calls"], block_by, inline)}</ul></div>')
            if tested_by.get(b["id"]):
                meta.append(f'<div class="meta"><h5>Tested by</h5><ul>{link_list(tested_by[b["id"]], block_by, inline)}</ul></div>')
            flags = [fd for fd in data.get("findings", []) if b["id"] in as_list(fd.get("block"))]
            if flags:
                meta.append('<div class="meta flag"><h5>Watch out</h5><ul>' + "".join(
                    f'<li><a href="#fd-{slug(fd["title"])}">{inline(fd["title"])}</a></li>' for fd in flags) + "</ul></div>")
            rng = " and ".join(f"{side} {b[side][0]}&ndash;{b[side][1]}" for side in ("old", "new") if b.get(side))
            body.append(
                f'<article class="block" id="b-{b["id"]}"><div class="code"><table class="diff">'
                f'{render_rows(rows, path, notes, inline, b.get("skim"))}</table></div>'
                f'<div class="explain"><h4>{inline(b["title"])}</h4><div class="rng">lines {rng}</div>'
                f'{prose(b["explain"])}{"".join(meta)}</div></article>')
        body.append("</div>")
    toc.append('<div class="sub">' + "".join(sub) + "</div>")
    body.append("</section>")

    # ---- alternatives: the commit's code, then other ways to write it, with trade-offs
    if data.get("alternatives"):
        body.append('<section id="alts"><h2>Other ways it could have been done</h2>'
                    '<p class="hint">Each entry quotes a piece of this commit, then shows another way to '
                    'write it, what that would gain and cost compared with the commit, and why the commit '
                    'does it the way it does.</p>')
        for n, alt in enumerate(data["alternatives"], 1):
            b = block_by[alt["block"]]
            lo, hi = alt.get("lines") or b.get("new") or [0, 0]
            rows = [r for r in diff[b["file"]]["rows"] if r["new"] is not None and lo <= r["new"] <= hi]
            body.append(f'<div class="alt" id="alt-{slug(alt["decision"])}"><h3>{n}. {inline(alt["decision"])}</h3>'
                        f'<div class="alt-now"><h4>In this commit</h4>'
                        f'<div class="alt-src"><code>{html.escape(b["file"])}:{lo}-{hi}</code> in {xref(b)}</div>'
                        f'<div class="code"><table class="diff">{render_rows(rows, b["file"], {}, inline, False)}'
                        f'</table></div>{prose(alt.get("commit", ""))}</div>')
            for i, o in enumerate(alt.get("options", []), 1):
                code = (f'<div class="cap">Sketch of the alternative</div><pre>{html.escape(o["code"])}</pre>'
                        if o.get("code") else "")
                gains = "".join(f"<li>{inline(x)}</li>" for x in o.get("gains", []))
                costs = "".join(f"<li>{inline(x)}</li>" for x in o.get("costs", []))
                better = (f'<p class="alt-when"><strong>Better when:</strong> {inline(o["better_when"])}</p>'
                          if o.get("better_when") else "")
                body.append(f'<div class="alt-opt"><h4>Alternative {n}.{i}: {inline(o["name"])}</h4>'
                            f'{prose(o.get("how", ""))}{code}'
                            f'<div class="alt-tradeoff"><div><h5>Compared with the commit, it gains</h5>'
                            f'<ul>{gains}</ul></div><div><h5>It costs</h5><ul>{costs}</ul></div></div>{better}</div>')
            body.append(f'<div class="why"><h4>Why the commit does it this way</h4>{prose(alt.get("why", ""))}</div></div>')
        body.append("</section>")
        toc.append('<a href="#alts">Other ways to do it</a>')

    # ---- findings
    if data.get("findings"):
        body.append('<section id="findings"><h2>Things to watch</h2><p class="hint">Problems, gaps and weak spots '
                    'noticed while reading this commit. They are observations, not part of the change.</p>')
        for fd in data["findings"]:
            sev = fd.get("severity", "note")
            link = "".join(f' <a class="xref" href="#b-{bid}">see {title_html(block_by[bid])}</a>'
                           for bid in as_list(fd.get("block")))
            body.append(f'<div class="finding sev-{slug(sev)}" id="fd-{slug(fd["title"])}"><h3>{inline(fd["title"])}'
                        f'<span class="sev">{html.escape(sev)}</span></h3>{prose(fd["detail"])}{link}</div>')
        body.append("</section>")
        toc.append('<a href="#findings">Things to watch</a>')

    # ---- verification

    tpl = TEMPLATE.read_text()
    header = (f'<p class="repo">{html.escape(commit_meta["repo"])} &middot; <code>{commit_meta["short"]}</code> '
              f'&middot; {html.escape(commit_meta["author"])} &middot; {html.escape(commit_meta["date"])}</p>'
              f'<h1>{html.escape(data.get("title") or commit_meta["subject"])}</h1>'
              f'<p class="subject">Commit message: &ldquo;{html.escape(commit_meta["subject"])}&rdquo;</p>')
    return (tpl.replace("{{TITLE}}", html.escape(data.get("title") or commit_meta["subject"]))
               .replace("{{HEADER}}", header)
               .replace("{{TOC}}", "".join(toc))
               .replace("{{BODY}}", "".join(body)))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--explain", required=True, help="explanation JSON")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    diff = parse_diff(git(args.repo, "show", "--format=", "--no-color", "--no-ext-diff", "-U3", args.commit))
    data = json.loads(Path(args.explain).read_text())
    errors, warnings = validate(diff, data)
    for w in warnings:
        print("warning:", w, file=sys.stderr)
    if errors:
        print(f"{len(errors)} problem(s); nothing rendered:", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        sys.exit(1)

    meta_raw = git(args.repo, "show", "-s", "--format=%h%x00%an%x00%ad%x00%s", "--date=short", args.commit)
    short, author, date, subject = meta_raw.strip().split("\x00")
    remote = subprocess.run(["git", "-C", args.repo, "remote", "get-url", "origin"],
                            capture_output=True, text=True).stdout.strip()
    repo_name = re.sub(r"(\.git)?$", "", remote.rstrip("/")).split(":")[-1].split("github.com/")[-1] or Path(args.repo).resolve().name
    out = render(diff, data, {"short": short, "author": author, "date": date, "subject": subject, "repo": repo_name})
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(out)
    changed = sum(r["kind"] in "+-" for f in diff.values() for r in f["rows"])
    print(f"ok: {changed} changed lines in {len(diff)} files, all covered by {len(data['blocks'])} blocks -> {args.out}")


if __name__ == "__main__":
    main()
