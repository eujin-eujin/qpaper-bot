#!/usr/bin/env python3
"""
Step 3 pass A: a quick, cheap look at page 1 of every paper (Haiku), so that
  - the same exam paper uploaded many times (e.g. one state-wide quarterly paper posted by 20 districts) is read
    in full only once, but still counted for every upload,
  - answer keys, question collections and non-Maths files are spotted before the expensive full read,
  - wrong labels (district, year, medium) get fixed from the printed header.

  python3 question_bank/triage.py --medium tamil      -> question_bank/triage/<id>.json + clusters_tamil.json
"""

import argparse
import difflib
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract as X  # noqa: E402

ROOT = X.ROOT
TRIAGE = ROOT / "question_bank" / "triage"

PROMPT = """This image is page 1 of a file from a Tamil Nadu Class 10 (SSLC) Maths question-paper website. Ignore watermarks.
Return only JSON (write Tamil letters directly, never \\u escapes):
{"kind": "exam" (a real exam/test paper) | "model" (model / sample / practice paper) | "collection" (list of important or chapter questions, not one paper) | "answer_key" | "not_maths",
 "title": "exam title as printed", "district": "district in English or null", "year": number or null,
 "medium": "tamil" | "english" | "both", "total_marks": number or null,
 "first": ["the first 6 questions, short, maths as plain text"]}"""


def triage_one(r, c):
    pdf = ROOT / r["file"]
    pid = X.paper_id(pdf)
    out = TRIAGE / f"{pid}.json"
    if out.exists():
        return json.loads(out.read_text())
    images = X.render(pdf, pid, c["page_px"], c["max_pages"])
    if not images:
        raise RuntimeError("could not render")
    text, stats = X.ask(images[:1], "", c, model=c.get("triage_model") if c["provider"] == "claude_cli" else None, prompt=PROMPT)
    d = X.parse_json(text)
    d.update(file=r["file"], id=pid, pages=len(images), label={k: r.get(k) for k in ("exam", "year", "medium",
                                                                                     "district")},
             cost=stats.get("cost_usd"))
    TRIAGE.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return d


def norm(t):
    return re.sub(r"[\s\W_]+", "", (t or "").lower())


def same_paper(a, b):
    fa, fb = [norm(x) for x in a.get("first") or []], [norm(x) for x in b.get("first") or []]
    if len(fa) < 3 or len(fb) < 3:
        return False
    hits = sum(1 for x in fa[:6] if any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.85 for y in fb[:6]))
    return hits >= min(5, len(fa), len(fb))


def cluster(items):
    """Union papers that are the same printed paper. Compare only within the same exam type + year."""
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    groups = {}
    for i, d in enumerate(items):
        groups.setdefault((d["label"]["exam"], d.get("year") or d["label"]["year"]), []).append(i)
    for idx in groups.values():
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                if find(idx[x]) != find(idx[y]) and same_paper(items[idx[x]], items[idx[y]]):
                    parent[find(idx[y])] = find(idx[x])
    out = {}
    for i in range(len(items)):
        out.setdefault(find(i), []).append(items[i])
    return list(out.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--medium", choices=["tamil", "english"], required=True)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    c = X.cfg()
    inv = {f: k for f, m, p, k in json.loads((ROOT / "downloads/.cache/tamil_inventory.json").read_text())} \
        if (ROOT / "downloads/.cache/tamil_inventory.json").exists() else {}
    todo = X.papers(args.medium)
    done = []

    def one(r):
        try:
            d = triage_one(r, c)
            done.append(d)
            if len(done) % 50 == 0:
                print(f"   {len(done)}/{len(todo)} looked at", flush=True)
        except Exception as e:
            print(f"  ✗ {r['file']}: {e}", flush=True)

    with ThreadPoolExecutor(args.workers) as ex:
        list(ex.map(one, todo))
    want = {"tamil": ("tamil", "both"), "english": ("english", "both")}[args.medium]
    usable = [d for d in done if d.get("kind") in ("exam", "model", "collection") and d.get("medium") in want]
    clusters = cluster(usable)
    scan_rank = {"unicode": 0, "legacy": 1, "english-only?": 2, "scanned": 3}
    plan = []
    for g in clusters:
        g.sort(key=lambda d: (scan_rank.get(inv.get(d["file"]), 2), -d["pages"] if d["pages"] <= 20 else 99))
        plan.append({"read": g[0]["file"], "kind": g[0].get("kind"), "uploads": [d["file"] for d in g]})
    (ROOT / "question_bank" / f"clusters_{args.medium}.json").write_text(json.dumps(plan, ensure_ascii=False,
                                                                                   indent=1))
    kinds = Counter(d.get("kind") for d in done)
    print(f"looked at {len(done)}/{len(todo)} | kinds {dict(kinds)} | {args.medium} papers to read in full: "
          f"{len(plan)} (from {len(usable)} uploads) | cost ${sum(d.get('cost') or 0 for d in done):.2f}")


if __name__ == "__main__":
    sys.exit(main())
