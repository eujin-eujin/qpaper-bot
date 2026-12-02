# qpaper-bot

Question-paper maker for Tamil Nadu State Board (Samacheer Kalvi) **Class 10 Mathematics**, new syllabus (2019-20 onwards).
Covers English medium and Tamil medium.

## Folders
| Folder | What goes there |
|---|---|
| `textbook/` | Class 10 Maths textbook PDFs, Tamil and English (you add these) |
| `downloads/<type>/` | past papers: `public`, `quarterly`, `midterm1`, `midterm2`, `midterm3`, `halfyearly`, `revision`, `blueprints` (official sample + model papers), `unittest` (weekly/unit tests), `unsorted` |
| `downloads/inbox/` | put papers you downloaded yourself here, then run `--import-inbox` |
| `downloads/excluded/` | set aside, never deleted: `duplicate`, `old_syllabus`, `wrong_subject` |
| `downloads/index.csv` | every saved paper: labels + where it came from |
| `downloads/coverage.txt` | how many papers per exam, year and medium |
| `downloads/manual_links.csv` | links a person must download by hand (empty unless Google blocks us) |
| `downloads/log.jsonl` | one line per attempt |
| `question_bank/` | `questions.json` + `review.json` (step 3) |
| `planner/` | planner agent (step 4) |
| `generator/` | LaTeX templates + PDF builder (step 5) |
| `output/` | finished papers |
| `config.yaml` | AI model, sites, default paper header |

## Step 2: download past papers
```bash
python3 -u downloader/download_papers.py                  # all sites; run again any time, it continues
python3 -u downloader/download_papers.py --dry-run --site padasalai --max-posts 20   # list only
python3 -u downloader/download_papers.py --import-inbox   # file papers you saved into downloads/inbox/
python3 -u downloader/download_papers.py --relabel        # re-check every file name with the latest rules
```
**File names** follow `examtype_year_medium_district.pdf`, for example `quarterly_2024_tamil_tenkasi.pdf`.
- `_key` means the file is an answer key only. `_2`, `_3` mark a second copy with the same labels.
- Medium is `tamil`, `english`, `both` (Tamil & English in one paper, as in public exams) or `unknown`.
- District is `state` for public exams.

**Sources**
- **dge**: the official SSLC public papers (2021 Sep, 2022 May, 2023–2026 March) from apply1.tndge.org. They come as all-subject PDFs, and the Maths pages (subject code 85xx) are cut out automatically.
- **padasalai, kalviimayam, tnstudy, schools360**: found through each site's sitemap. Each site runs in its own thread, one request every `delay_seconds`.
- **Google Drive** papers (kalviimayam, schools360) are downloaded too, including shared folders and Google Docs. Drive's robots.txt asks bots not to; that's overridden in `config.yaml` (`robots_override_hosts`) because you asked. If Google shows a bot check, Drive downloads stop for that run and the links go to `manual_links.csv`.
- **aglasem** is off. The whole site is behind a Cloudflare "are you human" check, which the bot does not get past. If you want its papers, download them in your browser into `downloads/inbox/` and run `--import-inbox`. Its SSLC papers are mostly the official DGE ones, which we already get directly.
- dge.tn.gov.in itself only has 2016 (old syllabus) papers, so it is not crawled.

**What it checks**
- Skips "important questions" notes and study material. `--include-study` keeps them.
- Skips other boards (Andhra, Telangana, CBSE…), other classes and other subjects.
- Skips old-syllabus papers (before 2019-20; the March 2019 public exam was the old syllabus).
- Skips the same paper uploaded twice, by both file bytes and text.
- Labels come from the link text, the heading above it and the post title. When those leave something unknown, the PDF's first page fills it in. Districts can be read in English or Tamil.
- Each request is tried 3 times. A link that fails 3 runs in a row is given up. If the network drops (Mac asleep), it waits up to 60 minutes, then carries on.

**Tools**: `downloader/bin/pdftool` is a tiny macOS PDFKit helper, built from `pdftool.swift` with no installs. It reads PDF text and cuts out page ranges.

## Note: protobuf version
protobuf is kept at 4.x because mediapipe needs it. Do not upgrade it to 5+ or 6+ without checking mediapipe still works.
