#!/usr/bin/env python3
"""Claude-Mem HTTP worker client for Claude Scholar.

Uses only Python 3 standard library modules and talks exclusively to the
verified local Claude-Mem worker API (default http://127.0.0.1:37777) with
3-step progressive disclosure (search -> timeline -> get_observations) and
opt-in durable saves.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_WORKER_URL = "http://127.0.0.1:37777"
USER_AGENT = "claude-mem-claude-scholar/0.1.0"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_PRIVATE_PASSES = 64

_PRIVATE_INNER_RE = re.compile(
    r"<private(?:\s[^>]*)?>(?:(?!</?private\b).)*?</private>",
    re.IGNORECASE | re.DOTALL,
)
_PRIVATE_UNCLOSED_RE = re.compile(r"<private\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
_PRIVATE_CLOSE_RE = re.compile(r"</private>", re.IGNORECASE)

_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    re.IGNORECASE,
)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (_PEM_BLOCK_RE, "[REDACTED_PRIVATE_KEY]"),
    (_BEARER_RE, "Bearer [REDACTED]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bxox[bpas]-[0-9A-Za-z-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
)
_CLOSING_CONTEXT_RE = re.compile(r"</claude-mem-context>", re.IGNORECASE)
_OBS_ID_RE = re.compile(r"#(\d+)\b")


def validate_worker_url(worker_url: str) -> str:
    raw = (worker_url or DEFAULT_WORKER_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("worker_url must use http or https scheme")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"worker_url host must be loopback (127.0.0.1, localhost, or ::1), got {host!r}"
        )
    if parsed.username or parsed.password:
        raise ValueError("worker_url must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("worker_url must not contain query or fragment components")
    return raw


def require_project(project: str | None) -> str:
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-empty string")
    return project.strip()


def sanitize_text(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    cleaned = text
    for _ in range(MAX_PRIVATE_PASSES):
        updated = _PRIVATE_INNER_RE.sub("", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    # Fail closed on any unclosed <private...> tag by stripping through end-of-string,
    # then drop any stray closing </private> markers.
    cleaned = _PRIVATE_UNCLOSED_RE.sub("", cleaned)
    cleaned = _PRIVATE_CLOSE_RE.sub("", cleaned)
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_value(value: Any) -> Any:
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        return {
            (sanitize_text(k) if isinstance(k, str) else k): sanitize_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_value(item) for item in value]
    return value


def build_headers(token: str | None = None, *, has_body: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if has_body:
        headers["Content-Type"] = "application/json; charset=utf-8"
    cleaned_token = (token or "").strip()
    if cleaned_token:
        headers["X-Claude-Mem-Token"] = cleaned_token
        headers["Authorization"] = f"Bearer {cleaned_token}"
    # Defensive invariant: never emit browser Origin, Referer, or Sec-Fetch-* headers.
    for forbidden in list(headers):
        low = forbidden.lower()
        if low in ("origin", "referer") or low.startswith("sec-fetch-"):
            del headers[forbidden]
    return headers


def _filter_rows_by_project(rows: Any, project: str) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        return []
    kept: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_project = row.get("project")
        if not isinstance(row_project, str) or row_project.strip() != project:
            continue
        kept.append(row)
    return kept


def parse_observation_ids(text: str) -> list[int]:
    ids: list[int] = []
    seen: set[int] = set()
    for match in _OBS_ID_RE.finditer(text or ""):
        oid = int(match.group(1))
        if oid not in seen:
            seen.add(oid)
            ids.append(oid)
    return ids


def format_context_block(project: str, observations: list[dict[str, Any]]) -> str:
    safe_project = project.replace('"', "")
    lines = [f'<claude-mem-context project="{safe_project}">']
    for obs in observations:
        oid = obs.get("id", "?")
        title = _CLOSING_CONTEXT_RE.sub("", str(obs.get("title") or obs.get("type") or "observation"))
        body = _CLOSING_CONTEXT_RE.sub(
            "", str(obs.get("text") or obs.get("narrative") or obs.get("facts") or "")
        )
        lines.append(f"## #{oid}: {title}".strip())
        if body:
            lines.append(body)
    lines.append("</claude-mem-context>")
    return "\n".join(lines)


class _NoWorkerRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The worker and its credentials must stay on the configured loopback endpoint.
        return None


class ClaudeMemClient:
    def __init__(
        self,
        worker_url: str | None = None,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        env_url = os.environ.get("CLAUDE_MEM_WORKER_URL", DEFAULT_WORKER_URL)
        self.worker_url = validate_worker_url(worker_url or env_url)
        self.token = (token if token is not None else os.environ.get("CLAUDE_MEM_TOKEN", "")).strip() or None
        self.timeout = float(timeout)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoWorkerRedirects())

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any] | list[Any], int | None, str | None]:
        url = f"{self.worker_url}{path}"
        if params:
            filtered_params = {k: v for k, v in params.items() if v is not None}
            if filtered_params:
                url = f"{url}?{urllib.parse.urlencode(filtered_params)}"

        data = None
        has_body = payload is not None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        headers = build_headers(self.token, has_body=has_body)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        # Ensure urllib does not attach forbidden browser headers.
        for key in list(req.headers):
            low = key.lower()
            if low in ("origin", "referer") or low.startswith("sec-fetch-"):
                req.remove_header(key)

        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                status = getattr(resp, "status", 200)
                raw = resp.read().decode("utf-8", errors="replace")
                if not (200 <= status < 300):
                    return False, {}, status, f"HTTP {status}"
                if not raw.strip():
                    return True, {}, status, None
                return True, json.loads(raw), status, None
        except urllib.error.HTTPError as exc:
            code, reason = exc.code, exc.reason
            exc.close()
            return False, {}, code, f"HTTP {code}: {reason}"
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return False, {}, None, str(exc)

    def health(self) -> dict[str, Any]:
        ok, data, status, err = self._request_json("GET", "/api/health")
        if not ok:
            return {"ok": False, "offline": True, "status": status, "error": err}
        if isinstance(data, dict):
            return {"ok": True, "offline": False, **data}
        return {"ok": True, "offline": False, "data": data}

    def search(
        self,
        *,
        project: str,
        query: str = "",
        obs_type: str | None = None,
        limit: int = 10,
        use_semantic_fallback: bool = True,
    ) -> dict[str, Any]:
        proj = require_project(project)
        clean_query = query.strip()
        params: dict[str, Any] = {
            "format": "json",
            "project": proj,
            "limit": max(1, int(limit)),
        }
        if clean_query:
            params["query"] = clean_query
        if obs_type:
            params["type"] = obs_type

        ok, data, status, err = self._request_json("GET", "/api/search", params=params)
        if not ok:
            return {
                "ok": False,
                "offline": True,
                "project": proj,
                "query": clean_query,
                "observations": [],
                "sessions": [],
                "prompts": [],
                "semanticIds": [],
                "totalResults": 0,
                "status": status,
                "error": err,
            }

        body = data if isinstance(data, dict) else {}
        observations = _filter_rows_by_project(body.get("observations"), proj)
        sessions = _filter_rows_by_project(body.get("sessions"), proj)
        prompts = _filter_rows_by_project(body.get("prompts"), proj)

        semantic_ids: list[int] = []
        semantic_context = ""
        if use_semantic_fallback and not observations and len(clean_query) >= 3:
            sem_ok, sem_data, _, _ = self._request_json(
                "POST",
                "/api/context/semantic",
                payload={
                    "q": clean_query,
                    "project": proj,
                    "limit": max(1, int(limit)),
                    "format": "index",
                },
            )
            if sem_ok and isinstance(sem_data, dict):
                # Unlabelled summaries can suggest IDs, never material for the prompt.
                if sem_data.get("project") in (None, proj):
                    raw_context = str(sem_data.get("context") or "")
                    semantic_ids = parse_observation_ids(raw_context)[:params["limit"]]
                    if sem_data.get("project") == proj:
                        semantic_context = raw_context

        return {
            "ok": True,
            "offline": False,
            "project": proj,
            "query": clean_query,
            "observations": observations,
            "sessions": sessions,
            "prompts": prompts,
            "semanticIds": semantic_ids,
            "semanticContext": semantic_context,
            "totalResults": len(observations) + len(sessions) + len(prompts),
        }

    def timeline(
        self,
        *,
        project: str,
        anchor: int | None = None,
        query: str | None = None,
        depth_before: int = 3,
        depth_after: int = 3,
    ) -> dict[str, Any]:
        proj = require_project(project)
        has_anchor = anchor is not None
        has_query = isinstance(query, str) and bool(query.strip())
        if has_anchor == has_query:
            raise ValueError("Provide exactly one of anchor or query (mutually exclusive)")

        params: dict[str, Any] = {
            "project": proj,
            "depth_before": max(0, int(depth_before)),
            "depth_after": max(0, int(depth_after)),
        }
        if has_anchor:
            params["anchor"] = int(anchor)  # type: ignore[arg-type]
        else:
            params["query"] = query.strip()  # type: ignore[union-attr]

        ok, data, status, err = self._request_json("GET", "/api/timeline", params=params)
        if not ok:
            return {
                "ok": False,
                "offline": True,
                "project": proj,
                "text": "",
                "ids": [],
                "status": status,
                "error": err,
            }

        text = ""
        if isinstance(data, dict) and data.get("project") in (None, proj):
            content = data.get("content")
            if isinstance(content, list) and content and isinstance(content[0], dict):
                text = str(content[0].get("text") or "")
        return {
            "ok": True,
            "offline": False,
            "project": proj,
            "text": text if isinstance(data, dict) and data.get("project") == proj else "",
            "ids": parse_observation_ids(text),
        }

    def get_observations(
        self,
        *,
        project: str,
        ids: list[int],
        limit: int | None = None,
    ) -> dict[str, Any]:
        proj = require_project(project)
        clean_ids = list(dict.fromkeys(int(i) for i in ids))
        count = len(clean_ids) if limit is None else max(0, min(len(clean_ids), int(limit)))
        if not count:
            return {"ok": True, "offline": False, "project": proj, "observations": []}

        payload: dict[str, Any] = {
            "ids": clean_ids,
            "project": proj,
            "countAccess": False,
            "limit": count,
        }
        ok, data, status, err = self._request_json("POST", "/api/observations/batch", payload=payload)
        if not ok:
            return {
                "ok": False,
                "offline": True,
                "project": proj,
                "observations": [],
                "status": status,
                "error": err,
            }

        raw_rows = data.get("observations") if isinstance(data, dict) else data
        requested = set(clean_ids)
        by_id = {}
        for row in _filter_rows_by_project(raw_rows, proj):
            oid = row.get("id")
            if type(oid) is int and oid in requested:
                by_id.setdefault(oid, row)
        observations = [by_id[oid] for oid in clean_ids if oid in by_id][:count]
        return {
            "ok": True,
            "offline": False,
            "project": proj,
            "observations": observations,
        }

    def recall(
        self,
        *,
        project: str,
        query: str,
        limit: int = 5,
        depth_before: int = 2,
        depth_after: int = 2,
    ) -> dict[str, Any]:
        proj = require_project(project)
        search_res = self.search(
            project=proj,
            query=query,
            limit=limit,
            use_semantic_fallback=True,
        )
        if search_res.get("offline"):
            return {
                "ok": False,
                "offline": True,
                "project": proj,
                "query": query.strip(),
                "observations": [],
                "timeline": "",
                "contextBlock": format_context_block(proj, []),
                "error": search_res.get("error"),
            }

        ids: list[int] = []
        for obs in search_res["observations"]:
            if type(obs.get("id")) is int and obs["id"] not in ids:
                ids.append(obs["id"])
        for oid in search_res.get("semanticIds", []):
            if oid not in ids:
                ids.append(oid)

        timeline_text = ""
        if ids:
            tl = self.timeline(
                project=proj,
                anchor=ids[0],
                depth_before=depth_before,
                depth_after=depth_after,
            )
            timeline_text = tl.get("text", "")
            for oid in tl.get("ids", []):
                if oid not in ids and len(ids) < max(1, int(limit)):
                    ids.append(oid)

        batch = self.get_observations(
            project=proj,
            ids=ids[: max(1, int(limit))],
            limit=max(1, int(limit)),
        )
        observations = batch.get("observations", [])
        return {
            "ok": batch["ok"],
            "offline": bool(batch.get("offline")),
            **({"error": batch.get("error")} if not batch["ok"] else {}),
            "project": proj,
            "query": query.strip(),
            "observations": observations,
            "timeline": timeline_text,
            "contextBlock": format_context_block(proj, observations),
        }

    def save_memory(
        self,
        *,
        project: str,
        text: str,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        proj = require_project(project)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")

        clean_text = sanitize_text(text).strip()
        if not clean_text:
            raise ValueError("text is empty after private/secret redaction")

        payload: dict[str, Any] = {
            "project": proj,
            "text": clean_text,
        }
        if title is not None and title.strip():
            clean_title = sanitize_text(title).strip()
            if clean_title:
                payload["title"] = clean_title
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("metadata must be a JSON object")
            payload["metadata"] = sanitize_value(metadata)
        if cwd is not None and cwd.strip():
            payload["cwd"] = cwd.strip()

        ok, data, status, err = self._request_json("POST", "/api/memory/save", payload=payload)
        if not ok:
            return {
                "ok": False,
                "offline": True,
                "saved": False,
                "project": proj,
                "status": status,
                "error": err,
            }
        return {
            "ok": True,
            "offline": False,
            "saved": True,
            "project": proj,
            "response": data,
        }


def _parse_id_args(raw_ids: list[str]) -> list[int]:
    result: list[int] = []
    for item in raw_ids:
        for part in item.split(","):
            stripped = part.strip()
            if stripped:
                result.append(int(stripped))
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claude_mem.py",
        description=(
            "Progressive-disclosure memory client for the local Claude-Mem worker "
            "(http://127.0.0.1:37777)."
        ),
    )
    parser.add_argument(
        "--worker-url",
        default=None,
        help="Loopback worker URL (default: $CLAUDE_MEM_WORKER_URL or http://127.0.0.1:37777)",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Optional local worker token (default: $CLAUDE_MEM_TOKEN)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS})",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="Probe local worker /api/health")

    p_search = sub.add_parser("search", help="Step 1: index search (+ semantic fallback if len >= 3)")
    p_search.add_argument("--project", required=True, help="Project name (required, non-empty)")
    p_search.add_argument("--query", default="", help="Search query")
    p_search.add_argument("--type", dest="obs_type", default=None, help="Optional observation type")
    p_search.add_argument("--limit", type=int, default=10, help="Max results (default: 10)")
    p_search.add_argument("--no-semantic", action="store_true", help="Disable /api/context/semantic fallback")

    p_tl = sub.add_parser("timeline", help="Step 2: chronological timeline around anchor XOR query")
    p_tl.add_argument("--project", required=True, help="Project name (required, non-empty)")
    p_tl.add_argument("--anchor", type=int, default=None, help="Anchor observation ID")
    p_tl.add_argument("--query", default=None, help="Anchor query (mutually exclusive with --anchor)")
    p_tl.add_argument("--depth-before", type=int, default=3, help="Entries before anchor (default: 3)")
    p_tl.add_argument("--depth-after", type=int, default=3, help="Entries after anchor (default: 3)")

    p_obs = sub.add_parser("observations", help="Step 3: fetch full observations with countAccess=false")
    p_obs.add_argument("--project", required=True, help="Project name (required, non-empty)")
    p_obs.add_argument("--ids", nargs="+", required=True, help="Observation IDs (space or comma separated)")
    p_obs.add_argument("--limit", type=int, default=None, help="Max observations")

    p_recall = sub.add_parser("recall", help="Run 3-step progressive disclosure pipeline")
    p_recall.add_argument("--project", required=True, help="Project name (required, non-empty)")
    p_recall.add_argument("--query", required=True, help="Recall query")
    p_recall.add_argument("--limit", type=int, default=5, help="Max observations (default: 5)")
    p_recall.add_argument("--depth-before", type=int, default=2, help="Timeline depth before (default: 2)")
    p_recall.add_argument("--depth-after", type=int, default=2, help="Timeline depth after (default: 2)")

    p_save = sub.add_parser("save", help="Opt-in durable memory save (redacts <private> and secrets)")
    p_save.add_argument("--project", required=True, help="Project name (required, non-empty)")
    p_save.add_argument("--text", required=True, help="Memory text to store")
    p_save.add_argument("--title", default=None, help="Optional short title")
    p_save.add_argument("--metadata", default=None, help="Optional JSON object metadata")
    p_save.add_argument("--cwd", default=None, help="Optional working directory")
    p_save.add_argument(
        "--confirm",
        action="store_true",
        help="Explicit opt-in confirmation flag required for writes",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        client = ClaudeMemClient(
            worker_url=args.worker_url,
            token=args.token,
            timeout=args.timeout,
        )
        if args.command == "health":
            result = client.health()
        elif args.command == "search":
            result = client.search(
                project=args.project,
                query=args.query,
                obs_type=args.obs_type,
                limit=args.limit,
                use_semantic_fallback=not args.no_semantic,
            )
        elif args.command == "timeline":
            result = client.timeline(
                project=args.project,
                anchor=args.anchor,
                query=args.query,
                depth_before=args.depth_before,
                depth_after=args.depth_after,
            )
        elif args.command == "observations":
            result = client.get_observations(
                project=args.project,
                ids=_parse_id_args(args.ids),
                limit=args.limit,
            )
        elif args.command == "recall":
            result = client.recall(
                project=args.project,
                query=args.query,
                limit=args.limit,
                depth_before=args.depth_before,
                depth_after=args.depth_after,
            )
        elif args.command == "save":
            if not args.confirm:
                raise ValueError("save requires explicit --confirm flag (opt-in writes only)")
            meta = json.loads(args.metadata) if args.metadata else None
            result = client.save_memory(
                project=args.project,
                text=args.text,
                title=args.title,
                metadata=meta,
                cwd=args.cwd,
            )
        else:
            raise ValueError(f"Unknown command: {args.command}")
    except (ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
