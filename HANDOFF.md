# qpaper-bot: where we are (27 Nov 2026)

## Done
- **Step 1, folders:** `~/PycharmProjects/qpaper-bot/`, with `config.yaml` and `README.md`.
- **Step 2, downloader:** `downloader/download_papers.py`.
  - 1,464 10th Maths papers in `downloads/<exam>/` (479 Tamil medium, 864 English, 66 both, 55 unknown). Details in `downloads/index.csv` and `coverage.txt`.
  - Sources: padasalai, kalviimayam, schools360, tnstudy, plus the official DGE public papers 2021–2026 (Maths pages cut out).
  - Google Drive works; it was never really blocked (a false alarm, now fixed).
  - aglasem is skipped (Cloudflare human check; we don't bypass it).
  - 3 Drive files are still waiting on Google's daily download limit; a rerun of the downloader fetches them.
- `downloader/bin/pdftool` is a macOS PDFKit helper (`pages`, `text`, `extract`, `render`), so no installs are needed.
- The Gemini-made reference paper (the target look for step 5) is in `generator/reference/tamilunittestch1.pdf`.

## Step 3 (Tamil question bank), in progress
Most Tamil PDFs are scans or old fonts (Bamini, Vanavil), so each page is rendered to an image and read by a vision AI.
- `question_bank/triage.py`: a quick page-1 check of all 520 Tamil files is **done** (`question_bank/triage/`, `clusters_tamil.json`). It found 440 distinct papers to read: 368 exam, 61 model, 11 collections.
- `question_bank/textbook.py`: the Tamil textbook (`textbook/maths10_tamil_2025.pdf`) exercises are **done**, 615 questions in `textbook/exercises_tamil.json`.
- `question_bank/extract.py`: the full read. Only 14 papers are done (`question_bank/raw/`). It was stopped because `claude -p` (Sonnet) would use up the user's Claude Pro limits. The user has **no money for AI**, and extra usage is off.
- `question_bank/build_bank.py`: merges into `questions.json` and `review_tamil.json` (repeat counts, Tamil–English pairs, textbook exercise match, review list). Run on the 14 read papers: 531 distinct questions (`questions.json`), 201 textbook-exercise matches, 106 repeated, 36 to review (`review_tamil.json`).

## Reading papers with Gemini (27 Nov 2026)
- `extract.py` calls the **Gemini API directly**: provider `gemini_api`, model `gemini-3.8-flash`, settings in `config.yaml` → `extract`. Key: `GEMINI_API_KEY` in `~/.zshrc` (from a script or agent run `zsh -ic '...'`; never print it). No billing on the key, so free tier.
- Not the Gemini CLI: Google refuses the personal sign-in (`IneligibleTierError`). With the API key, its 4-page run hung for 29 min after Gemini replied with no text (probably reaching for a CLI tool). The API has no tools. Local Ollama (`qwen3-vl` 2b/4b) failed on one page.
- How a paper is read: one streamed request, JSON-only reply, thinking `low`. Google "busy" (503) is retried up to 4 times. Up to 15 min to start answering, else the paper is left for the next run. A reply cut off, repeating itself or still writing after 25 min → those pages are asked again in two halves (each half transcribes only questions that start on its pages, sees the next page to finish one, and gets the marks before it). Finished parts are kept in `raw/.parts/`, so a stopped run never asks for them again. The run stops on Google's daily limit or `--max-requests N`.
- Test, halfyearly 2023 tirupathur_2 (4 pages) vs Sonnet: 46/46 questions; marks, types and chapters all match; 2 requests (one a busy retry); 382 s, mostly waiting before Gemini started. Of 5 Tamil word differences checked against the scan, Sonnet was right in 3 and Gemini in 2 (Gemini drops a pulli or swaps a word; Sonnet misreads some). Gemini flagged 0 "unclear" (Sonnet 4); the prompt now asks it to flag misprints it corrects, but this hasn't been checked yet. Earlier, the small paper via the CLI: 23/23, all 175 Tamil words matched.
- Results: `question_bank/raw_gemini_test/api/`; `api_chunks/` = the same paper at 2 pages per request (still running when this was written).
- Problems left: Google's free `gemini-3.8-flash` was overloaded on 27 Nov (many 503s; 4–5 min before it starts answering). Daily limit not seen; third-party sites say ~20 requests/day for Flash on the free tier, so 440 papers would take 22+ days. Resets at midnight Pacific (13:30 IST). Used on 27 Nov: 15 API requests (busy errors counted too) + ~4 via the CLI.

## Next
1. Rerun the small paper (`--out question_bank/raw_gemini_test/api`, compare with `raw/005a49a11111.json`, check "unclear" flags). Check `api_chunks/` against `api/f1807d74fe37.json`.
2. Try one lighter model that may be less busy or have a higher daily limit (e.g. `--model gemini-3.5-flash-lite`, 1 request): the daily limit decides how long 440 papers take.
3. After the user's OK, each day: `zsh -ic 'python3 question_bank/extract.py --plan question_bank/clusters_tamil.json --max-requests 18'`, then `python3 question_bank/build_bank.py --medium tamil`, then check the review list.
4. Then English medium (the English textbook still needs downloading), step 4 planner, step 5 LuaLaTeX generator (needs a LuaLaTeX install; ask first), step 6 AI brain (Ollama local + Gemini).

## Rules learnt
- Replies: max 4 lines.
- No paid or bulk Claude runs. Check usage, ask first, and prefer a free option.
- Don't leave tasks for the user; do them. Never bypass bot checks.
- When calling `claude -p`, always pass `--strict-mcp-config --mcp-config '{"mcpServers":{}}' --safe-mode --no-session-persistence`. Otherwise the claude.ai connectors add about 350k tokens to every call.

## Update 28 Nov 2026: Tamil bank built
- All Tamil papers were read with free `gemini-3.5-flash-lite` (now the default in config.yaml): 439/440 papers, about 10–20 s each.
- The parser repairs unescaped LaTeX backslashes. Broken replies are kept in `raw/.bad_old` and `raw/.parts_bad`.
- `build_bank.py --medium tamil` → `questions.json`: 4,822 Tamil + 874 English questions (the English ones come from bilingual papers).
  - 1,161 match textbook exercises, 2,127 appeared in 2+ papers.
  - 277 need review in `review_tamil.json`, mostly odd marks (3, 6, 7, 10, 15) from non-standard tests.
- Next: English medium (download the English textbook, triage + extract the English papers with flash-lite), then step 4 planner.

## Update 28 Nov 2026, night: English in progress (stopped for the night)
- English textbook: `textbook/maths10_english.pdf` (352 pages, from Drive via kalvisri). Exercises done: 627 questions in `textbook/exercises_english.json`.
- English papers: the triage step was skipped (not worth one request per file). The plan is `question_bank/clusters_english.json` (886 files). About 40–60 have been read so far.
- Gemini free limit: 500 requests/day **per model**; it resets at 13:30 IST. Use `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite` (both tested good) for about 1,000/day. `config.yaml` currently says 3.1-flash-lite.
- To resume: `zsh -ic 'python3 -u question_bank/extract.py --plan question_bank/clusters_english.json --workers 4'`. Then run the same with `--model gemini-3.5-flash-lite`. Then `python3 question_bank/build_bank.py --medium english`. Pair the Tamil and English questions after that.
