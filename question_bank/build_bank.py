#!/usr/bin/env python3
"""
Step 3 pass D: merge every paper's questions into question_bank/questions.json, and anything that may have been
read wrongly into question_bank/review.json.

  python3 question_bank/build_bank.py --medium tamil

Each question: id, text (exact, maths in LaTeX), medium, marks, type (MCQ/short/long/creative), options,
chapter (no + English + Tamil name), exercise (if it is a textbook exercise question), sources (exam, year,
district of every paper it appeared in), times_appeared (distinct papers), answer, pair (same question in the
other medium), figure (page image + box), review (why it needs a human look, or null).
"""

import argparse
import difflib
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QB = ROOT / "question_bank"
CHAPTERS = {1: ("Relations and Functions", "உறவுகளும் சார்புகளும்"),
            2: ("Numbers and Sequences", "எண்களும் தொடர்வரிசைகளும்"),
            3: ("Algebra", "இயற்கணிதம்"),
            4: ("Geometry", "வடிவியல்"),
            5: ("Coordinate Geometry", "ஆயத்தொலை வடிவியல்"),
            6: ("Trigonometry", "முக்கோணவியல்"),
            7: ("Mensuration", "அளவியல்"),
            8: ("Statistics and Probability", "புள்ளியியலும் நிகழ்தகவும்")}
SUSPECT = re.compile(r"\\u0b|�|□|[£¤¥§©®±µ¶¸º¼½¾÷À-ÖØ-öø-ÿ]")
DISTRICT_SLUG = {"kancheepuram": "kanchipuram", "tuticorin": "thoothukudi", "trichy": "tiruchirappalli",
                 "thiruvallur": "tiruvallur", "villupuram": "viluppuram", "the nilgiris": "nilgiris",
                 "tirupattur": "tirupathur", "kanniyakumari": "kanyakumari", "thirunelveli": "tirunelveli"}


def norm(t):
    t = re.sub(r"\\(left|right|,|;|!|quad|qquad|displaystyle|text|mathrm)", "", t or "")
    return re.sub(r"[\s$\\{}()\[\].,:;!?'\"“”‘’–—_|]+", "", t.lower())


def shingles(t, k=4):
    return {t[i:i + k] for i in range(max(len(t) - k + 1, 1))}


def slug(d):
    d = (d or "").strip().lower()
    return DISTRICT_SLUG.get(d, d) or None


class Bank:
    def __init__(self):
        self.items, self.index = [], defaultdict(set)

    def find(self, key, medium, marks):
        sh = shingles(key)
        votes = Counter()
        for s in sh:
            for i in self.index.get(s, ()):
                votes[i] += 1
        best, best_r = None, 0
        for i, v in votes.most_common(8):
            it = self.items[i]
            if it["medium"] != medium or it["marks"] != marks or v < 0.5 * len(sh):
                continue
            r = difflib.SequenceMatcher(None, key, it["_key"]).ratio()
            if r > best_r:
                best, best_r = i, r
        return best if best_r >= 0.9 else None

    def add(self, medium, q, text, opts, source, fig):
        key = norm(text + "|" + "|".join(opts or []))
        if not key:
            return None
        i = self.find(key, medium, q.get("marks"))
        if i is None:
            i = len(self.items)
            prefix = "ta" if medium == "tamil" else "en"
            self.items.append({"id": f"{prefix}-{hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:8]}", "medium": medium,
                               "text": text, "options": opts, "marks": q.get("marks"), "type": None,
                               "chapter": None, "exercise": None, "sources": [], "times_appeared": 0,
                               "answer": None, "pair": None, "figure": fig, "review": None,
                               "_key": key, "_ch": Counter(), "_unclear": []})
            for s in shingles(key):
                self.index[s].add(i)
        it = self.items[i]
        it["sources"].append(source)
        if q.get("ch"):
            it["_ch"][q["ch"]] += 1
        if q.get("ans") and not it["answer"]:
            it["answer"] = q["ans"]
        if q.get("unclear"):
            u = q["unclear"]
            it["_unclear"].append("; ".join(map(str, u)) if isinstance(u, list) else str(u))
        if fig and not it["figure"]:
            it["figure"] = fig
        return i


def load_papers(medium):
    plan = json.loads((QB / f"clusters_{medium}.json").read_text())
    tri = {d["file"]: d for d in (json.loads(f.read_text()) for f in (QB / "triage").glob("*.json"))}
    raw = {}
    for f in (QB / "raw").glob("*.json"):
        d = json.loads(f.read_text())
        raw[d["source"]["file"]] = d
    papers = []
    for g in plan:
        d = raw.get(g["read"])
        if not d:
            continue
        t = tri.get(g["read"], {})
        lab = d["source"]
        papers.append({"id": d["source"]["id"], "file": g["read"], "uploads": g["uploads"],
                       "kind": d["paper"].get("kind") or t.get("kind") or "exam",
                       "exam": lab.get("exam"), "year": t.get("year") or lab.get("year"),
                       "district": slug(d["paper"].get("district") or t.get("district")) or lab.get("district"),
                       "title": d["paper"].get("exam") or t.get("title"), "data": d})
    return papers


