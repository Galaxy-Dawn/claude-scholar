#!/bin/bash
# Security Guard Hook for Kimi Code CLI (and legacy Kimi CLI)
# Event: PreToolUse
# Purpose: Block catastrophic commands, flag dangerous operations

set -euo pipefail

# Read JSON from stdin
JSON_INPUT=""
if [ -t 0 ]; then
    JSON_INPUT="{}"
else
    JSON_INPUT=$(cat)
fi

DECISION="allow"
REASON=""
CONFIRM_LABEL=""

# Check if a normalized path is equal to or inside a base directory (literal prefix, not regex)
is_within_dir() {
    local target="$1"
    local base="$2"
    if [ -z "$base" ]; then
        return 1
    fi
    # "/" contains every absolute path, for example when Kimi runs from the root of a container.
    if [ "$base" = "/" ]; then
        return 0
    fi
    base="${base%/}"
    case "$target" in
        "$base"|"$base"/*) return 0 ;;
        *) return 1 ;;
    esac
}

# Extract fields using Python (single invocation; NUL-delimited so multiline commands and
# special characters pass through safely on both Linux and macOS Bash 3.2+)
tool_name=""
cwd=""
tool_value=""
_idx=0
while IFS= read -r -d '' _val; do
    case "$_idx" in
        0) tool_name="$_val" ;;
        1) cwd="$_val" ;;
        2) tool_value="$_val" ;;
    esac
    _idx=$((_idx + 1))
done < <(printf '%s' "$JSON_INPUT" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if not isinstance(d, dict):
    sys.exit(0)
tool_name = d.get("tool_name") or ""
ti = d.get("tool_input")
if not isinstance(ti, dict):
    ti = {}
cwd = d.get("cwd") or ""
val = ""
if tool_name in ("Shell", "Bash"):
    val = ti.get("command")
elif tool_name in ("Write", "WriteFile", "Edit", "StrReplaceFile"):
    val = ti.get("path")
    if val is None or val == "":
        val = ti.get("file_path")
if not isinstance(tool_name, str):
    tool_name = ""
if not isinstance(cwd, str):
    cwd = ""
if not isinstance(val, str):
    val = ""
sys.stdout.write(tool_name + "\0" + cwd + "\0" + val + "\0")
' 2>/dev/null)

# === Bash command security check ===
if [ "$tool_name" = "Shell" ] || [ "$tool_name" = "Bash" ]; then
    command="$tool_value"

    # Tier 1: Block — catastrophic commands
    BLOCK_PATTERNS=(
        'rm\s+-rf\s+/($|[[:space:]])'
        'rm\s+--no-preserve-root'
        'dd\s+if=/dev/(zero|random)'
        'mkfs\.'
        'rm\s+(-[a-zA-Z]+\s+)*-[a-zA-Z]*[rf][a-zA-Z]*\s+(--\s+)?/(etc|usr|bin|sbin)(/|[[:space:]]|$)'
        'rm\s+-rf\s+/home/[^/[:space:]]*/?([[:space:]]|$)'
        'rm\s+-rf\s+/Users/[^/[:space:]]*/?([[:space:]]|$)'
    )

    for pattern in "${BLOCK_PATTERNS[@]}"; do
        if printf '%s\n' "$command" | grep -qE "$pattern" 2>/dev/null; then
            DECISION="deny"
            REASON="Catastrophic command detected"
            break
        fi
    done

    # Tier 2: Confirm — dangerous but sometimes legitimate
    if [ "$DECISION" = "allow" ]; then
        if printf '%s\n' "$command" | grep -qE 'git\s+push\s+.*(-f|--force)' 2>/dev/null; then
            CONFIRM_LABEL="git push --force (overwrites remote history)"
        elif printf '%s\n' "$command" | grep -qE 'git\s+reset\s+--hard' 2>/dev/null; then
            CONFIRM_LABEL="git reset --hard (discards all uncommitted changes)"
        elif printf '%s\n' "$command" | grep -qE 'git\s+clean\s+-[a-z]*f' 2>/dev/null; then
            CONFIRM_LABEL="git clean -f (permanently deletes untracked files)"
        elif printf '%s\n' "$command" | grep -qE 'git\s+(checkout|restore)\s+\.' 2>/dev/null; then
            CONFIRM_LABEL="git checkout/restore . (discards all working tree changes)"
        elif printf '%s\n' "$command" | grep -qE 'rm\s+-[rf]' 2>/dev/null; then
            CONFIRM_LABEL="rm -rf (recursive/force delete)"
        elif printf '%s\n' "$command" | grep -qE 'chmod\s+(-R\s+)?777' 2>/dev/null; then
            CONFIRM_LABEL="chmod 777 (world-writable permissions)"
        elif printf '%s\n' "$command" | grep -qE 'npm\s+publish' 2>/dev/null; then
            CONFIRM_LABEL="npm publish (publishes package to registry)"
        elif printf '%s\n' "$command" | grep -qE 'pip\s+upload|twine\s+upload' 2>/dev/null; then
            CONFIRM_LABEL="pip/twine upload (publishes package to PyPI)"
        elif printf '%s\n' "$command" | grep -qE 'docker\s+system\s+prune' 2>/dev/null; then
            CONFIRM_LABEL="docker system prune (removes all unused resources)"
        elif printf '%s\n' "$command" | grep -qiE 'DROP\s+(DATABASE|TABLE)' 2>/dev/null; then
            CONFIRM_LABEL="SQL DROP (destroys database/table)"
        elif printf '%s\n' "$command" | grep -qiE 'DELETE\s+FROM\s+(?!.*WHERE)' 2>/dev/null; then
            CONFIRM_LABEL="DELETE without WHERE (deletes all rows)"
        elif printf '%s\n' "$command" | grep -qiE 'UPDATE\s+\S+\s+SET\s+(?!.*WHERE)' 2>/dev/null; then
            CONFIRM_LABEL="UPDATE without WHERE (updates all rows)"
        elif printf '%s\n' "$command" | grep -qiE 'TRUNCATE\s+TABLE' 2>/dev/null; then
            CONFIRM_LABEL="SQL TRUNCATE (empties entire table)"
        fi
    fi

