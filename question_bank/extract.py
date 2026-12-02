#!/usr/bin/env python3
"""
Step 3a: read one question paper (PDF) -> every question as JSON (Tamil in Unicode, maths in LaTeX).

Each page is rendered to an image (downloader/bin/pdftool) and read by an AI that sees the page, because most
Tamil PDFs are scans or use old Tamil fonts (Bamini, Vanavil) whose text comes out as gibberish.

  python3 question_bank/extract.py downloads/quarterly/quarterly_2024_tamil_tenkasi.pdf       # one paper
  python3 question_bank/extract.py --plan question_bank/clusters_tamil.json --max-requests 18  # every Tamil paper

Output: question_bank/raw/<paper id>.json  (one file per paper; already-done papers are skipped, so just rerun)
AI: config.yaml -> extract.provider
  gemini_api (default): the Gemini API with the key in GEMINI_API_KEY (set in ~/.zshrc; from a script or agent,
    run it as zsh -ic '...' so the key is loaded). Normally one request per paper. A reply that is cut off,
    repeats itself or is still being written after extract.max_request_seconds is asked again as two requests
    of half the pages each. If Gemini does not start answering within extract.timeout_seconds (Google
    overloaded), the paper is left for the next run. The run stops by itself when Google says the daily limit
    is used up, or after --max-requests.
  claude_cli: `claude -p`, uses Claude limits.
  --provider / --model / --chunk-pages / --max-requests override config.yaml for one run.
"""

import argparse
import base64
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "question_bank" / "raw"
PAGES = ROOT / "downloads" / ".cache" / "pages"
PDFTOOL = ROOT / "downloader" / "bin" / "pdftool"
CHAPTERS = {1: "Relations and Functions", 2: "Numbers and Sequences", 3: "Algebra", 4: "Geometry",
            5: "Coordinate Geometry", 6: "Trigonometry", 7: "Mensuration", 8: "Statistics and Probability"}
DEFAULT_MODEL = {"gemini_api": "gemini-3.8-flash", "claude_cli": "sonnet"}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:streamGenerateContent?alt=sse"

SYSTEM = ("You transcribe Tamil Nadu SSLC (Class 10) Mathematics question papers from page images into JSON. "
          "You copy exactly what is printed. Output only JSON, no prose.")

PROMPT = """{what} (Tamil Nadu State Board, Samacheer Kalvi, new syllabus). File label: {label}. Ignore website watermarks and ads (www.Padasalai.Net, kalviimayam, phone numbers...).{part}

Transcribe EVERY question exactly as printed:
- Tamil in proper Unicode Tamil, word for word, keeping every dot (pulli). Do not translate, shorten or reword it. If a word is clearly misprinted, write the intended word and give the printed form in "unclear". If the paper prints the question in Tamil AND English, give both ("ta" and "en"); if only English, "ta": null.
- All maths in LaTeX inside $...$, e.g. $x^{{2}}-6x+9=0$, $\\angle APB=70^\\circ$ (degrees are often printed as a small 0), $\\frac{{a}}{{b}}$, $\\sqrt{{3}}$, $A\\times B$, $\\{{1,3\\}}$, $f:A\\to B$, $f\\circ g$ (printed fog), $1,2,3,\\ldots$ (printed dots), $\\mathbb{{R}}$ (the real numbers). Units such as செ.மீ stay outside $...$.
- MCQ: put the 4 choices in "o_ta"/"o_en" as a list, without the letters (அ)/(A).
- Choice questions with (அல்லது)/(OR): one entry per alternative, same "no", "alt": "a" then "b".
- Sub-parts (i), (ii)... stay inside one question's text.
- "marks": marks of that one question, from its section header (e.g. [4 × 1 = 4] -> 1).
- "type": "mcq" (1 mark), "short" (2 marks), "long" (5 or 8 marks).
- "ch": chapter number: 1 Relations and Functions, 2 Numbers and Sequences, 3 Algebra, 4 Geometry, 5 Coordinate Geometry, 6 Trigonometry, 7 Mensuration, 8 Statistics and Probability.
- "fig": if the question needs a printed figure, [page number, x0, y0, x1, y1] of the figure as fractions (0-1) of that page (the number in its "Page N:" label); else null.
- "comp": true if the paper says this question is compulsory.
- "ans": the answer, only if the paper itself prints answers / an answer key; else null.
- "unclear": in a few words, anything you were not sure of: a faint or smudged word, number or symbol, a misprint you corrected (give the printed form), a choice between two readings, a figure or table the question needs that is not printed; else null. Scanned papers usually have a few of these. Never guess silently.
- Write Tamil letters directly, never as \\u escapes.
If these pages are only an answer key, set "only_key": true and still list each question number with its "ans".

Leave out any key whose value would be null or false (saves space).
Return exactly this JSON shape:
{{"paper":{{"school":null,"district":"district in English or null","exam":"exam title as printed","year":null,"total_marks":null,"time":null,"medium":"tamil|english|both","kind":"exam|model|collection","only_key":false}},
 "q":[{{"no":"1","alt":null,"marks":1,"type":"mcq","ta":"...","en":null,"o_ta":["...","...","...","..."],"o_en":null,"ch":1,"fig":null,"comp":false,"ans":null,"unclear":null}}]}}"""


