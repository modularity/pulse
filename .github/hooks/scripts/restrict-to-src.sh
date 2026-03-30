#!/usr/bin/env bash
# .github/hooks/scripts/restrict-to-src.sh
#
# PreToolUse hook – blocks write operations that target .github/ config
# directories. Intended to guard the implementation agent from accidentally
# modifying agent definitions, workflow files, or hook scripts.
#
# Input:  JSON on stdin (PreToolUse hook payload)
# Output: JSON on stdout with hookSpecificOutput.permissionDecision
#
# No external dependencies required — uses grep/sed/printf only.

set -euo pipefail

INPUT=$(cat)

# ── Output helpers ──────────────────────────────────────────────────────────

allow() {
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}\n'
}

deny() {
    local file_path="$1"
    # Escape backslashes and double quotes for safe JSON string embedding.
    local escaped_path
    escaped_path=$(printf '%s' "$file_path" | sed 's/\\/\\\\/g; s/"/\\"/g')
    local reason="Implementation agent may not edit .github/ config directories. Blocked: ${escaped_path}"
    printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$reason"
}

# ── Parse tool name ─────────────────────────────────────────────────────────

TOOL_NAME=$(printf '%s' "$INPUT" | grep -o '"tool_name":[[:space:]]*"[^"]*"' | cut -d'"' -f4) || true
TOOL_NAME="${TOOL_NAME:-}"

if [ -z "$TOOL_NAME" ]; then
    allow
    exit 0
fi

# Only intercept write operations; let reads and searches through unchanged.
#
# NOTE – Known limitation: shell writes via run_in_terminal are outside the
# scope of PreToolUse hooks. A call such as:
#   echo "..." > .github/copilot-instructions.md
#   tee .github/hooks/scripts/restrict-to-src.ps1 <<< "..."
# is never evaluated here because PreToolUse hooks receive tool-call events,
# not shell I/O. This limitation is inherent to the hook mechanism and cannot
# be addressed in this script.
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

FILE_PATH=""
for field in filePath path file target_file; do
    FILE_PATH=$(printf '%s' "$INPUT" | grep -o "\"${field}\":[[:space:]]*\"[^\"]*\"" | cut -d'"' -f4) || true
    if [ -n "$FILE_PATH" ]; then
        break
    fi
done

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

# ── Decision ─────────────────────────────────────────────────────────────────

# Deny list: protected .github/ subdirectories.
# Any path whose .github/ segment is immediately followed by a protected subdir
# is blocked. All other paths are allowed (fail-open for new files).
#
# Protected subdirs: agents, hooks, workflows, skills, instructions, policies, acl

is_denied() {
    local path="$1"
    # Strip leading slash for uniform handling.
    local rel="${path#/}"
    # Remove any prefix up to and including the first '.github/' component so
    # that both relative (.github/hooks/…) and absolute/nested paths
    # (/repo/.github/hooks/…) are reduced to just "<subdir>/…".
    local after_github="${rel#*.github/}"
    if [ "$after_github" = "$rel" ]; then
        # Path does not contain .github/ at all; allow.
        return 1
    fi
    # Extract the first segment after .github/ — that is the protected subdir name.
    local subdir="${after_github%%/*}"
    case "$subdir" in
        agents|hooks|workflows|skills|instructions|policies|acl) return 0 ;;
    esac
    # Gap 2: deny writes to files placed directly inside .github/ with no
    # subdirectory (e.g. copilot-instructions.md, CODEOWNERS, dependabot.yml).
    # Detects filenames by checking for a file-extension pattern at the end of
    # the segment (e.g. ".md", ".yml", ".json"). A bare word without an
    # extension (e.g. a subdirectory like "compliance") is left to the
    # fail-open default.
    if [ "$after_github" = "$subdir" ] && [[ "$subdir" =~ \.[a-zA-Z0-9]+$ ]]; then
        return 0
    fi
    return 1
}

if is_denied "$NORMALIZED"; then
    deny "$NORMALIZED"
else
    allow
fi
