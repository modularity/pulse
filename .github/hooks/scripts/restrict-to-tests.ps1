# .github/hooks/scripts/restrict-to-tests.ps1
#
# PreToolUse hook – enforces that write operations only target files
# inside the tests/ directory. Intended to guard the Test Guardian agent
# from accidentally modifying source or config files.
#
# Input:  JSON on stdin (PreToolUse hook payload)
# Output: JSON on stdout with hookSpecificOutput.permissionDecision

$ErrorActionPreference = 'Stop'

# ── Read stdin ───────────────────────────────────────────────────────────────

$raw = $input | Out-String
if (-not $raw.Trim()) {
    $raw = [Console]::In.ReadToEnd()
}

# ── Output helpers ───────────────────────────────────────────────────────────

function Write-Allow {
    Write-Output '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}'
}

function Write-Deny {
    param([string]$FilePath)
    $reason = "Test Guardian may only edit files inside tests/. Blocked: $FilePath"
    [ordered]@{
        hookSpecificOutput = [ordered]@{
            hookEventName             = 'PreToolUse'
            permissionDecision        = 'deny'
            permissionDecisionReason  = $reason
        }
    } | ConvertTo-Json -Depth 5 -Compress | Write-Output
}

# ── Parse payload ─────────────────────────────────────────────────────────────

try {
    $payload = $raw | ConvertFrom-Json
} catch {
    # Unparseable input – allow rather than block blindly.
    Write-Allow
    exit 0
}

# ── Filter: only intercept write operations ───────────────────────────────────

# All known names for single- and multi-replace/edit write tools.
# Multiple name variants are included because the Copilot runtime may deliver
# different tool_name values across versions (e.g. multi_replace vs
# multiReplaceStringInFile). The defence-in-depth regex below catches any
# future variants not yet in this list.
$writeTool = @(
    'edit', 'create', 'write', 'create_file', 'edit_file',
    'str_replace_editor',
    'replace_string_in_file',
    'multi_replace_string_in_file', 'multi_replace', 'multi_edit',
    'multiReplaceStringInFile', 'multiedit'
)
$toolName  = $payload.tool_name

# Defence-in-depth: also match multi-replace/edit name variants not in $writeTool.
$isWriteTool = ($toolName -in $writeTool) -or ($toolName -imatch '^multi.*(replace|edit)')
if (-not $isWriteTool) {
    Write-Allow
    exit 0
}

# ── Extract target file path ──────────────────────────────────────────────────

$toolInput = $payload.tool_input
$filePath  = $toolInput.filePath `
             ?? $toolInput.path `
             ?? $toolInput.file `
             ?? $toolInput.target_file

if (-not $filePath) {
    # No recognisable path field; allow rather than block blindly.
    Write-Allow
    exit 0
}

# Normalize directory separators to forward slashes.
$normalized = $filePath -replace '\\', '/'

# Collapse /../ and /./ segments to prevent path-traversal bypasses.
# Uses a simple stack approach that works identically on all platforms.
$raw_segments = $normalized -split '/'
$stack = [System.Collections.Generic.List[string]]::new()
foreach ($seg in $raw_segments) {
    if ($seg -eq '.' -or $seg -eq '') { continue }
    if ($seg -eq '..') {
        if ($stack.Count -gt 0) { $stack.RemoveAt($stack.Count - 1) }
        continue
    }
    $stack.Add($seg)
}
$normalized = $stack -join '/'

$segments = $normalized -split '/'

# ── Allowlist: root-level config files the Test Guardian may always write ─────
# Checked by basename before the tests/ path check runs.

$basename = [System.IO.Path]::GetFileName($normalized)
if ($basename -in @('.gitignore', '.editorconfig')) {
    Write-Allow
    exit 0
}
# ── Decision ───────────────────────────────────────────────────────────────────

# Absolute paths (C:/…/tests/file.py): allow if a 'tests' segment exists
# with at least one more segment after it.
# Relative paths (tests/file.py): first segment must be 'tests'.
$isTests = $false
for ($i = 0; $i -lt $segments.Count - 1; $i++) {
    if ($segments[$i] -eq 'tests') { $isTests = $true; break }
}

if ($isTests) {
    Write-Allow
} else {
    Write-Deny -FilePath $normalized
}