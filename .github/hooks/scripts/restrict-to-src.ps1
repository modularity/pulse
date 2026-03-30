# .github/hooks/scripts/restrict-to-src.ps1
#
# PreToolUse hook – blocks write operations that target .github/ config
# directories. Intended to guard the implementation agent from accidentally
# modifying agent definitions, workflow files, or hook scripts.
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
    $reason = "Implementation agent may not edit .github/ config directories. Blocked: $FilePath"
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
#
# NOTE – Known limitation: shell writes via run_in_terminal are outside the
# scope of PreToolUse hooks. A call such as:
#   echo "..." > .github/copilot-instructions.md
#   Set-Content .github/hooks/scripts/restrict-to-src.ps1 -Value "..."
# is never evaluated here because PreToolUse hooks receive tool-call events,
# not shell I/O. This limitation is inherent to the hook mechanism and cannot
# be addressed in this script.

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

# Diagnostic: log the actual tool_name value to aid debugging of bypass cases.
# Set the environment variable HOOK_DEBUG=1 to enable this output.
if ($env:HOOK_DEBUG) {
    Write-Warning "restrict-to-src: tool_name received = '$toolName'"
}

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

# ── Decision ───────────────────────────────────────────────────────────────────

# Deny list: protected .github/ subdirectories.
# Any path whose first two segments match .github/<protected> is blocked.
# Paths not matching the deny list are allowed (fail-open for new files).
$deniedSubdirs = @('agents','hooks','workflows','skills','instructions','policies','acl')

# Find the index of the '.github' segment (supports both relative and absolute paths).
$githubIdx = -1
for ($i = 0; $i -lt $segments.Count; $i++) {
    if ($segments[$i] -eq '.github') { $githubIdx = $i; break }
}

if ($githubIdx -ge 0 -and ($githubIdx + 1) -lt $segments.Count) {
    $subdir = $segments[$githubIdx + 1]
    if ($subdir -in $deniedSubdirs) {
        Write-Deny -FilePath $normalized
        exit 0
    }
    # Gap 2: deny writes to files placed directly inside .github/ with no
    # subdirectory (e.g. copilot-instructions.md, CODEOWNERS, dependabot.yml).
    # Detects filenames by checking for a file-extension pattern at the end of
    # the segment (e.g. ".md", ".yml", ".json"). A bare word without an
    # extension (e.g. a subdirectory like "compliance") is left to the
    # fail-open default.
    if (($githubIdx + 2) -eq $segments.Count -and $subdir -match '\.[a-zA-Z0-9]+$') {
        Write-Deny -FilePath $normalized
        exit 0
    }
}

Write-Allow
