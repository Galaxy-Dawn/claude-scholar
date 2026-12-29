# Claude-Mem Workflow & Transport Reference

[Claude-Mem](https://github.com/thedotmack/claude-mem) (`Apache-2.0`) stores cross-session observations locally in SQLite/FTS5 and serves them over a loopback HTTP worker (`http://127.0.0.1:37777`) or MCP.

Use the active binding's `project_id` across directories. If there is no single active binding, obtain an explicit project ID from the user. Discard rows without a matching project. Unlabelled timeline and semantic summaries supply candidate IDs only. The batch response must match the requested project and IDs before it enters the context.

## Verified Worker HTTP Routes (`http://127.0.0.1:37777`)

| Step | Method & Path | Purpose | Key Rules |
|---|---|---|---|
| Probe | `GET /api/health` | Worker liveness check | Exempt from local token; return offline status if unreachable |
| Step 1 | `GET /api/search?format=json` | Index search (`query`, `project`, `type`, `limit`, `format=json`) | Always pass non-empty `project` and filter returned rows |
| Step 1b | `POST /api/context/semantic` | Semantic fallback (`{ q, project, limit, format: "index" }`) | Invoke **only** when `len(query.strip()) >= 3` |
| Step 2 | `GET /api/timeline` | Chronological window (`project`, `depth_before`, `depth_after`) | Pass `anchor` **or** `query` (mutually exclusive) |
| Step 3 | `POST /api/observations/batch` | Full observation fetch (`{ ids, project, countAccess: false, limit }`) | Always pass `countAccess: false`; handle list or `{ observations }` |
| Opt-in Write | `POST /api/memory/save` | Explicit save (`{ text, title?, project, metadata?, cwd? }`) | Never auto-call silently; strip `<private>...</private>` & secrets |

### Client Security Invariants

- Send `User-Agent: claude-mem-claude-scholar/0.1.0`.
- When `CLAUDE_MEM_TOKEN` (or `--token`) is set, send `X-Claude-Mem-Token` and `Authorization: Bearer <token>`.
- Never emit browser `Origin`, `Referer`, or `Sec-Fetch-*` headers.
- Restrict worker URLs to loopback (`127.0.0.1`, `localhost`, `::1`).
- Fail closed on empty/whitespace `project` and defensively filter read results by `project`.

## Pinned MCP Transports (Optional)

### Local stdio MCP (Zero API Key for Local Reads)

Initialize local hooks/worker once with `npx claude-mem install`, then configure:

```json
{
  "mcpServers": {
    "claude-mem": {
      "command": "npx",
      "args": ["-y", "claude-mem@17.18.1", "mcp"]
    }
  }
}
```

Requirements: `Node ^20.19.0 || >=22.12.0` and `Bun >=1.2.16`. Local SQLite/FTS5 MCP reads require no API key.

### Hosted Streamable-HTTP MCP (Opt-In)

For cloud sync across machines, clients supporting OAuth 2.1 PKCE + RFC 7591 dynamic client registration can connect to:

- `https://cmem.ai/api/mcp` (registration at `https://cmem.ai/oauth/register`; no static API keys).