# === File write security check ===
elif [ "$tool_name" = "Write" ] || [ "$tool_name" = "WriteFile" ] || [ "$tool_name" = "Edit" ] || [ "$tool_name" = "StrReplaceFile" ]; then
    file_path="$tool_value"

    if [ -n "$file_path" ]; then
        # Tier 1: Block — system paths (raw check first; also check resolved path below, including macOS /private/etc)
        SYS_PATH_RE='^/(etc/|private/etc/|usr/bin/|usr/sbin/|bin/|sbin/|System/|dev/|proc/|sys/)'
        if printf '%s\n' "$file_path" | grep -qE "$SYS_PATH_RE" 2>/dev/null; then
            DECISION="deny"
            REASON="Writing to system path denied: $file_path"
        fi

        # Block — outside repo, home, and explicit temp dir
        if [ "$DECISION" = "allow" ]; then
            [ -n "$cwd" ] || cwd="$(pwd)"

            # Find git repo root without printing to stdout
            repo_root="$cwd"
            if repo_root_git=$(git -C "$cwd" rev-parse --show-toplevel 2>/dev/null) && [ -n "$repo_root_git" ]; then
                repo_root="$repo_root_git"
            fi

            home_dir="${HOME:-}"
            tmp_dir="${TMPDIR:-}"

            resolved=""
            norm_tmp_dir=""
            _pidx=0
            while IFS= read -r -d '' _pval; do
                case "$_pidx" in
                    0) resolved="$_pval" ;;
                    1) repo_root="$_pval" ;;
                    2) home_dir="$_pval" ;;
                    3) norm_tmp_dir="$_pval" ;;
                esac
                _pidx=$((_pidx + 1))
            done < <(python3 -c '
import os, sys
cwd, file_path, repo_root, home_dir, tmp_dir = sys.argv[1:6]
resolved = os.path.realpath(os.path.join(cwd, file_path))
norm_repo = os.path.realpath(repo_root)
norm_home = os.path.realpath(home_dir) if home_dir else ""
norm_tmp = os.path.realpath(tmp_dir) if tmp_dir else ""
sys.stdout.write(resolved + "\0" + norm_repo + "\0" + norm_home + "\0" + norm_tmp + "\0")
' "$cwd" "$file_path" "$repo_root" "$home_dir" "$tmp_dir" 2>/dev/null)

            if [ -n "$resolved" ] && printf '%s\n' "$resolved" | grep -qE "$SYS_PATH_RE" 2>/dev/null; then
                DECISION="deny"
                REASON="Writing to system path denied: $file_path"
            fi

            if [ "$DECISION" = "allow" ] && [ -n "$resolved" ]; then
                inside_repo=false
                inside_home=false
                inside_tmp=false

                if is_within_dir "$resolved" "$repo_root"; then
                    inside_repo=true
                fi
                if [ -n "$home_dir" ] && is_within_dir "$resolved" "$home_dir"; then
                    inside_home=true
                fi
                # Explicit absolute paths in /tmp, /private/tmp, or $TMPDIR are treated like
                # home paths outside the repo (confirm, not hard deny), while relative ".."
                # traversals remain denied.
                case "$file_path" in
                    /*)
                        if is_within_dir "$resolved" "/tmp" || is_within_dir "$resolved" "/private/tmp"; then
                            inside_tmp=true
                        elif [ -n "$norm_tmp_dir" ] && [ "$norm_tmp_dir" != "/" ] && is_within_dir "$resolved" "$norm_tmp_dir"; then
                            inside_tmp=true
                        fi
                        ;;
                esac

                if [ "$inside_repo" = "false" ] && [ "$inside_home" = "false" ] && [ "$inside_tmp" = "false" ]; then
                    DECISION="deny"
                    REASON="Path traversal attack detected: resolved path is outside the repository and home directory"
                elif [ "$inside_repo" = "false" ] && [ "$inside_home" = "true" ]; then
                    if [ "$home_dir" = "/" ]; then
                        rel_path="${resolved#/}"
                    else
                        rel_path="${resolved#"$home_dir"/}"
                    fi
                    CONFIRM_LABEL="home directory path outside repo (~/$rel_path)"
                elif [ "$inside_repo" = "false" ] && [ "$inside_tmp" = "true" ]; then
                    CONFIRM_LABEL="temporary directory path outside repo ($resolved)"
                fi
            fi
        fi

        # Tier 2: Confirm — sensitive files
        if [ "$DECISION" = "allow" ]; then
            file_name=$(basename -- "$file_path")

            if printf '%s\n' "$file_name" | grep -qE '^\.env' 2>/dev/null; then
                CONFIRM_LABEL=".env file ($file_name)"
            elif [ "$file_name" = "credentials.json" ] || [ "$file_name" = "key.pem" ] || [ "$file_name" = "key.json" ] || [ "$file_name" = "id_rsa" ]; then
                CONFIRM_LABEL="sensitive file ($file_name)"
            elif printf '%s\n' "$file_path" | grep -qE '\.aws/credentials|\.npmrc' 2>/dev/null; then
                CONFIRM_LABEL="sensitive path ($file_path)"
            fi
        fi
    fi
fi

# === Output decision ===
if [ "$DECISION" = "deny" ]; then
    echo "Error: $REASON" >&2
    exit 2
fi

if [ -n "$CONFIRM_LABEL" ]; then
    python3 -c 'import json,sys; print(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"confirm","permissionDecisionReason":sys.stdin.read().rstrip("\n")}}, separators=(",",":")))' <<< "$CONFIRM_LABEL"
    exit 0
fi

exit 0
