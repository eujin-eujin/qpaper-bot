# qpaper MCP server

An MCP server that lets Claude (or any MCP client) search the Class 10 Maths
question bank built by qpaper-bot (5,696 questions, Tamil + English medium).

## Tools
| Tool | What it does |
|---|---|
| `list_chapters` | Chapters with question counts |
| `search_questions` | Filter by words, chapter, marks, medium, type |
| `most_repeated` | Questions that appeared in the most past papers |
| `get_question` | One question with every past paper it came from |
| `build_test` | A test paper from the most repeated questions |

## Setup (macOS)
```bash
cd ~/PycharmProjects/qpaper-bot
python3 -m venv .venv
.venv/bin/pip install -r mcp_server/requirements.txt
```

Add to Claude Desktop → Settings → Developer → Edit Config:
```json
{
  "mcpServers": {
    "qpaper": {
      "command": "<path-to-repo>/.venv/bin/python",
      "args": ["<path-to-repo>/mcp_server/server.py"]
    }
  }
}
```
*(Replace `<path-to-repo>` with the absolute path to your local `qpaper-bot` folder, e.g. `/Users/yourusername/PycharmProjects/qpaper-bot` on macOS or `C:\\Users\\yourusername\\PycharmProjects\\qpaper-bot` on Windows).*
Restart Claude Desktop, then ask: *"Make a 20-mark English test on chapter 3 from the most repeated questions."*
