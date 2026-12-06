#!/usr/bin/env python3
"""Check every URL in an explanation JSON: the page loads, and its #anchor exists.

A plain HTTP fetch ignores the #fragment, so an anchor that is wrong still
"works"; this script looks for id="..." or name="..." in the page.
Exit 1 if any URL fails. Stdlib only.
"""
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urldefrag


def urls(data):
    found = set(re.findall(r"\]\((https?://[^)\s]+)\)", json.dumps(data)))
    for a in data.get("apis", []):
        found.update(r["url"] for r in a.get("refs", []) if r.get("url"))
    return sorted(found)


def fetch(page):
    req = urllib.request.Request(page, headers={"User-Agent": "Mozilla/5.0 (explain-commit ref check)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


GH_LINES = re.compile(r"^L(\d+)(?:-L(\d+))?$")


def raw_github(page):
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/blob/(.+)$", page)
    return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}" if m else None


def main():
    data = json.load(open(sys.argv[1]))
    all_urls = urls(data)
    pages = {urldefrag(u)[0] for u in all_urls}
    # GitHub draws #L10-L20 line anchors with JavaScript: check the raw file has those lines instead
    pages |= {raw_github(urldefrag(u)[0]) for u in all_urls
              if raw_github(urldefrag(u)[0]) and GH_LINES.match(urldefrag(u)[1])}
    pages = sorted(pages)

    def get(p):
        try:
            return p, fetch(p)
        except Exception as ex:  # report every failure, keep checking the rest
            return p, (None, str(ex))

    with ThreadPoolExecutor(8) as pool:
        results = dict(pool.map(get, pages))

    bad = 0
    for u in all_urls:
        page, frag = urldefrag(u)
        status, body = results[page]
        if status != 200:
            print(f"FAIL {u}: {body if status is None else status}")
            bad += 1
        elif frag and GH_LINES.match(frag) and raw_github(page):
            last = int(GH_LINES.match(frag).group(2) or GH_LINES.match(frag).group(1))
            rstatus, raw = results[raw_github(page)]
            if rstatus != 200 or raw.count("\n") + 1 < last:
                print(f"FAIL {u}: file has no line {last}")
                bad += 1
        elif frag and not re.search(rf'(id|name)=["\']?{re.escape(frag)}["\'\s>]', body):
            print(f"FAIL {u}: page loads but has no anchor #{frag}")
            bad += 1
    print(f"{len(all_urls) - bad}/{len(all_urls)} URLs ok")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
