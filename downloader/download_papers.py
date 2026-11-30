#!/usr/bin/env python3
"""
qpaper-bot downloader: Class 10 Maths question papers, Samacheer Kalvi, 2019-20 syllabus onwards.

  python3 -u downloader/download_papers.py                 # every enabled site in config.yaml
  python3 -u downloader/download_papers.py --site padasalai --max-posts 20 --dry-run
  python3 -u downloader/download_papers.py --relabel       # re-check labels of saved files with the latest rules
  python3 -u downloader/download_papers.py --import-inbox  # file PDFs you downloaded by hand into downloads/inbox/
  python3 -u downloader/download_papers.py --report        # only rewrite index.csv, coverage.txt, manual_links.csv

Saved as downloads/<exam>/<exam>_<year>_<medium>_<district>[_key].pdf
  log.jsonl         every attempt (ok / duplicate / failed / ...)
  index.csv         every saved file with its labels and source
  coverage.txt      how many papers per exam, year and medium
  manual_links.csv  links a person has to download by hand
"""

import argparse
import bisect
import csv
import hashlib
import html
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.robotparser as robotparser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
DL = ROOT / "downloads"
CACHE = DL / ".cache"
INBOX = DL / "inbox"
EXCLUDED = DL / "excluded"
LOG = DL / "log.jsonl"
PDFTOOL = ROOT / "downloader" / "bin" / "pdftool"
PDFTOOL_SRC = ROOT / "downloader" / "pdftool.swift"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124 Safari/537.36")
FOLDERS = ("public", "quarterly", "midterm1", "midterm2", "midterm3", "halfyearly", "revision", "blueprints",
           "unittest")
FIRST_HALF = {"quarterly", "midterm1", "midterm2", "halfyearly", "unittest"}  # Jun-Dec part of the school year
MIN_YEAR = {"public": 2020, "revision": 2020, "midterm3": 2020}  # March 2019 public exam was the old syllabus
DONE = {"ok", "duplicate", "not_pdf", "old_syllabus", "wrong_subject", "private", "gone", "folder_done"}
TRIES = 3  # attempts per request, and runs before a failing link is given up
NOW_YEAR = datetime.now().year

DISTRICTS = {
    "ariyalur": ["ariyalur", "அரியலூர்"],
    "chengalpattu": ["chengalpattu", "chengalpet", "செங்கல்பட்டு"],
    "chennai": ["chennai", "சென்னை"],
    "coimbatore": ["coimbatore", "kovai", "கோயம்புத்தூர்", "கோவை"],
    "cuddalore": ["cuddalore", "கடலூர்"],
    "dharmapuri": ["dharmapuri", "tharmapuri", "தர்மபுரி", "தருமபுரி"],
    "dindigul": ["dindigul", "திண்டுக்கல்"],
    "erode": ["erode", "ஈரோடு"],
    "kallakurichi": ["kallakurichi", "kallakkurichi", "கள்ளக்குறிச்சி"],
    "kanchipuram": ["kanchipuram", "kancheepuram", "kanchi", "காஞ்சிபுரம்"],
    "kanyakumari": ["kanyakumari", "kanniyakumari", "கன்னியாகுமரி"],
    "karur": ["karur", "கரூர்"],
    "krishnagiri": ["krishnagiri", "கிருஷ்ணகிரி"],
    "madurai": ["madurai", "மதுரை"],
    "mayiladuthurai": ["mayiladuthurai", "mayiladudurai", "மயிலாடுதுறை"],
    "nagapattinam": ["nagapattinam", "nagai", "நாகப்பட்டினம்"],
    "namakkal": ["namakkal", "நாமக்கல்"],
    "nilgiris": ["nilgiris", "nilgiri", "நீலகிரி"],
    "perambalur": ["perambalur", "பெரம்பலூர்"],
    "pudukkottai": ["pudukkottai", "pudukottai", "புதுக்கோட்டை"],
    "ramanathapuram": ["ramanathapuram", "ramnad", "இராமநாதபுரம்", "ராமநாதபுரம்"],
    "ranipet": ["ranipet", "ranipettai", "இராணிப்பேட்டை", "ராணிப்பேட்டை"],
    "salem": ["salem", "சேலம்"],
    "sivaganga": ["sivaganga", "sivagangai", "சிவகங்கை"],
    "tenkasi": ["tenkasi", "thenkasi", "தென்காசி"],
    "thanjavur": ["thanjavur", "tanjore", "தஞ்சாவூர்", "தஞ்சை"],
    "theni": ["theni", "தேனி"],
    "thoothukudi": ["thoothukudi", "thoothukkudi", "tuticorin", "தூத்துக்குடி"],
    "tiruchirappalli": ["tiruchirappalli", "tiruchirapalli", "trichy", "tiruchy", "திருச்சிராப்பள்ளி", "திருச்சி"],
    "tirunelveli": ["tirunelveli", "thirunelveli", "nellai", "திருநெல்வேலி", "நெல்லை"],
    "tirupathur": ["tirupathur", "tirupattur", "thirupathur", "திருப்பத்தூர்"],
    "tiruppur": ["tiruppur", "tirupur", "thiruppur", "திருப்பூர்"],
    "tiruvallur": ["tiruvallur", "thiruvallur", "திருவள்ளூர்"],
    "tiruvannamalai": ["tiruvannamalai", "thiruvannamalai", "திருவண்ணாமலை"],
    "tiruvarur": ["tiruvarur", "thiruvarur", "திருவாரூர்"],
    "vellore": ["vellore", "வேலூர்"],
    "viluppuram": ["viluppuram", "villupuram", "விழுப்புரம்"],
    "virudhunagar": ["virudhunagar", "virudunagar", "விருதுநகர்"],
}
DISTRICT_RX = sorted(
    ((d, re.compile(rf"(?<![a-z]){a}(?![a-z])" if a.isascii() else re.escape(a)))
     for d, names in DISTRICTS.items() for a in names),
    key=lambda x: -len(x[1].pattern))