class Unfinished(RuntimeError):
    """A reply was cut off or too slow: ask for the pages again in smaller parts. .call = what the request cost."""

    def __init__(self, msg, call=None):
        super().__init__(msg)
        self.call = call or {}


class OutOfRequests(RuntimeError):
    """Google's daily limit (or --max-requests) is used up: stop the whole run."""


USED = {"requests": 0}  # Gemini requests sent in this run (all threads)
_lock = threading.Lock()


def cfg():
    c = yaml.safe_load((ROOT / "config.yaml").read_text())
    c = {"provider": "gemini_api", "model": None, "thinking": "low", "timeout_seconds": 900,
         "max_request_seconds": 1500, "max_output_tokens": 65536, "chunk_pages": 0, "max_requests": 0, "max_pages": 20, "page_px": 1568,
         **(c.get("extract") or {})}
    c["model"] = c["model"] or DEFAULT_MODEL.get(c["provider"])
    return c


def paper_id(path):
    return hashlib.sha1(Path(path).read_bytes(), usedforsecurity=False).hexdigest()[:12]


def render(pdf, pid, px, max_pages):
    out = PAGES / pid
    if not any(out.glob("p*.jpg")):
        subprocess.run([str(PDFTOOL), "render", str(pdf), str(out), str(px), "1", str(max_pages)],
                       capture_output=True, timeout=600)
    return sorted(out.glob("p*.jpg"))


def prompt_for(n, a=1, b=None, label="", last=None):
    """The prompt for pages a..b of an n-page paper. last: the question read just before page a."""
    b = b or n
    if (a, b) == (1, n):
        return PROMPT.format(what=f"These {n} images are the pages of one Class 10 Maths question paper",
                             label=label, part="")
    span = f"page {a}" if a == b else f"pages {a}-{b}"
    part = f"\n\nThis is only part of the paper. Transcribe only the questions that START on {span}."
    if b < n:
        part += f" The last image (page {b + 1}) is there only to finish a question that runs over from page {b}."
    if a > 1:
        part += f" If page {a} begins with the end of a question from page {a - 1}, leave that part out."
    if last:
        alt = f" ({last['alt']})" if last.get("alt") else ""
        worth = f" worth {last['marks']} mark(s)" if last.get("marks") else ""
        part += (f" The pages before ended with question {last.get('no')}{alt}{worth}; later questions have the"
                 " same marks until a new section header is printed.")
    return PROMPT.format(what=f"These images are from a {n}-page Class 10 Maths question paper", label=label,
                         part=part)