def match_textbook(bank, medium):
    f = ROOT / "textbook" / f"exercises_{medium}.json"
    if not f.exists():
        return 0
    book = json.loads(f.read_text())
    tb = Bank()
    for q in book:
        key = norm((q.get("text") or "") + "|" + "|".join(q.get("opts") or []))
        if key:
            tb.items.append({"_key": key, "medium": medium, "marks": None, "ref": q})
            for s in shingles(key):
                tb.index[s].add(len(tb.items) - 1)
    hits = 0
    for it in bank.items:
        if it["medium"] != medium:
            continue
        key = it["_key"]
        sh = shingles(key)
        votes = Counter(i for s in sh for i in tb.index.get(s, ()))
        best, best_r = None, 0
        for i, v in votes.most_common(8):
            r = difflib.SequenceMatcher(None, key, tb.items[i]["_key"]).ratio()
            if r > best_r:
                best, best_r = i, r
        if best is not None and best_r >= 0.8:
            ref = tb.items[best]["ref"]
            it["exercise"] = {"exercise": ref.get("ex"), "question": ref.get("no"), "page": ref.get("page"),
                              "match": round(best_r, 2)}
            hits += 1
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--medium", choices=["tamil", "english"], required=True)
    args = ap.parse_args()
    papers = load_papers(args.medium)
    bank = Bank()
    for p in papers:
        d = p["data"]
        for q in d.get("q", []):
            src = {"paper": p["id"], "exam": p["exam"], "year": p["year"], "district": p["district"], "kind": p["kind"],
                   "qno": q.get("no"), "alt": q.get("alt"), "file": p["file"], "uploads": len(p["uploads"])}
            fig = None
            if q.get("fig") and isinstance(q["fig"], list) and len(q["fig"]) == 5:
                fig = {"image": f"downloads/.cache/pages/{p['id']}/p{int(q['fig'][0]):03d}.jpg", "box": q["fig"][1:]}
            ids = {}
            for medium, tk, ok in (("tamil", "ta", "o_ta"), ("english", "en", "o_en")):
                if q.get(tk):
                    ids[medium] = bank.add(medium, q, q[tk], q.get(ok), src, fig)
            if ids.get("tamil") is not None and ids.get("english") is not None:
                a, b = bank.items[ids["tamil"]], bank.items[ids["english"]]
                a["pair"], b["pair"] = a["pair"] or b["id"], b["pair"] or a["id"]
    hits = match_textbook(bank, args.medium)
    review = []
    for it in bank.items:
        ch = it["_ch"].most_common(1)[0][0] if it["_ch"] else None
        it["chapter"] = {"no": ch, "name": CHAPTERS[ch][0], "name_ta": CHAPTERS[ch][1]} if ch in CHAPTERS else None
        it["times_appeared"] = len({s["paper"] for s in it["sources"] if s["kind"] in ("exam", "model")})
        it["uploads"] = sum(s["uploads"] for s in it["sources"])
        m = it["marks"]
        it["type"] = ("MCQ" if m == 1 else "short" if m == 2 else "long" if m in (5, 8) else None)
        if it["type"] in ("short", "long") and not it["exercise"]:
            it["type"] = "creative"  # not found among the textbook exercises
        why = []
        if it["_unclear"]:
            why.append("read as unclear: " + "; ".join(sorted(set(it["_unclear"])))[:200])
        if SUSPECT.search(it["text"] + " ".join(it["options"] or [])):
            why.append("strange characters (broken Tamil font?)")
        if it["text"].count("$") % 2:
            why.append("maths not closed ($)")
        if m == 1 and len(it["options"] or []) != 4:
            why.append(f"MCQ with {len(it['options'] or [])} options")
        if m not in (1, 2, 5, 8):
            why.append(f"marks = {m}")
        if not it["chapter"]:
            why.append("no chapter")
        it["review"] = "; ".join(why) or None
        if it["review"]:
            review.append({"id": it["id"], "why": it["review"], "text": it["text"], "options": it["options"],
                           "seen_in": [f'{s["exam"]} {s["year"]} {s["district"]} Q{s["qno"]}' for s in it["sources"]][:5]})
    out = [{k: v for k, v in it.items() if not k.startswith("_")} for it in bank.items]
    out.sort(key=lambda x: (x["medium"], (x["chapter"] or {}).get("no") or 9, x["marks"] or 0, -x["times_appeared"]))
    target = QB / "questions.json"
    keep = []
    if target.exists():  # keep the other medium's questions when rebuilding one medium
        keep = [x for x in json.loads(target.read_text()) if x["medium"] != args.medium and not any(
            s.get("file") in {p["file"] for p in papers} for s in x["sources"])]
    target.write_text(json.dumps(keep + out, ensure_ascii=False, indent=1))
    (QB / f"review_{args.medium}.json").write_text(json.dumps(review, ensure_ascii=False, indent=1))
    (QB / f"papers_{args.medium}.json").write_text(json.dumps(
        [{k: v for k, v in p.items() if k != "data"} for p in papers], ensure_ascii=False, indent=1))
    by = Counter((x["medium"], x["marks"]) for x in out)
    print(f"{len(papers)} papers -> {len(out)} distinct questions {dict(by)} | in textbook exercises: {hits} | "
          f"repeated (2+ papers): {sum(1 for x in out if x['times_appeared'] >= 2)} | to review: {len(review)}")


if __name__ == "__main__":
    sys.exit(main())