S = r"[\s_.-]*"  # separator inside names: space, _, ., -
EXAM_RX = [  # order matters: first match wins
    ("unittest", rf"weekly{S}test|unit{S}test|slip{S}test|monthly{S}test|chapter{S}(wise{S})?test|அலகுத்{S}தேர்வு"),
    ("blueprints", rf"blue{S}print|model{S}(question|qp|paper|quarterly|half|mid|public|revision|exam|test)|"
                   rf"sample{S}(question|paper|qp)|pre{S}(quarterly|half)|மாதிரி{S}வினா"),
    ("halfyearly", rf"half{S}yearly|அரையாண்டு"),
    ("quarterly", r"quarterly|காலாண்டு"),
    ("revision", rf"revision|pre{S}public|preparatory|திருப்புதல்"),
    ("midterm", rf"mid{S}term|mid{S}test|(first|second|third|1st|2nd|3rd){S}mid|இடைப்பருவ"),
    ("public", rf"(?<![a-z])public|board{S}exam|supplementary|sslc{S}(exam|march|april|may|june|sep)|"
               rf"(march|april|may){S}(exam|20\d\d)|பொதுத்{S}தேர்வு"),
]
TENTH = re.compile(rf"(?<![0-9])10{S}(th|std|standard)|sslc|(?<![a-z])x{S}(std|standard)|class{S}10|பத்தாம்", re.I)
OTHER_STD = re.compile(rf"(?<![0-9])(6|7|8|9|11|12){S}(th|std|standard)|plus{S}(one|two)|\+\s*[12](?![0-9])|"
                       r"(?<![a-z])(hse|hsc|xi|xii|eslc)(?![a-z])", re.I)
OTHER_BOARD = re.compile(rf"telugu|telangana|andhra|(?<![a-z])(ap|ts){S}(10|ssc|board)|karnataka|kerala|cbse|icse|"
                         rf"(?<![a-z])ssc(?![a-z])|math(s|ematics)?{S}paper{S}(i|ii|1|2)(?![a-z0-9])|maharashtra|"
                         rf"bihar|(?<![a-z])up{S}board", re.I)
OTHER_SUBJECT = re.compile(rf"(?<![a-z])(tamil(?!{S}(medium|version|nadu|&|and|\+|/))|english(?!{S}(medium|version))|"
                           r"science|social|history|geography|civics|economics|physics|chemistry|biology|botany|"
                           r"zoology|accountancy|commerce|computer|hindi|french)(?![a-z])", re.I)
TN = re.compile(r"(?<![a-z])tn(?![a-z])|tamil|samacheer|sslc|padasalai|kalvi|vijayabheri|தமிழ்", re.I)
MATHS = re.compile(r"math|கணித|கணக்கு", re.I)
NOT_MATHS = re.compile(rf"business{S}math", re.I)
PAPER = re.compile(rf"question{S}paper|original|answer{S}key|key{S}answer|blue{S}print|model{S}paper|"
                   rf"(?<![a-z])qp(?![a-z])|(exam|test){S}paper|வினாத்தாள்|விடைக்குறிப்பு", re.I)
STUDY = re.compile(rf"important|study{S}material|guide|notes|revision{S}for|rapid|portion|book{S}back|syllabus|"
                   rf"time{S}table|result|lesson{S}plan|creative|centum|slow{S}learner|minimum{S}(level|material)|"
                   rf"formula|work{S}sheet|question{S}bank|expected|predicted|sure{S}(shot|questions)|"
                   rf"one{S}marks?{S}questions(?!{S}paper)|questions?{S}(to|for){S}(the{S})?"
                   rf"(quarterly|half|public|mid|revision)|graphs?{S}(to|for|study)", re.I)
KEY_RX = re.compile(rf"answer{S}keys?|keys?{S}answers?|answer{S}sheet|analysis{S}keys?|solutions?|விடைக்குறிப்பு", re.I)
EXAM_MONTH = {"midterm1": 8, "quarterly": 9, "midterm2": 10, "halfyearly": 12, "midterm3": 1, "revision": 1,
              "public": 3}  # usual month: a paper dated after today is a model paper, not a real exam
BOTH_RX = re.compile(rf"tamil{S}(medium|version)?{S}(and|&|\+|/){S}english|english{S}(medium|version)?{S}"
                     rf"(and|&|\+|/){S}tamil|(?<![a-z])(em|tm){S}(and|&|\+|/)?{S}(tm|em)(?![a-z])|bilingual|"
                     r"தமிழ்\s*(மற்றும்|&)\s*ஆங்கில", re.I)
TAMIL_RX = re.compile(rf"tamil{S}(medium|version|vazhi)|(?<![a-z])tm(?![a-z])|தமிழ்{S}(வழி|மீடியம்)", re.I)
ENGLISH_RX = re.compile(rf"english{S}(medium|version)|(?<![a-z])em(?![a-z])|ஆங்கில{S}வழி", re.I)

ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.S | re.I)
HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
HEADING = re.compile(r"<(h[1-6])\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
BOLD = re.compile(r"<(strong|b)\b[^>]*>((?:(?!<a\b)(?!</\1).)*?)</\1\s*>", re.S | re.I)
BLOCK = re.compile(r"<(?:/?p|/?li|/?h[1-6]|/?div|/?tr|/?td|br\s*/?)\b[^>]*>", re.I)
BODY_START = re.compile(r"""class=["'][^"']*\b(post-body|entry-content|post-content|td-post-content|"""
                        r"""article-content)\b""", re.I)
BODY_END = re.compile(r"""class=["'][^"']*\b(post-footer|comments|related-posts|jp-relatedposts|sharedaddy|"""
                      r"""post-share)\b|<footer\b""", re.I)

LOG_LOCK, SAVE_LOCK, NET_LOCK, TOOL_LOCK = threading.Lock(), threading.Lock(), threading.Lock(), threading.Lock()


class DriveQuota(Exception):
    """Drive says too many people downloaded this file today."""


class DrivePrivate(Exception):
    """File needs a Google login / was not shared publicly."""


class BotWall(Exception):
    """A site showed a bot check. We stop instead of trying to get past it."""


# ------------------------------------------------------------------ small helpers
def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def norm(s):
    return unquote(s or "").lower()


def first(values):
    return next((v for v in values if v), None)


def log(entry):
    entry = {"at": datetime.now().isoformat(timespec="seconds"), **entry}
    with LOG_LOCK, LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log():
    if not LOG.exists():
        return []
    out = []
    for line in LOG.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def network_up():
    try:
        socket.getaddrinfo("www.google.com", 443)
        return True
    except OSError:
        return False


def wait_for_network(max_minutes=60):
    with NET_LOCK:
        if network_up():
            return
        print("   … network is down (Mac asleep / Wi-Fi off?) — waiting up to 60 min", flush=True)
        for _ in range(max_minutes * 2):
            time.sleep(30)
            if network_up():
                print("   … network is back", flush=True)
                return


# ------------------------------------------------------------------ PDF helpers (macOS PDFKit via pdftool)
def ensure_pdftool():
    with TOOL_LOCK:
        if not PDFTOOL.exists():
            PDFTOOL.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["swiftc", "-O", str(PDFTOOL_SRC), "-o", str(PDFTOOL)], check=True)


