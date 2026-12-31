#!/bin/bash
# Hook Schema Validator
# Validates hooks.json structure and checks for common issues

set -euo pipefail

# Usage
if [ $# -eq 0 ]; then
  echo "Usage: $0 <path/to/hooks.json>"
  echo ""
  echo "Validates hook configuration file for:"
  echo "  - Valid JSON syntax"
  echo "  - Required fields"
  echo "  - Hook type validity"
  echo "  - Matcher patterns"
  echo "  - Timeout ranges"
  exit 1
fi

HOOKS_FILE="$1"

if [ ! -f "$HOOKS_FILE" ]; then
  echo "❌ Error: File not found: $HOOKS_FILE"
  exit 1
fi

echo "🔍 Validating hooks configuration: $HOOKS_FILE"
echo ""

# Check 1: Valid JSON
echo "Checking JSON syntax..."
if ! jq empty "$HOOKS_FILE" 2>/dev/null; then
  echo "❌ Invalid JSON syntax"
  exit 1
fi
echo "✅ Valid JSON"

# Check 2: Root structure
echo ""
echo "Checking root structure..."
if ! jq -e 'type == "object"' "$HOOKS_FILE" >/dev/null 2>&1; then
  echo "❌ Root structure must be a JSON object"
  exit 1
fi

if jq -e 'type == "object" and (.hooks | type == "object")' "$HOOKS_FILE" >/dev/null 2>&1; then
  EVENTS_JQ='.hooks'
else
  EVENTS_JQ='.'
fi

VALID_EVENTS=(
  "SessionStart"
  "Setup"
  "UserPromptSubmit"
  "UserPromptExpansion"
  "PreSkillShellCommand"
  "PreToolUse"
  "PermissionRequest"
  "PermissionDenied"
  "PostToolUse"
  "PostToolUseFailure"
  "PostToolBatch"
  "Notification"
  "MessageDisplay"
  "SubagentStart"
  "SubagentStop"
  "TaskCreated"
  "TaskCompleted"
  "Stop"
  "StopFailure"
  "Interrupt"
  "TeammateIdle"
  "InstructionsLoaded"
  "ConfigChange"
  "CwdChanged"
  "DirectoryAdded"
  "FileChanged"
  "WorktreeCreate"
  "WorktreeRemove"
  "PreCompact"
  "PostCompact"
  "PreModelSwitch"
  "PostModelSwitch"
  "Elicitation"
  "ElicitationResult"
  "SessionEnd"
)

# Events that run prompt hooks, from https://code.claude.com/docs/en/hooks#prompt-based-hooks
PROMPT_EVENTS=" PermissionDenied PermissionRequest PostToolBatch PostToolUse PostToolUseFailure PreToolUse Stop SubagentStop TaskCompleted TaskCreated TeammateIdle UserPromptExpansion UserPromptSubmit "

while IFS= read -r -d '' event; do
  found=false
  for valid_event in "${VALID_EVENTS[@]}"; do
    if [ "$event" = "$valid_event" ]; then
      found=true
      break
    fi
  done

  if [ "$found" = false ]; then
    echo "⚠️  Unknown event type: $event"
  fi
done < <(jq -j "$EVENTS_JQ | keys[] | . + \"\u0000\"" "$HOOKS_FILE")
echo "✅ Root structure valid"

# Check 3: Validate each hook
echo ""
echo "Validating individual hooks..."

error_count=0
warning_count=0

while IFS= read -r -d '' event; do
  event_type=$(jq -r --arg event "$event" "$EVENTS_JQ[\$event] | type" "$HOOKS_FILE")
  if [ "$event_type" != "array" ]; then
    echo "❌ $event: Expected an array of hook entries"
    error_count=$((error_count + 1))
    continue
  fi

  hook_count=$(jq -r --arg event "$event" "$EVENTS_JQ[\$event] | length" "$HOOKS_FILE")

  for ((i=0; i<hook_count; i++)); do
    entry_type=$(jq -r --arg event "$event" --argjson i "$i" "$EVENTS_JQ[\$event][\$i] | type" "$HOOKS_FILE")
    if [ "$entry_type" != "object" ]; then
      echo "❌ $event[$i]: Expected an object"
      error_count=$((error_count + 1))
      continue
    fi

    # Check hooks array exists
    hooks_type=$(jq -r --arg event "$event" --argjson i "$i" "$EVENTS_JQ[\$event][\$i].hooks | type" "$HOOKS_FILE")
    if [ "$hooks_type" = "null" ]; then
      echo "❌ $event[$i]: Missing 'hooks' array"
      error_count=$((error_count + 1))
      continue
    elif [ "$hooks_type" != "array" ]; then
      echo "❌ $event[$i]: 'hooks' must be an array"
      error_count=$((error_count + 1))
      continue
    fi

    # Validate each hook in the array
    hook_array_count=$(jq -r --arg event "$event" --argjson i "$i" "$EVENTS_JQ[\$event][\$i].hooks | length" "$HOOKS_FILE")

    for ((j=0; j<hook_array_count; j++)); do
      hook_obj_type=$(jq -r --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j] | type" "$HOOKS_FILE")
      if [ "$hook_obj_type" != "object" ]; then
        echo "❌ $event[$i].hooks[$j]: Expected an object"
        error_count=$((error_count + 1))
        continue
      fi

      hook_type=$(jq -r --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j].type // empty" "$HOOKS_FILE")

      if [ -z "$hook_type" ]; then
        echo "❌ $event[$i].hooks[$j]: Missing 'type' field"
        error_count=$((error_count + 1))
        continue
      fi

      if [[ " command http mcp_tool prompt agent " != *" $hook_type "* ]]; then
        echo "❌ $event[$i].hooks[$j]: Invalid type '$hook_type' (must be 'command', 'http', 'mcp_tool', 'prompt' or 'agent')"
        error_count=$((error_count + 1))
        continue
      fi

      # Check type-specific fields
      if [ "$hook_type" = "command" ]; then
        hook_command=$(jq -r --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j].command // empty" "$HOOKS_FILE")
        if [ -z "$hook_command" ]; then
          echo "❌ $event[$i].hooks[$j]: Command hooks must have 'command' field"
          error_count=$((error_count + 1))
        else
          # Check for hardcoded paths
          if [[ "$hook_command" == /* ]] && [[ "$hook_command" != *'${CLAUDE_PLUGIN_ROOT}'* ]]; then
            echo "⚠️  $event[$i].hooks[$j]: Hardcoded absolute path detected. Consider using \${CLAUDE_PLUGIN_ROOT}"
            warning_count=$((warning_count + 1))
          fi
        fi
      elif [ "$hook_type" = "http" ]; then
        if ! jq -e --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j].url // empty" "$HOOKS_FILE" >/dev/null; then
          echo "❌ $event[$i].hooks[$j]: HTTP hooks must have 'url' field"
          error_count=$((error_count + 1))
        fi
      elif [ "$hook_type" = "mcp_tool" ]; then
        if ! jq -e --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j] | .server and .tool" "$HOOKS_FILE" >/dev/null; then
          echo "❌ $event[$i].hooks[$j]: MCP tool hooks must have 'server' and 'tool' fields"
          error_count=$((error_count + 1))
        fi
      else
        prompt=$(jq -r --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j].prompt // empty" "$HOOKS_FILE")
        if [ -z "$prompt" ]; then
          echo "❌ $event[$i].hooks[$j]: Prompt and agent hooks must have 'prompt' field"
          error_count=$((error_count + 1))
        fi

        # Check if prompt-based hooks are used on supported events
        if [[ "$PROMPT_EVENTS" != *" $event "* ]]; then
          echo "⚠️  $event[$i].hooks[$j]: Prompt and agent hooks are not supported on $event"
          warning_count=$((warning_count + 1))
        fi
      fi

      # Check timeout
      timeout=$(jq -r --arg event "$event" --argjson i "$i" --argjson j "$j" "$EVENTS_JQ[\$event][\$i].hooks[\$j].timeout // empty" "$HOOKS_FILE")
      if [ -n "$timeout" ] && [ "$timeout" != "null" ]; then
        if ! [[ "$timeout" =~ ^[0-9]+$ ]]; then
          echo "❌ $event[$i].hooks[$j]: Timeout must be a number"
          error_count=$((error_count + 1))
        elif [ "$timeout" -gt 600 ]; then
          echo "⚠️  $event[$i].hooks[$j]: Timeout $timeout seconds is very high (max 600s)"
          warning_count=$((warning_count + 1))
        elif [ "$timeout" -lt 5 ]; then
          echo "⚠️  $event[$i].hooks[$j]: Timeout $timeout seconds is very low"
          warning_count=$((warning_count + 1))
        fi
      fi
    done
  done
done < <(jq -j "$EVENTS_JQ | keys[] | . + \"\u0000\"" "$HOOKS_FILE")

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
if [ $error_count -eq 0 ] && [ $warning_count -eq 0 ]; then
  echo "✅ All checks passed!"
  exit 0
elif [ $error_count -eq 0 ]; then
  echo "⚠️  Validation passed with $warning_count warning(s)"
  exit 0
else
  echo "❌ Validation failed with $error_count error(s) and $warning_count warning(s)"
  exit 1
fi
