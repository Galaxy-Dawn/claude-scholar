---
name: claude-mem
description: Recall or save cross-session project observations using the local Claude-Mem worker (3-step progressive disclosure).
tags: [Memory, Search, Workflow]
---

# /claude-mem

Use the `claude-mem` skill and its Python helper at `${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py`.

1. Probe local worker health:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" health
```

2. Run 3-step progressive disclosure recall for the active project:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" recall --project "$(basename "$PWD")" --query "<topic>" --limit 5
```

3. Only when explicitly requested by the user, persist a durable note with `--confirm`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/claude-mem/scripts/claude_mem.py" save --project "$(basename "$PWD")" --title "<title>" --text "<summary>" --confirm
```