def pdf_text(src, maxpages=None):
    """List of page texts ([] if unreadable). src = bytes or a path."""
    ensure_pdftool()
    tmp = None
    if isinstance(src, (bytes, bytearray)):
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=CACHE, suffix=".pdf", delete=False) as f:
            f.write(src)
            tmp = f.name
    path = tmp or str(src)
    try:
        r = subprocess.run([str(PDFTOOL), "text", path] + ([str(maxpages)] if maxpages else []),
                           capture_output=True, timeout=300)
        return json.loads(r.stdout or b"[]") if r.returncode == 0 else []
    except (subprocess.SubprocessError, ValueError):
        return []
    finally:
        if tmp:
            Path(tmp).unlink(missing_ok=True)


def pdf_extract(src, out, first_page, last_page):
    ensure_pdftool()
    r = subprocess.run([str(PDFTOOL), "extract", str(src), str(out), str(first_page), str(last_page)],
                       capture_output=True, timeout=300)
    return r.returncode == 0 and Path(out).exists()


def to_pdf(data):
    """PDF bytes, or None. Photos of papers (JPG/PNG) are turned into a PDF with macOS `sips`."""
    i = data[:1024].find(b"%PDF-")
    if i >= 0:
        return data[i:]
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=CACHE, suffix=".img", delete=False) as f:
            f.write(data)
        out = f.name + ".pdf"
        try:
            subprocess.run(["sips", "-s", "format", "pdf", f.name, "--out", out], capture_output=True, timeout=120)
            return Path(out).read_bytes() if Path(out).exists() else None
        finally:
            Path(f.name).unlink(missing_ok=True)
            Path(out).unlink(missing_ok=True)
    return None


def text_hash(pages):
    """Hash of a PDF's text: catches the same paper re-uploaded as a different file. None for scans."""
    t = re.sub(r"\s+", "", "".join(pages))
    return hashlib.sha256(t.encode()).hexdigest() if len(t) >= 300 else None


def subject_of(pages):
    """'maths', 'other' (clearly another subject) or None (can't tell)."""
    t = " ".join(pages[:2])[:3000]
    if re.search(r"MATHEMATICS|Mathematics|MATHS|Maths|கணிதம்|Pou®|fzpjk", t):
        return "maths"
    if re.search(r"SOCIAL\s*SCIENCE|(?<![A-Z])SCIENCE(?![A-Z])|ENGLISH\s*(PAPER|LANGUAGE)|அறிவியல்", t[:1500]):
        return "other"
    return None


def medium_from_pdf(pages):
    t = " ".join(pages[:2])[:8000]
    if re.search(r"tamil\s*(&|and)\s*english\s*version|english\s*(&|and)\s*tamil\s*version", t, re.I):
        return "both"
    if re.search(r"tamil\s*version", t, re.I):
        return "tamil"
    if re.search(r"english\s*version", t, re.I):
        return "english"
    tamil = len(re.findall(r"[஀-௿]", t))
    legacy = len(re.findall(r"[À-ÿ£¤¥§©®°±µ¶¸º¼½¾÷]", t))  # old Tamil fonts (Vanavil, Bamini...)
    letters = len(re.findall(r"[A-Za-z]", t)) or 1
    eng = len(re.findall(r"(?i)\b(the|and|find|prove|answer|questions?|marks|following|value|choose|correct|"
                         r"if|is|of|write|draw|solve)\b", t))
    is_ta = tamil > 80 or legacy > 0.06 * letters
    if is_ta and eng >= 40:
        return "both"
    if is_ta:
        return "tamil"
    if eng >= 15:
        return "english"
    return None


# ------------------------------------------------------------------ labels
def exam_of(t):
    for name, rx in EXAM_RX:
        if re.search(rx, t):
            return name
    return None


def midterm_no(t):
    if re.search(rf"third|3rd|mid{S}term{S}(test|exam)?{S}(iii|3)(?![\da-z])", t):
        return 3
    if re.search(rf"second|2nd|mid{S}term{S}(test|exam)?{S}(ii|2)(?![\da-z])", t):
        return 2
    if re.search(rf"first|1st|mid{S}term{S}(test|exam)?{S}(i|1)(?![\da-z])", t):
        return 1
    for rx, n in ((r"(?<![a-z])(oct|nov)", 2), (r"(?<![a-z])(jan|feb)", 3), (r"(?<![a-z])(jul|aug)", 1)):
        if re.search(rx, t):
            return n
    return None


def year_of(t, exam):
    m = re.search(r"(?<!\d)(20[12]\d)\s*[-–/]\s*(?:20)?([123]\d)(?!\d)", t)
    if m:
        a, b = int(m.group(1)), 2000 + int(m.group(2))
        if b == a + 1:  # school year like 2024-25
            return a if exam in FIRST_HALF else b
    ys = [int(y) for y in re.findall(r"(?<!\d)(20[12]\d)(?!\d)", t) if 2015 <= int(y) <= NOW_YEAR + 1]
    return max(ys) if ys else None


def medium_of(t):
    t = re.sub(rf"tamil{S}nadu", " ", t)
    for rx, name in ((BOTH_RX, "both"), (TAMIL_RX, "tamil"), (ENGLISH_RX, "english"),
                     (re.compile(r"tamil|தமிழ்"), "tamil"), (re.compile(r"english|ஆங்கில"), "english")):
        if rx.search(t):
            return name
    return None


def find_district(t):
    for d, rx in DISTRICT_RX:
        if rx.search(t):
            return d
    return None