def ask_claude(images, label, model, prompt=None, names=None):
    names = names or [f"Page {i}" for i in range(1, len(images) + 1)]
    content = [{"type": "text", "text": prompt or prompt_for(len(images), label=label)}]
    for name, img in zip(names, images):
        content.append({"type": "text", "text": f"{name}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(img.read_bytes()).decode()}})
    msg = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
    # --strict-mcp-config/--safe-mode: don't load your claude.ai connectors (their tool list is ~350k tokens per call)
    # --no-session-persistence: don't keep a 2 MB transcript of every paper in ~/.claude
    cmd = ["claude", "-p", "--model", model, "--tools", "", "--system-prompt", SYSTEM,
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--safe-mode", "--no-session-persistence",
           "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    r = subprocess.run(cmd, input=msg + "\n", capture_output=True, text=True, timeout=1800)
    result = None
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "result":
            result = ev
    if not result or result.get("is_error"):
        raise RuntimeError((result or {}).get("result") or r.stderr[-500:] or "no result from claude")
    return result["result"], {"cost_usd": result.get("total_cost_usd"), "usage": result.get("usage"),
                              "seconds": round(result.get("duration_ms", 0) / 1000)}


def take_request(c):
    with _lock:
        if c.get("max_requests") and USED["requests"] >= c["max_requests"]:
            raise OutOfRequests(f"--max-requests {c['max_requests']} reached")
        USED["requests"] += 1


class Busy(RuntimeError):
    """Google's servers are overloaded: wait and send the same request again."""


def read_stream(r, t0, c):
    """Collect a streamed Gemini reply. Gives up (Unfinished) when nothing new arrives for timeout_seconds, when it
    runs past max_request_seconds, or when the text starts repeating itself (a model stuck in a loop)."""
    chunks, finish, use, first, said, checked = [], None, {}, None, t0, 0

    def stats():
        return {"seconds": round(time.time() - t0), "first_text_after": round(first - t0) if first else None,
                "chars": sum(map(len, chunks)), "finish": finish, "tokens_in": use.get("promptTokenCount"),
                "tokens_out": use.get("candidatesTokenCount"), "tokens_thinking": use.get("thoughtsTokenCount")}

    try:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            if ev.get("error"):
                raise Busy(f"Gemini error mid-reply: {str(ev['error'].get('message'))[:200]}")
            cand = (ev.get("candidates") or [{}])[0]
            for p in (cand.get("content") or {}).get("parts") or []:
                if p.get("text") and not p.get("thought"):
                    chunks.append(p["text"])
                    first = first or time.time()
            finish = cand.get("finishReason") or finish
            use = ev.get("usageMetadata") or use
            n = sum(map(len, chunks))
            if n - checked > 2000:
                checked, t = n, "".join(chunks)
                if t.count(t[-400:]) >= 8:
                    raise Unfinished("the reply started repeating itself", stats())
            if time.time() - t0 > c["max_request_seconds"]:
                raise Unfinished(f"still writing after {c['max_request_seconds']}s", stats())
            if time.time() - said > 120:
                said = time.time()
                print(f"    ... {n} characters after {round(said - t0)}s", flush=True)
    except TimeoutError:
        if first is None:  # never started: Google is overloaded; smaller parts would not help
            raise RuntimeError(f"Gemini did not start answering within {c['timeout_seconds']}s; left for the next run")
        raise Unfinished(f"Gemini stopped sending for {c['timeout_seconds']}s", stats())
    text = "".join(chunks)
    if finish in (None, "MAX_TOKENS", "RECITATION", "OTHER"):
        raise Unfinished(f"reply cut off ({finish or 'the stream ended early'})", stats())
    if not text.strip():
        raise RuntimeError(f"Gemini gave no text (finish {finish})")
    return text, stats()


def ask_gemini(images, c, model, prompt, names):
    """One Gemini API request, streamed: no tools (the Gemini CLI hung when the model reached for one), a JSON-only
    reply, and limits on silence and length. Waits and retries when Google is busy or the per-minute limit is hit."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set (it is in ~/.zshrc: run through zsh -ic '...')")
    parts = [{"text": prompt}]
    for name, img in zip(names, images):
        parts += [{"text": f"{name}:"},
                  {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(img.read_bytes()).decode()}}]
    gen = {"responseMimeType": "application/json", "maxOutputTokens": c["max_output_tokens"]}
    if c.get("thinking"):  # Gemini 3+ takes a level; Gemini 2.5 a token budget
        gen["thinkingConfig"] = ({"thinkingBudget": 2048} if model.startswith("gemini-2")
                                 else {"thinkingLevel": c["thinking"]})
    body = json.dumps({"systemInstruction": {"parts": [{"text": SYSTEM}]},
                       "contents": [{"role": "user", "parts": parts}], "generationConfig": gen}).encode()
    for attempt in range(4):
        take_request(c)
        t0 = time.time()
        req = urllib.request.Request(GEMINI_URL.format(model), body,
                                     {"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=c["timeout_seconds"]) as r:
                text, call = read_stream(r, t0, c)
            return text, {**call, "attempts": attempt + 1}
        except Unfinished as e:
            e.call["attempts"] = attempt + 1
            raise
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode()).get("error") or {}
            except ValueError:
                err = {}
            details = err.get("details") or []
            if e.code == 429:
                quota = [v for d in details for v in d.get("violations") or []]
                what = ", ".join(f"{v.get('quotaId')} = {v.get('quotaValue')}" for v in quota) or err.get("message", "")
                wait = next((d["retryDelay"] for d in details if d.get("retryDelay")), "60s")
                if attempt == 3 or any("PerDay" in (v.get("quotaId") or "") for v in quota):
                    raise OutOfRequests(f"Gemini limit reached ({what[:300]})")
                print(f"    Gemini per-minute limit ({what[:200]}); waiting {wait}", flush=True)
                time.sleep(float(re.sub(r"[^0-9.]", "", wait) or 60) + 2)
                continue
            if e.code not in (500, 502, 503):  # 504 = Google's own deadline passed: don't wait for it again
                raise RuntimeError(f"Gemini HTTP {e.code}: {(err.get('message') or str(e.reason))[:400]}")
            why = f"Gemini busy (HTTP {e.code})"
        except Busy as e:
            why = str(e)
        except (TimeoutError, urllib.error.URLError) as e:
            if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
                raise RuntimeError(f"Gemini did not start answering within {c['timeout_seconds']}s "
                                   "(Google overloaded?); left for the next run")
            raise RuntimeError(f"cannot reach Gemini: {e}")
        if attempt == 3:
            raise RuntimeError(f"{why}; gave up after 4 tries")
        print(f"    {why}; trying again in {20 * (attempt + 1)}s", flush=True)
        time.sleep(20 * (attempt + 1))


def ask(images, label, c, model=None, prompt=None, names=None):
    """Send page images to whichever AI config.yaml (extract.provider) picks. names: the label before each image."""
    model = model or c.get("model") or DEFAULT_MODEL.get(c["provider"])
    prompt = prompt or prompt_for(len(images), label=label)
    names = names or [f"Page {i}" for i in range(1, len(images) + 1)]
    if c["provider"] == "claude_cli":
        return ask_claude(images, label, model, prompt, names)
    if c["provider"] == "gemini_api":
        return ask_gemini(images, c, model, prompt, names)
    raise ValueError(f"unknown extract.provider {c['provider']!r}")


def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in reply")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        # LaTeX backslashes left unescaped (\{, \angle ...): double every backslash that isn't a JSON escape
        def fix(g):
            c = g.group(1)
            ok = c in ('\\', '"', '/') or c.startswith('u') or (c in 'bfnrt' and not g.group(2))
            return '\\' + c if ok else '\\\\' + c
        fixed = re.sub(r'\\(u[0-9a-fA-F]{4}|[\s\S])((?<=[bfnrt])[a-zA-Z])?', lambda g: fix(g) + (g.group(2) or ''),
                       m.group(0))
        return json.loads(fixed)


def same_question(a, b):
    return (str(a.get("no")), a.get("alt")) == (str(b.get("no")), b.get("alt"))


def read_paper(images, label, c, bad=None, cache=None):
    """Read the pages, normally in one request. Pages whose reply is cut off or too slow are asked again in two
    halves. Each part transcribes only the questions that START on its pages and also sees the next page, so a
    question running over a page break is read whole, once; the marks of the part before are passed on.
    Each finished part is kept in `cache`, so a run stopped by the daily limit never asks for it again."""
    n = len(images)
    size = c.get("chunk_pages") or n
    todo = [(a, min(a + size - 1, n)) for a in range(1, n + 1, size)]
    paper, qs, calls = None, [], []
    while todo:
        a, b = todo.pop(0)
        names = [f"Page {i}" for i in range(a, b + 1)]
        if b < n and (a, b) != (1, n):
            names.append(f"Page {b + 1} (only to finish a question that runs over from page {b})")
        kept = Path(cache) / f"{a}-{b}.json" if cache else None
        if kept and kept.exists():
            saved = json.loads(kept.read_text())
            text, call = saved["text"], {**saved["call"], "reused": True}
        else:
            try:
                text, call = ask(images[a - 1:a - 1 + len(names)], label, c, names=names,
                                 prompt=prompt_for(n, a, b, label, qs[-1] if qs else None))
            except Unfinished as e:
                calls.append({"pages": f"{a}-{b}", **e.call, "error": str(e)})
                if a == b:
                    raise
                print(f"    pages {a}-{b}: {e}; asking again in two halves", flush=True)
                m = (a + b) // 2
                todo[:0] = [(a, m), (m + 1, b)]
                continue
            if kept:
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_text(json.dumps({"text": text, "call": call}, ensure_ascii=False))
        calls.append({"pages": f"{a}-{b}", **call})
        try:
            data = parse_json(text)
        except ValueError as e:
            if bad:
                Path(bad).write_text(text)
            raise RuntimeError(f"reply was not valid JSON ({e})" + (f"; saved {Path(bad).name}" if bad else ""))
        part = data.get("q") or []
        if qs and part and same_question(qs[-1], part[0]):  # read at the end of one part and the start of the next
            if len(json.dumps(part[0], ensure_ascii=False)) > len(json.dumps(qs[-1], ensure_ascii=False)):
                qs[-1] = part[0]
            part = part[1:]
        paper = paper or data.get("paper")
        qs += part
    return {"paper": paper or {}, "q": qs}, calls


def extract(pdf, meta, c):
    """Returns (data, True) for a newly read paper, (data, False) if it was read before."""
    pdf = Path(pdf)
    pid = paper_id(pdf)
    out = RAW / f"{pid}.json"
    if out.exists():
        return json.loads(out.read_text()), False
    images = render(pdf, pid, c["page_px"], c["max_pages"])[: c["max_pages"]]
    if not images:
        raise RuntimeError("could not render pages")
    label = f"{meta.get('exam')} {meta.get('year')} {meta.get('medium')} medium {meta.get('district')}"
    RAW.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cache = RAW / ".parts" / pid
    data, calls = read_paper(images, label, c, bad=RAW / f"{pid}.bad.txt", cache=cache)
    data["source"] = {"file": str(pdf.relative_to(ROOT)), "id": pid, "pages": len(images), **meta}
    data["stats"] = {"provider": c["provider"], "model": c.get("model"),
                     "requests": sum(x.get("attempts", 1) for x in calls if not x.get("reused")),
                     "cost_usd": sum(x.get("cost_usd") or 0 for x in calls), "wall_seconds": round(time.time() - t0),
                     "calls": calls}
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    shutil.rmtree(cache, ignore_errors=True)
    return data, True


def papers(medium):
    rows = csv.DictReader((ROOT / "downloads" / "index.csv").open(encoding="utf-8"))
    mediums = {"tamil": ("tamil", "both", "unknown"), "english": ("english", "both", "unknown")}[medium]
    return [r for r in rows if r["medium"] in mediums and r["answer_key_only"] != "True"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf", nargs="*")
    ap.add_argument("--medium", choices=["tamil", "english"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--provider", choices=["gemini_api", "claude_cli"])
    ap.add_argument("--model")
    ap.add_argument("--chunk-pages", type=int, help="pages per request (default: the whole paper in one request)")
    ap.add_argument("--max-requests", type=int, help="stop after this many Gemini requests (e.g. the daily limit)")
    ap.add_argument("--out", help="write results here instead of question_bank/raw (for comparing AIs)")
    ap.add_argument("--plan", help="question_bank/clusters_<medium>.json: read one upload per distinct paper")
    args = ap.parse_args()
    c = cfg()
    global RAW
    if args.provider and args.provider != c["provider"]:
        c["provider"], c["model"] = args.provider, DEFAULT_MODEL[args.provider]
    for k in ("model", "chunk_pages", "max_requests"):
        if getattr(args, k):
            c[k] = getattr(args, k)
    if args.out:
        RAW = Path(args.out).resolve()
    index = {r["file"]: r for r in csv.DictReader((ROOT / "downloads" / "index.csv").open(encoding="utf-8"))}
    todo = [index.get(str(Path(p).resolve().relative_to(ROOT)), {"file": p}) for p in args.pdf]
    if args.plan:
        order = {"exam": 0, "model": 1, "collection": 2}  # real exam papers first
        groups = sorted(json.loads(Path(args.plan).read_text()), key=lambda g: order.get(g.get("kind"), 3))
        todo += [index.get(g["read"], {"file": g["read"]}) for g in groups]
    elif args.medium:
        todo += papers(args.medium)
    if args.limit:
        todo = todo[: args.limit]
    done = cost = 0
    stop = threading.Event()

    def one(r):
        nonlocal done, cost
        if stop.is_set():
            return
        meta = {k: r.get(k) for k in ("exam", "year", "medium", "district", "site", "source_url")}
        try:
            d, new = extract(ROOT / r["file"], meta, c)
            st = d.get("stats") or {}
            done += 1
            cost += (st.get("cost_usd") or 0) if new else 0
            how = f"{st.get('requests', 1)} request(s), {st.get('wall_seconds')}s" if new else "read before"
            print(f"  ✓ {r['file']}: {len(d.get('q', []))} questions, {how} [{done}/{len(todo)}]", flush=True)
        except OutOfRequests as e:
            if not stop.is_set():
                stop.set()
                print(f"  ■ stopping: {e}. Papers not read yet are left for the next run.", flush=True)
        except Exception as e:
            print(f"  ✗ {r['file']}: {e}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(one, todo))
    print(f"done {done}/{len(todo)} papers | Gemini requests this run: {USED['requests']}"
          + (f" | Claude cost (API-equivalent): ${cost:.2f}" if cost else ""))


if __name__ == "__main__":
    sys.exit(main())
