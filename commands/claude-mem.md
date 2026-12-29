---
name: claude-mem
description: Recall or save cross-session project observations using the local Claude-Mem worker (3-step progressive disclosure).
tags: [Memory, Search, Workflow]
---

# /claude-mem

Use the `claude-mem` skill and its Python helper at `${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py`.

Use the active binding's `project_id` for `PROJECT_ID`. Check the repository binding with `project_kb.py detect --cwd "$PWD"` from the `obsidian-project-kb-core` skill. If the binding is missing, inactive or ambiguous, ask the user for an explicit project ID before reading or writing. Never infer the ID from a folder name. Pass the same ID to every step, even when working in a subdirectory.

1. Check whether the local worker is available.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" health
```

2. Set `PROJECT_ID` to the selected identifier in the shell and recall observations for that project.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" recall --project "$PROJECT_ID" --query "<topic>" --limit 5
```

3. Only when explicitly requested by the user, persist a durable note with `--confirm`.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" save --project "$PROJECT_ID" --title "<title>" --text "<summary>" --confirm
```