def classify(own, heading="", title="", head=None, post_url=""):
    """own = link's file name + text + same line; heading = nearest heading; title = post title/slug;
    head = page texts of the downloaded PDF (optional). Most specific evidence wins."""
    texts = [norm(own), norm(heading), norm(title)]
    page1 = norm(head[0][:1500]) if head else ""
    pm = re.search(r"/(20\d\d)/(\d\d)/", post_url or "")
    exam = first(exam_of(t) for t in texts + [page1]) or "unknown"
    if exam == "midterm":
        n = first(midterm_no(t) for t in texts + [page1])
        if not n and pm:
            n = {7: 1, 8: 1, 9: 1, 10: 2, 11: 2, 12: 2, 1: 3, 2: 3}.get(int(pm.group(2)))
        exam = f"midterm{n or 1}"
    year = first(year_of(t, exam) for t in texts + [page1]) or (int(pm.group(1)) if pm else None)
    medium = first(medium_of(t) for t in texts) or (medium_from_pdf(head) if head else None) or "unknown"
    district = (first(find_district(t) for t in texts[:2]) or (find_district(page1) if page1 else None)
                or find_district(texts[2]) or ("state" if exam == "public" else "unknown"))
    k = texts[0]
    combined = re.search(rf"(question{S}paper|(?<![a-z])qp){S}(with|and|&|\+){S}(answer|key|solution)", k)
    paperish = re.search(rf"question{S}paper|(?<![a-z])qp(?![a-z])", k)
    to_paper = re.search(rf"(keys?|answers?|solutions?){S}(to|for|of){S}", k)
    key = bool(KEY_RX.search(k)) and not combined and (not paperish or bool(to_paper))
    if exam in EXAM_MONTH and year and (year, EXAM_MONTH[exam]) > (datetime.now().year, datetime.now().month):
        y2 = year_of(page1, exam) if page1 else None
        if y2 and (y2, EXAM_MONTH[exam]) <= (datetime.now().year, datetime.now().month):
            year = y2
        else:
            exam = "blueprints"  # exam hasn't happened yet -> it's a model / practice paper
    if exam == "public":
        district = "state"  # public exams are state-wide (a district here is usually DGE's Chennai address)
        if medium == "unknown" and not key:
            medium = "both"  # official public papers are printed in Tamil & English
    return {"exam": exam, "year": year, "medium": medium, "district": district, "answer_key": key}


def too_old(meta, text=""):
    y = meta.get("year")
    return bool((y and y < MIN_YEAR.get(meta["exam"], 2019)) or re.search(rf"old{S}syllabus", norm(text)))


def unique_path(meta, suffix=""):
    folder = DL / (meta["exam"] if meta["exam"] in FOLDERS else "unsorted")
    folder.mkdir(parents=True, exist_ok=True)
    base = (f'{meta["exam"]}_{meta["year"] or "nodate"}_{meta["medium"]}_{meta["district"]}'
            + ("_key" if meta.get("answer_key") else "") + suffix)
    p, n = folder / f"{base}.pdf", 2
    while p.exists():
        p, n = folder / f"{base}_{n}.pdf", n + 1
    return p


# ------------------------------------------------------------------ links in a post
def link_target(href):
    """('pdf', url) | ('drive', file_id) | ('folder', folder_id) | ('gdoc', export_url) | None"""
    p = urlparse(href)
    host, path = p.netloc.lower(), p.path
    if path.lower().endswith(".pdf"):
        return "pdf", href
    if host.endswith("google.com") and ("drive" in host or "docs" in host):
        m = re.search(r"/folders/([\w-]{15,})", path)
        if m:
            return "folder", m.group(1)
        if "folderview" in path:
            fid = parse_qs(p.query).get("id", [None])[0]
            return ("folder", fid) if fid else None
        m = re.search(r"/document/d/([\w-]{15,})", path)
        if m:
            return "gdoc", f"https://docs.google.com/document/d/{m.group(1)}/export?format=pdf"
        m = re.search(r"/presentation/d/([\w-]{15,})", path)
        if m:
            return "gdoc", f"https://docs.google.com/presentation/d/{m.group(1)}/export/pdf"
        m = re.search(r"/file/d/([\w-]{15,})", path)
        fid = m.group(1) if m else parse_qs(p.query).get("id", [None])[0]
        if fid:
            return "drive", fid
    return None


def link_key(kind, target):
    return {"drive": "drive:", "folder": "folder:"}.get(kind, "") + target


def legacy_key(url):
    t = link_target(url or "")
    if t and t[0] in ("drive", "folder"):
        return link_key(*t)
    if "tnegadge" in (url or ""):
        return "s3:" + urlparse(url).path
    return url


def page_title(page):
    m = re.search(r"""<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)""", page, re.I)
    if not m:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
    return clean(m.group(1)) if m else ""


def page_links(page, base):
    """(href, link text, nearest heading above it, text on the same line) for each link in the post body."""
    m = BODY_START.search(page)
    body = page
    if m:
        e = BODY_END.search(page, m.end())
        body = page[m.start(): e.start() if e else len(page)]
    heads = [(h.end(), clean(h.group(2))) for h in HEADING.finditer(body)]
    heads += [(h.end(), t) for h in BOLD.finditer(body) if 8 <= len(t := clean(h.group(2))) <= 160]
    heads.sort()
    ends = [h[0] for h in heads]
    blocks = [b.start() for b in BLOCK.finditer(body)]
    anchors = list(ANCHOR.finditer(body))
    for i, a in enumerate(anchors):
        h = HREF.search(a.group(1))
        if not h:
            continue
        href = urljoin(base, html.unescape(h.group(1).strip()))
        k = bisect.bisect_right(ends, a.start()) - 1
        heading = heads[k][1] if k >= 0 else ""
        b = bisect.bisect_right(blocks, a.start()) - 1
        start = max(blocks[b] if b >= 0 else 0, anchors[i - 1].end() if i else 0)
        nb = bisect.bisect_left(blocks, a.end())
        end = min(blocks[nb] if nb < len(blocks) else len(body),
                  anchors[i + 1].start() if i + 1 < len(anchors) else len(body))
        line = f"{clean(body[start:a.start()])[-150:]} {clean(body[a.end():end])[:100]}".strip()
        yield href, clean(a.group(2)), heading, line


