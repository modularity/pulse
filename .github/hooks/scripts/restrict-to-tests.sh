#!/usr/bin/env bash
# .github/hooks/scripts/restrict-to-tests.sh
#
# PreToolUse hook – enforces that write operations only target files
# inside the tests/ directory. Intended to guard the Test Guardian agent
# from accidentally modifying source or config files.
#
# Input:  JSON on stdin (PreToolUse hook payload)
# Output: JSON on stdout with hookSpecificOutput.permissionDecision
#
# Requires: jq  (https://jqlang.github.io/jq/)
#           Falls back to "allow" when jq is unavailable.

set -uo pipefail

INPUT=$(cat)

# ── Output helpers ──────────────────────────────────────────────────────────

allow() {
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}\n'
}

deny() {
    local file_path="$1"
    jq -cn --arg fp "$file_path" '{
        hookSpecificOutput: {
            hookEventName: "PreToolUse",
            permissionDecision: "deny",
            permissionDecisionReason: ("Test Guardian may only edit files inside tests/. Blocked: " + $fp)
        }
    }'
}

# ── Guard: jq required ──────────────────────────────────────────────────────

if ! command -v jq &>/dev/null; then
    # Cannot parse JSON without jq; allow rather than produce a false block.
    allow
    exit 0
fi

# ── Parse tool name ─────────────────────────────────────────────────────────

TOOL_NAME=$(printf '%s' "$INPUT" | jq -r '.tool_name // ""')

# Only intercept write operations; let reads and searches through unchanged.
#
# Multiple name variants for multi-replace/edit are listed because the Copilot
# runtime may deliver different tool_name values across versions.
case "$TOOL_NAME" in
    edit|create|write|create_file|edit_file|str_replace_editor|\
    replace_string_in_file|\
    multi_replace_string_in_file|multi_replace|multi_edit|\
    multiReplaceStringInFile|multiedit)
        ;;
    multi*)
        # Defence-in-depth: catch any future multi-replace/edit variant.
        ;;
    *)
        allow
        exit 0
        ;;
esac

# ── Extract target file path ─────────────────────────────────────────────────
# Try the field names used by the VS Code built-in write tools.

FILE_PATH=$(printf '%s' "$INPUT" | jq -r '
    .tool_input.filePath //
    .tool_input.path //
    .tool_input.file //
    .tool_input.target_file //
    ""
')

if [ -z "$FILE_PATH" ]; then
    # No recognisable path field; allow rather than block blindly.
    allow
    exit 0
fi

# Normalize Windows-style backslashes to forward slashes.
NORMALIZED="${FILE_PATH//\\//}"

# Collapse path-traversal sequences (/../, /./) via realpath --canonicalize-missing
# (does not require the path to exist on disk).
if command -v realpath &>/dev/null; then
    NORMALIZED=$(realpath -m --relative-to=. "$NORMALIZED" 2>/dev/null || printf '%s' "$NORMALIZED")
fi

# ── Allowlist: root-level config files the Test Guardian may always write ────
# Checked by basename before the tests/ path check runs.

BASENAME=$(basename "$NORMALIZED")
case "$BASENAME" in
    .gitignore|.editorconfig)
        allow
        exit 0
        ;;
esac
# ── Decision ─────────────────────────────────────────────────────────────────

# For absolute paths, check whether a /tests/ segment exists.
# For relative paths, require the path to start with tests/.
if [[ "$NORMALIZED" == /* ]]; then
    # Absolute path: allow only if it contains a /tests/ segment.
    if [[ "$NORMALIZED" == */tests/* ]]; then
        allow
    else
        deny "$NORMALIZED"
    fi
else
    # Relative path: must begin with tests/
    if [[ "$NORMALIZED" == tests/* ]]; then
        allow
    else
        deny "$NORMALIZED"
    fi
fi
