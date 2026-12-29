---
name: claude-mem
description: Recall prior research decisions, debugging findings, and experiment history across sessions via Claude-Mem's local worker or MCP server, and save opt-in durable observations. Use when the user asks to recall past session memory, check prior decisions, or store a reusable project note in Claude-Mem.
---

# Claude-Mem Cross-Session Memory

Use this skill when the user wants persistent cross-session recall or opt-in saving via [Claude-Mem](https://github.com/thedotmack/claude-mem), complementary to the per-project Obsidian vault (`obsidian-project-kb-core`).

Use the active binding's `project_id` across directories. If there is no single active binding, obtain an explicit project ID from the user. Discard rows without a matching project. Unlabelled timeline and semantic summaries supply candidate IDs only. The batch response must match the requested project and IDs before it enters the context.

## Progressive Disclosure Workflow

Follow the 3-step workflow so only high-signal observations enter the context window:

1. **Discover index IDs (`search`)** — run `scripts/claude_mem.py search --project "<project>" --query "<topic>"` (calls `GET /api/search?format=json`, falling back to `POST /api/context/semantic` only when `len(query.strip()) >= 3` and index hits are empty).
2. **Inspect chronological context (`timeline`)** — run `scripts/claude_mem.py timeline --project "<project>" --anchor <id>` (use `--anchor` or `--query`, never both).
3. **Fetch full observations (`observations`)** — run `scripts/claude_mem.py observations --project "<project>" --ids <id1> <id2>` (always sends `countAccess: false` and filters results by `project`).

For convenience, run the 3-step pipeline in one command:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" \
  recall --project "<project>" --query "<topic>" --limit 5
```

## Opt-In Save & Privacy Boundaries

- **Never auto-save silently** on every chat turn. Call `save` only when the user explicitly asks to persist a finding, decision, or fix.
- Always pass `--confirm` and a non-empty `--project` name:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" \
  save --project "<project>" --title "<short title>" --text "<observation>" --confirm
```

- The helper strips nested `<private>...</private>` blocks iteratively and redacts case-insensitive `Bearer` tokens, API keys (`sk-...`, `ghp_...`, `gho_...`, `AIza...`, `AKIA...`, `xox...`), and PEM private key blocks across `text`, `title`, and `metadata` before sending to `POST /api/memory/save`.
- If the local worker (`http://127.0.0.1:37777`) is offline, the script degrades gracefully (`"offline": true`, exit `0`); continue working from repository files and the bound Obsidian knowledge base.

See [the workflow and MCP transport guide](references/CLAUDE-MEM-WORKFLOW.md) for verified routes and pinned MCP client setup.