# ------------------------------------------------------------------ polite HTTP
class Polite:
    def __init__(self, delay, timeout, robots_override=(), parallel=4):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=20)
        self.s.mount("https://", adapter)
        self.s.mount("http://", adapter)
        self.delay, self.timeout, self.override = delay, timeout, tuple(robots_override)
        self.lock, self.host_locks, self.last, self.robots = threading.Lock(), {}, {}, {}
        self.parallel, self.sems = parallel, {}

    def _sem(self, host):
        with self.lock:
            slow = host.endswith(("google.com", "googleusercontent.com"))   # Google flags parallel downloads
            return self.sems.setdefault(host, threading.Semaphore(1 if slow else self.parallel))

    def _host_lock(self, host):
        with self.lock:
            return self.host_locks.setdefault(host, threading.Lock())

    def allowed(self, url):
        p = urlparse(url)
        if self.override and p.netloc.endswith(self.override):
            return True  # you asked for these hosts (Google Drive) to be fetched anyway
        base = f"{p.scheme}://{p.netloc}"
        with self._host_lock("robots:" + base):
            if base not in self.robots:
                rp = robotparser.RobotFileParser()
                try:
                    r = self.s.get(base + "/robots.txt", timeout=self.timeout)
                    rp.parse(r.text.splitlines() if r.status_code == 200 else [])
                except requests.RequestException:
                    rp.parse([])
                self.robots[base] = rp
        return self.robots[base].can_fetch(UA, url)

    def get(self, url, **kw):
        if not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        host = urlparse(url).netloc
        err = None
        for attempt in range(TRIES):
            r = None
            with self._sem(host):                      # at most `parallel` requests to one host at a time
                with self._host_lock(host):            # and starts spaced `delay` seconds apart
                    gap = 1.0 if host.endswith(("google.com", "googleusercontent.com")) else self.delay
                    wait = gap - (time.time() - self.last.get(host, 0))
                    if wait > 0:
                        time.sleep(wait)
                    self.last[host] = time.time()
                try:
                    r = self.s.get(url, timeout=self.timeout, **kw)
                except (requests.ConnectionError, requests.Timeout) as e:
                    err = e
            if r is not None:
                if r.status_code in (429, 500, 502, 503, 504):
                    err = requests.HTTPError(f"HTTP {r.status_code} for {url}", response=r)
                    ra = r.headers.get("Retry-After", "")
                    time.sleep(min(int(ra) if ra.isdigit() else 20 * (attempt + 1), 300))
                    continue
                r.raise_for_status()
                return r
            if not network_up():
                wait_for_network()
            time.sleep(10 * (attempt + 1))
        raise err


def sitemap_urls(http, url, name):
    """Every post URL in a sitemap (follows sitemap indexes). Cached for 7 days."""
    cache = CACHE / f"{name}_sitemap.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
        return json.loads(cache.read_text())
    out, todo = [], [url]
    while todo:
        u = todo.pop()
        try:
            xml = http.get(u).text
        except Exception as e:
            print(f"  ! sitemap {u}: {e}")
            continue
        locs = [html.unescape(x) for x in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)]
        if "<sitemapindex" in xml:
            todo += locs
        else:
            out += locs
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out))
    return out


def post_relevant(url, min_year, tn_only=False):
    slug = norm(urlparse(url).path)
    if not TENTH.search(slug) or OTHER_BOARD.search(slug):
        return False
    if tn_only and not TN.search(slug):
        return False
    if OTHER_SUBJECT.search(slug) and not MATHS.search(slug):
        return False
    if not (exam_of(slug) or PAPER.search(slug) or MATHS.search(slug)):
        return False
    years = [int(y) for y in re.findall(r"(?<!\d)(20[12]\d)(?!\d)", slug)]
    return not years or max(years) >= min_year


# ------------------------------------------------------------------ Google Drive
def disposition_name(r):
    cd = r.headers.get("Content-Disposition", "")
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I) or re.search(r'filename="?([^";]+)', cd, re.I)
    return unquote(m.group(1)) if m else ""


def drive_check(r):
    """Raise if Drive answered with a quota / login / bot page instead of the file."""
    if "accounts.google.com" in r.url or "ServiceLogin" in r.url:
        raise DrivePrivate("needs Google login")
    if "/sorry/" in r.url:
        raise BotWall("Google bot check")
    if "text/html" in r.headers.get("Content-Type", ""):
        t = r.text
        if 'id="download-form"' in t:
            return  # normal "can't scan for viruses — download anyway" page, handled by drive_file
        if re.search(r"unusual traffic|automated queries", t, re.I):
            raise BotWall("Google bot check")
        if re.search(r"Quota exceeded|Too many users have viewed or downloaded", t, re.I):
            raise DriveQuota("Drive download quota hit for this file")
        if re.search(r"You need access|Request access|accounts\.google\.com/ServiceLogin", t, re.I):
            raise DrivePrivate("not shared publicly")


def drive_file(http, fid):
    """(bytes, original file name) for a publicly shared Drive file."""
    r = http.get("https://drive.usercontent.google.com/download", params={"id": fid, "export": "download"})
    drive_check(r)
    if "text/html" in r.headers.get("Content-Type", ""):
        # big files: Drive shows a "can't scan for viruses" page with a confirm form
        form = re.search(r'<form[^>]+id="download-form"[^>]+action="([^"]+)"(.*?)</form>', r.text, re.S)
        if form:
            params = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form.group(2)))
            r = http.get(html.unescape(form.group(1)), params=params)
            drive_check(r)
    return r.content, disposition_name(r)


def drive_folder(http, fid):
    """(folder title, [(id, title, is_folder)]) for a publicly shared Drive folder."""
    r = http.get("https://drive.google.com/embeddedfolderview", params={"id": fid})
    drive_check(r)
    title = clean((re.search(r"<title>(.*?)</title>", r.text, re.S) or [None, ""])[1])
    items = []
    for m in re.finditer(r'<div class="flip-entry" id="entry-([\w-]+)"(.*?)<div class="flip-entry-title">(.*?)</div>',
                         r.text, re.S):
        items.append((m.group(1), clean(m.group(3)), "/folders/" in m.group(2)))
    return title, items


# ------------------------------------------------------------------ state shared by the site threads
class State:
    def __init__(self, args, cfg):
        self.args, self.cfg = args, cfg
        self.lock = threading.Lock()
        self.done, self.fails, self.hashes, self.posts = set(), Counter(), set(), {}
        self.text_hashes = {}
        self.stats = Counter()
        self.drive_blocked = threading.Event()
        for e in read_log():
            k, s = e.get("key") or legacy_key(e.get("url", "")), e.get("status")
            if s in DONE:
                self.done.add(k)
            elif s == "failed":
                self.fails[k] += 1
            elif s == "post_done":
                self.posts[e["post"]] = e["at"]
            if s == "ok" and e.get("sha256"):
                self.hashes.add(e["sha256"])
            if s == "ok" and e.get("text_sha"):
                self.text_hashes[e["text_sha"]] = e.get("file")

    def bump(self, k, n=1):
        with self.lock:
            self.stats[k] += n

    def skip(self, key):
        return key in self.done or self.fails[key] >= TRIES

    def finish(self, entry, status, **extra):
        """Log a final outcome for a link."""
        log({**entry, "status": status, **extra})
        with self.lock:
            if status in DONE:
                self.done.add(entry["key"])
            elif status == "failed":
                self.fails[entry["key"]] += 1
            self.stats[status] += 1


