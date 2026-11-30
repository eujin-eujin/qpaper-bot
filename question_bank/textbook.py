#!/usr/bin/env python3
"""
Step 3 pass C: read the textbook's exercises (பயிற்சி 1.1, 1.2 ... and each unit's MCQs / unit exercise) into
textbook/exercises_<medium>.json, so paper questions can be matched to "Exercise 1.2, Q5" and anything not in the
book can be marked "creative".

  python3 question_bank/textbook.py --medium tamil
"""

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract as X  # noqa: E402

ROOT = X.ROOT
BOOKS = {"tamil": ROOT / "textbook" / "maths10_tamil_2025.pdf", "english": ROOT / "textbook" / "maths10_english.pdf"}
HEAD = {"tamil": r"(பயிற்சி|அலகுப்\s*பயிற்சி)\s*(\d+(\.\d+)?)", "english": r"(Exercise|Unit\s*Exercise)\s*(\d+(\.\d+)?)"}

PROMPT = """This image is page {page} of the Tamil Nadu Class 10 Maths textbook ({medium} medium).
Exercise headings seen in the book so far, in order: {seen}. If this page starts in the middle of an exercise, it is the last one listed.
Transcribe every EXERCISE question on this page (numbered questions under "பயிற்சி N.N" / "Exercise N.N", the multiple-choice
questions of an exercise, and "அலகுப் பயிற்சி" / "Unit Exercise"). Skip worked examples (எடுத்துக்காட்டு / Example), theory,
"activity"/"think" boxes and answers.
Exact words; maths in LaTeX inside $...$; Tamil letters written directly (no \\u escapes). Sub-parts stay in one question.
Return only JSON: {{"q":[{{"ex":"1.2","no":"5","text":"...","opts":null}}]}}   (opts = list of 4 choices for MCQs). If there are none, {{"q":[]}}."""


def pages_to_read(book, medium):
    pages = json.loads(subprocess.run([str(X.PDFTOOL), "text", str(book)], capture_output=True).stdout)
    heads = {}
    for i, t in enumerate(pages, 1):
        found = [m.group(2) for m in re.finditer(HEAD[medium], t)]
        if found:
            heads[i] = found
    want = set()
    for p in heads:
        want.update({p, p + 1, p + 2})
    return sorted(x for x in want if x <= len(pages)), heads


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--medium", choices=["tamil", "english"], required=True)
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    c = X.cfg()
    book = BOOKS[args.medium]
    want, heads = pages_to_read(book, args.medium)
    out_dir = ROOT / "textbook" / f"pages_{args.medium}"
    out_dir.mkdir(parents=True, exist_ok=True)
    img_dir = ROOT / "downloads" / ".cache" / "pages" / f"book_{args.medium}"
    if not any(img_dir.glob("p*.jpg")):
        subprocess.run([str(X.PDFTOOL), "render", str(book), str(img_dir), str(c["page_px"])], capture_output=True,
                       timeout=3600)
    cost = []

    def one(p):
        f = out_dir / f"p{p:03d}.json"
        if f.exists():
            return
        seen = [h for q in sorted(heads) if q <= p for h in heads[q]][-6:]
        try:
            text, st = X.ask([img_dir / f"p{p:03d}.jpg"], "", c,
                             prompt=PROMPT.format(page=p, medium=args.medium, seen=", ".join(seen) or "none"))
            d = X.parse_json(text)
            d["page"], d["cost"] = p, st.get("cost_usd")
            f.write_text(json.dumps(d, ensure_ascii=False, indent=1))
            cost.append(st.get("cost_usd") or 0)
        except Exception as e:
            print(f"  ✗ page {p}: {e}", flush=True)

    with ThreadPoolExecutor(args.workers) as ex:
        list(ex.map(one, want))
    allq = []
    for f in sorted(out_dir.glob("p*.json")):
        d = json.loads(f.read_text())
        for q in d.get("q", []):
            allq.append({**q, "page": d["page"]})
    # one entry per (exercise, number): a question split over two pages keeps its first copy
    seen, uniq = set(), []
    for q in allq:
        k = (q.get("ex"), q.get("no"))
        if k not in seen:
            seen.add(k)
            uniq.append(q)
    (ROOT / "textbook" / f"exercises_{args.medium}.json").write_text(json.dumps(uniq, ensure_ascii=False, indent=1))
    exs = sorted({q["ex"] for q in uniq if q.get("ex")}, key=lambda e: [int(x) for x in re.findall(r"\d+", e)])
    print(f"textbook ({args.medium}): {len(want)} pages read, {len(uniq)} exercise questions in {len(exs)} exercises "
          f"| this run ${sum(cost):.2f}\n  exercises: {' '.join(exs)}")


if __name__ == "__main__":
    sys.exit(main())
