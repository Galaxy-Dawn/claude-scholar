#!/bin/bash
# extract-yaml.sh - Extract YAML frontmatter from SKILL.md files
# Part of skill-quality-reviewer

# Usage: ./extract-yaml.sh <path-to-skill>
# Example: ./extract-yaml.sh ~/.kimi-code/skills/git-workflow

set -euo pipefail

# Check if path provided
if [ $# -eq 0 ]; then
    echo "Usage: $0 <path-to-skill>"
    echo "Example: $0 ~/.kimi-code/skills/git-workflow"
    exit 1
fi

SKILL_PATH="$1"
SKILL_FILE="${SKILL_PATH}/SKILL.md"

# Check if SKILL.md exists
if [ ! -f "$SKILL_FILE" ]; then
    echo "Error: SKILL.md not found at ${SKILL_FILE}"
    exit 1
fi

# Extract only the first YAML frontmatter block (opening and closing ---, CRLF-safe)
FIRST_LINE=$(head -n 1 "$SKILL_FILE" | tr -d '\r')
if [ "$FIRST_LINE" != "---" ]; then
    echo "Error: YAML frontmatter opening --- not found in ${SKILL_FILE}" >&2
    exit 1
fi

if ! awk '
    NR == 1 { next }
    { sub(/\r$/, "") }
    /^---$/ { closed = 1; exit }
    { lines[++n] = $0 }
    END {
        if (!closed) exit 1
        for (i = 1; i <= n; i++) print lines[i]
    }
' "$SKILL_FILE"; then
    echo "Error: YAML frontmatter closing --- not found in ${SKILL_FILE}" >&2
    exit 1
fi