def save(st, data, meta, entry, suffix="", pages=None):
    h = hashlib.sha256(data).hexdigest()
    th = text_hash(pages if pages is not None else pdf_text(data))
    with SAVE_LOCK:
        if h in st.hashes or (th and th in st.text_hashes):
            st.finish({**entry, **meta}, "duplicate", sha256=h, text_sha=th, dup_of=st.text_hashes.get(th))
            return None
        path = unique_path(meta, suffix)
        path.write_bytes(data)
        st.hashes.add(h)
        if th:
            st.text_hashes[th] = str(path.relative_to(ROOT))
    st.finish({**entry, **meta}, "ok", sha256=h, text_sha=th, bytes=len(data), file=str(path.relative_to(ROOT)))
    return path


# ------------------------------------------------------------------ one link
def handle(http, st, site, cfg, post, title, href, text, heading, line, depth=0):
    t = link_target(href)
    if not t:
        return
    kind, target = t
    key = link_key(kind, target)
    if st.skip(key):
        return
    own = f"{unquote(Path(urlparse(href).path).name)} {text} {line}"
    ctx = norm(f"{own} {heading}")
    if NOT_MATHS.search(ctx) or OTHER_BOARD.search(ctx):
        return
    if OTHER_SUBJECT.search(norm(own)) and not MATHS.search(own):
        return
    if not MATHS.search(f"{ctx} {title}"):
        return
    if OTHER_STD.search(ctx) and not TENTH.search(ctx):
        return
    if cfg.get("tn_only") and not TN.search(f"{ctx} {norm(title)} {norm(post)}"):
        return
    if not st.args.include_study and (STUDY.search(ctx) or not PAPER.search(f"{ctx} {norm(title)}")):
        st.bump("skipped_study")
        return
    meta = classify(own, heading, title, None, post)
    entry = {"site": site, "post": post, "url": href, "key": key, "kind": kind, "text": text[:200],
             "own": own[:300], "heading": heading[:200], "title": title[:250]}
    if too_old(meta, ctx):
        st.finish({**entry, **meta}, "old_syllabus")
        return
    if st.args.dry_run:
        print(f"  [dry {site}] {meta['exam']:10} {meta['year']} {meta['medium']:7} {meta['district']:14} "
              f"{kind:6} {own[:70]}")
        with st.lock:
            st.done.add(key)
        st.bump("found")
        return
    if kind == "folder":
        handle_folder(http, st, site, cfg, post, title, target, own, heading, entry, depth)
        return
    try:
        if kind == "drive":
            if st.drive_blocked.is_set():
                st.finish(entry, "manual", reason="Google bot check earlier in this run")
                return
            data, server_name = drive_file(http, target)
        else:
            r = http.get(target)
            data, server_name = r.content, disposition_name(r)
    except BotWall as e:
        st.drive_blocked.set()
        print(f"  !! Google showed a bot check — stopping Drive downloads for this run ({e})")
        st.finish(entry, "manual", reason=str(e))
        return
    except DriveQuota as e:
        st.finish(entry, "drive_quota", reason=str(e))
        return
    except DrivePrivate as e:
        st.finish(entry, "private", reason=str(e))
        return
    except PermissionError as e:
        st.finish(entry, "manual", reason=str(e))
        return
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else None
        st.finish(entry, "gone" if code in (401, 403, 404, 410) else "failed", error=str(e)[:200])
        return
    except Exception as e:
        st.finish(entry, "failed", error=str(e)[:200])
        return
    pdf = to_pdf(data)
    if not pdf:
        st.finish(entry, "not_pdf", bytes=len(data), server_name=server_name)
        return
    pages = pdf_text(pdf)
    head = pages[:2]
    if subject_of(head) == "other":
        st.finish(entry, "wrong_subject", server_name=server_name)
        return
    entry["own"] = f"{own} {server_name}"[:300]
    meta = classify(entry["own"], heading, title, head, post)
    if too_old(meta, f"{ctx} {head[0][:1500] if head else ''}"):
        st.finish({**entry, **meta}, "old_syllabus")
        return
    path = save(st, pdf, meta, {**entry, "server_name": server_name}, pages=pages)
    if path:
        print(f"  ✓ [{site}] {path.relative_to(DL)}  ({len(pdf) // 1024} KB)", flush=True)


def handle_folder(http, st, site, cfg, post, title, fid, own, heading, entry, depth):
    if depth > 2:
        return
    try:
        ftitle, items = drive_folder(http, fid)
    except BotWall as e:
        st.drive_blocked.set()
        st.finish(entry, "manual", reason=str(e))
        return
    except Exception as e:
        st.finish(entry, "failed", error=str(e)[:200])
        return
    for cid, ctitle, is_folder in items:
        href = (f"https://drive.google.com/drive/folders/{cid}" if is_folder
                else f"https://drive.google.com/file/d/{cid}/view")
        handle(http, st, site, cfg, post, title, href, ctitle, f"{heading} {ftitle}", own, depth + 1)
    st.finish(entry, "folder_done", files=len(items), folder_title=ftitle)


# ------------------------------------------------------------------ sites
def run_site(http, st, name, cfg):
    args = st.args
    try:
        if cfg.get("type") == "official":
            return run_official(http, st, name, cfg)
        posts = list(cfg.get("pages", []))
        if cfg.get("sitemap"):
            posts += [u for u in sitemap_urls(http, cfg["sitemap"], name)
                      if post_relevant(u, min(args.years), cfg.get("tn_only"))]
        posts = sorted(set(posts), reverse=True)  # newest first on Blogger sites
        if args.max_posts:
            posts = posts[: args.max_posts]
        cutoff = (datetime.now() - timedelta(days=args.recheck_days)).isoformat()
        todo = [p for p in posts if args.recheck or args.dry_run or st.posts.get(p, "") < cutoff]
        print(f"== {name}: {len(posts)} posts, {len(todo)} to check", flush=True)
        counter = iter(range(1, len(todo) + 1))

        def one(post):
            try:
                page = http.get(post).text
            except Exception as e:
                log({"site": name, "post": post, "key": post, "status": "post_failed", "error": str(e)[:200]})
                st.bump("post_failed")
                return
            title = f"{page_title(page)} {norm(urlparse(post).path).replace('-', ' ')}"
            for href, text, heading, line in page_links(page, post):
                handle(http, st, name, cfg, post, title, href, text, heading, line)
            if not args.dry_run:
                log({"site": name, "post": post, "key": post, "status": "post_done"})
            with st.lock:
                i = next(counter)
            if i % 50 == 0:
                print(f"   [{name}] {i}/{len(todo)} posts checked — saved so far this run: {st.stats['ok']}",
                      flush=True)

        with ThreadPoolExecutor(max_workers=st.cfg.get("workers_per_site", 6)) as pool:
            list(pool.map(one, todo))
    except Exception as e:
        print(f"!! {name} stopped: {e}", flush=True)
        log({"site": name, "key": name, "status": "site_failed", "error": str(e)[:300]})


def maths_pages(pages):
    """1-based (first, last) page of the Maths paper inside an all-subjects DGE PDF."""
    starts = [i for i, t in enumerate(pages)
              if re.search(r"No\.?\s*of\s*Printed\s*Pages|!\s*\d{3,5}\s*[A-Za-z]{3,}", t[:900], re.I)]
    for i, t in enumerate(pages):
        if (re.search(r"!\s*\d{3,5}\s*Mathematics\s*!", t[:1200]) or
                (re.search(r"MATHEMATICS", t[:1500]) and re.search(r"Time\s*Allowed|Maximum\s*Marks", t, re.I))):
            n = re.search(r"No\.?\s*of\s*Printed\s*Pages\s*:?\s*(\d+)", t[:900], re.I)
            nxt = next((s for s in starts if s > i), len(pages))
            last = min(i + int(n.group(1)) - 1, nxt - 1) if n else nxt - 1
            return i + 1, max(last, i) + 1
    return None


def run_official(http, st, name, cfg):
    """apply1.tndge.org: official SSLC public exam papers, all subjects in one PDF -> cut out Maths."""
    for page_url in cfg["pages"]:
        try:
            page = http.get(page_url).text
        except Exception as e:
            log({"site": name, "post": page_url, "key": page_url, "status": "post_failed", "error": str(e)[:200]})
            continue
        print(f"== {name}: {page_url}", flush=True)
        for m in ANCHOR.finditer(page):
            h = HREF.search(m.group(1))
            if not h:
                continue
            href, text = urljoin(page_url, html.unescape(h.group(1).strip())), clean(m.group(2))
            low = text.lower()
            if not href.lower().endswith(".pdf") or not re.search(r"(?<![a-z])sslc(?![a-z])", low):
                continue
            key = "s3:" + urlparse(href).path
            if st.skip(key):
                continue
            exam = "blueprints" if "sample" in low else "public"
            meta = {"exam": exam, "year": year_of(low, exam), "medium": "both", "district": "state", "answer_key": False}
            entry = {"site": name, "post": page_url, "url": href, "key": key, "kind": "official", "text": text,
                     "own": text, "fixed_labels": True}
            if too_old(meta, low):
                st.finish({**entry, **meta}, "old_syllabus")
                continue
            if st.args.dry_run:
                print(f"  [dry {name}] {exam} {meta['year']} both state  {text}")
                continue
            try:
                data = http.get(href).content
            except Exception as e:
                st.finish(entry, "failed", error=str(e)[:200])
                continue
            full = CACHE / "official" / Path(urlparse(href).path).name
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_bytes(data)
            rng = maths_pages(pdf_text(full))
            out = full.with_name(f"maths_{full.name}")
            if rng and pdf_extract(full, out, *rng):
                path = save(st, out.read_bytes(), meta, {**entry, "pages": f"{rng[0]}-{rng[1]} of all-subjects PDF"})
            else:
                path = save(st, data, meta, {**entry, "note": "Maths pages not found: full all-subjects PDF"},
                            suffix="_allsubjects")
            if path:
                print(f"  ✓ [{name}] {path.relative_to(DL)}  pages {rng}", flush=True)


# ------------------------------------------------------------------ after the crawl
def write_reports():
    entries = read_log()
    files = {}
    for e in entries:
        if e.get("status") == "ok" and e.get("file") and (ROOT / e["file"]).exists():
            files[e["file"]] = e
    with (DL / "index.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "exam", "year", "medium", "district", "answer_key_only", "site", "source_url", "found_on",
                    "kb"])
        for path, e in sorted(files.items()):
            w.writerow([path, e.get("exam"), e.get("year"), e.get("medium"), e.get("district"), e.get("answer_key", False), e.get("site"), e.get("url"), e.get("post"), (e.get("bytes") or 0) // 1024])
    cov = defaultdict(Counter)
    for e in files.values():
        cov[(e.get("exam"), e.get("year") or 0)][e.get("medium")] += 1
    lines = [f"Saved papers: {len(files)}   (T=Tamil medium, E=English, B=both in one paper, ?=unknown)", ""]
    for exam in FOLDERS + ("unknown",):
        rows = sorted((y, c) for (x, y), c in cov.items() if x == exam)
        if not rows:
            lines.append(f"{exam:11} — none")
            continue
        for y, c in rows:
            lines.append(f"{exam:11} {y or 'nodate':>6}  {sum(c.values()):4}   T{c['tamil']:<3} E{c['english']:<3} "
                         f"B{c['both']:<3} ?{c['unknown']}")
    (DL / "coverage.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    final = {}
    for e in entries:
        if e.get("key") and e.get("status") not in ("post_done", "post_failed"):
            final[e["key"]] = e
    manual = [e for e in final.values() if e.get("status") in ("manual", "drive_quota")]
    with (DL / "manual_links.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["link", "why", "text", "found_on"])
        for e in manual:
            w.writerow([e.get("url"), e.get("reason") or e.get("status"), e.get("text"), e.get("post")])
    return len(files), len(manual)


def relabel():
    """Re-label every saved file with the current rules (also reads each PDF's first page)."""
    entries = read_log()
    changed = moved = 0
    seen_files = set()
    for e in entries:
        f = e.get("file")
        if e.get("status") != "ok" or not f or f in seen_files or e.get("fixed_labels"):
            continue
        seen_files.add(f)
        path = ROOT / f
        if not path.exists():
            continue
        head = pdf_text(path, 2)
        own = e.get("own") or f"{unquote(Path(urlparse(e.get('url', '')).path).name)} {e.get('text', '')}"
        title = e.get("title") or norm(urlparse(e.get("post", "")).path).replace("-", " ")
        meta = classify(own, e.get("heading", ""), title, head, e.get("post", ""))
        why = ("wrong_subject" if subject_of(head) == "other"
               else "old_syllabus" if too_old(meta, f"{own} {head[0][:1500] if head else ''}") else None)
        if why:
            dest = EXCLUDED / why / path.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dest))
            e.update(status=why, file=str(dest.relative_to(ROOT)), **meta)
            moved += 1
            continue
        cur = re.sub(r"_\d+$", "", path.stem)
        new = (f'{meta["exam"]}_{meta["year"] or "nodate"}_{meta["medium"]}_{meta["district"]}'
               + ("_key" if meta["answer_key"] else ""))
        if cur != new:
            dest = unique_path(meta)
            path.rename(dest)
            e["file"] = str(dest.relative_to(ROOT))
            changed += 1
        e.update(meta)
        if not isinstance(e.get("key"), str):
            e["key"] = legacy_key(e.get("url", ""))
    # same paper saved twice (same text, different file): keep the best-labelled copy
    live = {}
    for e in entries:
        if e.get("status") == "ok" and e.get("file") and (ROOT / e["file"]).exists():
            live[e["file"]] = e
    groups = defaultdict(list)
    for f, e in live.items():
        e["text_sha"] = text_hash(pdf_text(ROOT / f))
        if e["text_sha"]:
            groups[e["text_sha"]].append(e)
    dups = 0
    for group in groups.values():
        group.sort(key=lambda x: (not x.get("fixed_labels"), x.get("exam") != "public",
                                  [x.get("medium"), x.get("district"), x.get("year")].count("unknown")
                                  + (x.get("year") is None), x.get("at", "")))
        for e in group[1:]:
            dest = EXCLUDED / "duplicate" / Path(e["file"]).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(ROOT / e["file"]), str(dest))
            e.update(status="duplicate", dup_of=group[0]["file"], file=str(dest.relative_to(ROOT)))
            dups += 1
    tmp = LOG.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in entries), encoding="utf-8")
    tmp.replace(LOG)
    print(f"relabel: {changed} renamed, {moved} moved to downloads/excluded/, {dups} duplicate copies set aside")


def import_inbox(st):
    """PDFs/photos you downloaded by hand (e.g. from aglasem) -> labelled and filed like the rest."""
    INBOX.mkdir(parents=True, exist_ok=True)
    files = [p for p in sorted(INBOX.iterdir()) if p.suffix.lower() in (".pdf", ".jpg", ".jpeg", ".png")]
    if not files:
        print(f"inbox is empty: put PDFs in {INBOX}")
    for p in files:
        pdf = to_pdf(p.read_bytes())
        target = INBOX / "done"
        entry = {"site": "manual", "post": "", "url": f"inbox:{p.name}", "key": f"inbox:{p.name}", "kind": "inbox",
                 "text": p.stem, "own": p.stem}
        if not pdf:
            target = INBOX / "rejected"
            print(f"  ✗ {p.name}: not a PDF or photo")
        else:
            head = pdf_text(pdf, 2)
            meta = classify(p.stem, "", "", head)
            if subject_of(head) == "other":
                target = INBOX / "rejected"
                print(f"  ✗ {p.name}: looks like another subject")
            else:
                path = save(st, pdf, meta, entry)
                print(f"  ✓ {p.name} -> {path.relative_to(DL) if path else 'duplicate, skipped'}")
        target.mkdir(exist_ok=True)
        shutil.move(str(p), str(target / p.name))


def retry_drive(http, st, rounds=3, wait_min=30):
    """Drive links held back by a Google traffic check or a download limit: wait, then try again by itself."""
    for n in range(1, rounds + 1):
        final = {}
        for e in read_log():
            if e.get("key") and e.get("status") not in ("post_done", "post_failed"):
                final[e["key"]] = e
        todo = [e for e in final.values() if e.get("status") in ("manual", "drive_quota") and e.get("kind") == "drive"]
        if not todo:
            return
        rank = {"tamil": 0, "both": 1, "unknown": 2}
        todo.sort(key=lambda e: rank.get(classify(e.get("own", ""), e.get("heading", ""), e.get("title", ""),
                                                  None, e.get("post", ""))["medium"], 3))  # Tamil medium first
        if n > 1 or st.drive_blocked.is_set():
            print(f"   … {len(todo)} Drive files held back — waiting {wait_min} min, then retry {n}/{rounds}", flush=True)
            time.sleep(wait_min * 60)
        print(f"   … Drive: downloading {len(todo)} held-back files (Tamil medium first)", flush=True)
        st.drive_blocked.clear()
        for e in todo:
            handle(http, st, e.get("site", ""), {}, e.get("post", ""), e.get("title", ""), e["url"],
                   e.get("text", ""), e.get("heading", ""), e.get("own", ""))


def main():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())["downloader"]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", action="append", help="only these sites (repeatable)")
    ap.add_argument("--max-posts", type=int, default=cfg.get("max_posts_per_site") or 0, help="0 = all")
    ap.add_argument("--dry-run", action="store_true", help="list what would be downloaded, save nothing")
    ap.add_argument("--include-study", action="store_true", help="also save important-question notes")
    ap.add_argument("--recheck", action="store_true", help="re-open posts already checked recently")
    ap.add_argument("--relabel", action="store_true", help="re-label saved files with the latest rules")
    ap.add_argument("--import-inbox", action="store_true", help="file the PDFs in downloads/inbox/")
    ap.add_argument("--report", action="store_true", help="only rewrite index.csv / coverage.txt / manual_links.csv")
    args = ap.parse_args()
    args.years = cfg["years"]
    args.recheck_days = cfg.get("recheck_days", 30)
    DL.mkdir(exist_ok=True)

    if args.relabel:
        relabel()
    elif args.import_inbox:
        import_inbox(State(args, cfg))
    elif not args.report:
        st = State(args, cfg)
        http = Polite(cfg["delay_seconds"], cfg["timeout_seconds"], cfg.get("robots_override_hosts", []),
                      cfg.get("parallel_per_host", 4))
        threads = []
        for name, scfg in cfg["sites"].items():
            if args.site and name not in args.site:
                continue
            if not scfg.get("enabled", True):
                print(f"== {name}: disabled in config.yaml ({scfg.get('why', '')})")
                continue
            t = threading.Thread(target=run_site, args=(http, st, name, scfg), name=name, daemon=True)
            t.start()
            threads.append(t)
        try:
            while any(t.is_alive() for t in threads):
                time.sleep(1)
        except KeyboardInterrupt:
            print("stopped by you — run again to continue where it left off")
        retry_drive(http, st)
        s = st.stats
        print(f"\nThis run: saved={s['ok']} duplicates={s['duplicate']} failed={s['failed']} gone={s['gone']} "
              f"private={s['private']} quota={s['drive_quota']} manual={s['manual']} old_syllabus={s['old_syllabus']}"
              f" wrong_subject={s['wrong_subject']} not_pdf={s['not_pdf']} posts_failed={s['post_failed']}"
              + (f" would_download={s['found']}" if args.dry_run else ""))
    if not args.dry_run:
        n, m = write_reports()
        print(f"Total saved papers: {n}  |  to download by hand: {m}  ->  downloads/coverage.txt, index.csv, "
              f"manual_links.csv")


if __name__ == "__main__":
    sys.exit(main())
