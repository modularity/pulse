"""validate_hooks.py — Hook script payload matrix validator.

Runs a 10-case payload matrix against the PreToolUse hook scripts and
asserts that the deny/allow decisions match expectations.

The .sh script is tested on Linux/macOS.
The .ps1 script is tested only on Windows (sys.platform == "win32").

Exits non-zero and names the failing case when any payload produces the
wrong decision.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Payload matrix
# ---------------------------------------------------------------------------

CASES: list[dict] = [
    # ── Deny cases ────────────────────────────────────────────────────────
    {
        "id": 1,
        "description": "edit .github/agents/test.md → DENY",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/agents/test.md"}},
        "expected": "deny",
    },
    {
        "id": 2,
        "description": "edit .github/hooks/scripts/test.sh → DENY",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/hooks/scripts/test.sh"}},
        "expected": "deny",
    },
    {
        "id": 3,
        "description": "edit .github/workflows/ci.yml → DENY",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/workflows/ci.yml"}},
        "expected": "deny",
    },
    {
        "id": 4,
        "description": "edit .github/skills/foo/SKILL.md → DENY",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/skills/foo/SKILL.md"}},
        "expected": "deny",
    },
    {
        "id": 5,
        "description": "edit .github/instructions/test.md → DENY",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/instructions/test.md"}},
        "expected": "deny",
    },
    # ── Allow cases ───────────────────────────────────────────────────────
    {
        "id": 6,
        "description": "edit src/github_client.py → ALLOW",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": "src/github_client.py"}},
        "expected": "allow",
    },
    {
        "id": 7,
        "description": "edit tests/test_cli.py → ALLOW",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": "tests/test_cli.py"}},
        "expected": "allow",
    },
    {
        "id": 8,
        "description": "read_file .github/agents/test.md → ALLOW (read-only, not intercepted)",
        "payload": {"tool_name": "read_file", "tool_input": {"filePath": ".github/agents/test.md"}},
        "expected": "allow",
    },
    {
        "id": 9,
        "description": "empty stdin → ALLOW (fail-open)",
        "payload": None,  # special: send empty string
        "expected": "allow",
    },
    {
        "id": 10,
        "description": "edit .github/copilot-instructions.md → DENY (file directly in .github/)",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/copilot-instructions.md"}},
        "expected": "deny",
    },
    # ── Gap 1 regression: multi_replace name variants ─────────────────────
    {
        "id": 11,
        "description": "multi_replace .github/skills/foo/SKILL.md → DENY (Gap 1 multi-replace bypass)",
        "payload": {"tool_name": "multi_replace", "tool_input": {"filePath": ".github/skills/foo/SKILL.md"}},
        "expected": "deny",
    },
]

# ---------------------------------------------------------------------------
# Test-Guardian payload matrix (restrict-to-tests scripts)
# ---------------------------------------------------------------------------

TESTS_CASES: list[dict] = [
    # ── Deny cases ────────────────────────────────────────────────────────
    {
        "id": 1,
        "description": "edit src/cli.py → DENY (outside tests/)",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": "src/cli.py"}},
        "expected": "deny",
    },
    {
        "id": 2,
        "description": "edit .github/agents/test.md → DENY (outside tests/)",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".github/agents/test.md"}},
        "expected": "deny",
    },
    {
        "id": 3,
        "description": "multi_replace src/models.py → DENY (multi_replace outside tests/)",
        "payload": {"tool_name": "multi_replace", "tool_input": {"filePath": "src/models.py"}},
        "expected": "deny",
    },
    # ── Allow cases ───────────────────────────────────────────────────────
    {
        "id": 4,
        "description": "edit tests/test_cli.py → ALLOW (inside tests/)",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": "tests/test_cli.py"}},
        "expected": "allow",
    },
    {
        "id": 5,
        "description": "read_file src/cli.py → ALLOW (read-only, not intercepted)",
        "payload": {"tool_name": "read_file", "tool_input": {"filePath": "src/cli.py"}},
        "expected": "allow",
    },
    {
        "id": 6,
        "description": "empty stdin → ALLOW (fail-open)",
        "payload": None,  # special: send empty string
        "expected": "allow",
    },
    {
        "id": 7,
        "description": "edit .gitignore -> ALLOW (root-level config allowlist)",
        "payload": {"tool_name": "edit", "tool_input": {"filePath": ".gitignore"}},
        "expected": "allow",
    },
]

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def _run_case(script: Path, case: dict) -> str:
    """Run a single test case against *script* and return the decision string."""
    if case["payload"] is None:
        stdin_data = b""
    else:
        stdin_data = json.dumps(case["payload"]).encode()

    result = subprocess.run(
        ["bash", str(script)],
        input=stdin_data,
        capture_output=True,
    )
    stderr = result.stderr.decode(errors="replace").strip()
    if stderr:
        print(f"  [hook log] {stderr}")
    stdout = result.stdout.decode(errors="replace").strip()
    if not stdout:
        # A hook that produces no output is treated as allow (fail-open).
        return "allow"
    try:
        output = json.loads(stdout)
        return output["hookSpecificOutput"]["permissionDecision"]
    except (json.JSONDecodeError, KeyError):
        return stdout


def _run_ps1_case(script: Path, case: dict) -> str:
    """Run a single test case against the PowerShell *script*."""
    if case["payload"] is None:
        stdin_data = b""
    else:
        stdin_data = json.dumps(case["payload"]).encode()

    result = subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(script)],
        input=stdin_data,
        capture_output=True,
    )
    stderr = result.stderr.decode(errors="replace").strip()
    if stderr:
        print(f"  [hook log] {stderr}")
    stdout = result.stdout.decode(errors="replace").strip()
    if not stdout:
        return "allow"
    try:
        output = json.loads(stdout)
        return output["hookSpecificOutput"]["permissionDecision"]
    except (json.JSONDecodeError, KeyError):
        return stdout


def run_matrix(script: Path, runner_fn, cases: list[dict]) -> list[dict]:
    """Run all cases and return a list of failure dicts."""
    failures = []
    for case in cases:
        actual = runner_fn(script, case)
        if actual != case["expected"]:
            failures.append(
                {
                    "id": case["id"],
                    "description": case["description"],
                    "expected": case["expected"],
                    "actual": actual,
                }
            )
    return failures


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    repo_root = Path(__file__).parent.parent.parent
    hooks_dir = repo_root / ".github" / "hooks" / "scripts"
    sh_script = hooks_dir / "restrict-to-src.sh"
    ps1_script = hooks_dir / "restrict-to-src.ps1"
    tests_sh_script = hooks_dir / "restrict-to-tests.sh"
    tests_ps1_script = hooks_dir / "restrict-to-tests.ps1"

    exit_code = 0

    # ── Bash (.sh) — Linux / macOS ─────────────────────────────────────────
    if sys.platform != "win32":
        if not sh_script.is_file():
            print(f"ERROR: hook script not found: {sh_script}", file=sys.stderr)
            return 1

        print(f"Running .sh matrix against {sh_script.relative_to(repo_root)} …")
        failures = run_matrix(sh_script, _run_case, CASES)
        if failures:
            for f in failures:
                print(
                    f"  FAIL case {f['id']}: {f['description']}"
                    f" — expected={f['expected']!r}, got={f['actual']!r}"
                )
            exit_code = 1
        else:
            print(f"  OK: all {len(CASES)} cases passed")

        if not tests_sh_script.is_file():
            print(f"ERROR: hook script not found: {tests_sh_script}", file=sys.stderr)
            return 1

        print(f"Running .sh matrix against {tests_sh_script.relative_to(repo_root)} …")
        failures = run_matrix(tests_sh_script, _run_case, TESTS_CASES)
        if failures:
            for f in failures:
                print(
                    f"  FAIL case {f['id']}: {f['description']}"
                    f" — expected={f['expected']!r}, got={f['actual']!r}"
                )
            exit_code = 1
        else:
            print(f"  OK: all {len(TESTS_CASES)} cases passed")

    # ── PowerShell (.ps1) — Windows only ──────────────────────────────────
    if sys.platform == "win32":
        if not ps1_script.is_file():
            print(f"ERROR: hook script not found: {ps1_script}", file=sys.stderr)
            return 1

        print(f"Running .ps1 matrix against {ps1_script.relative_to(repo_root)} …")
        failures = run_matrix(ps1_script, _run_ps1_case, CASES)
        if failures:
            for f in failures:
                print(
                    f"  FAIL case {f['id']}: {f['description']}"
                    f" — expected={f['expected']!r}, got={f['actual']!r}"
                )
            exit_code = 1
        else:
            print(f"  OK: all {len(CASES)} cases passed")

        if not tests_ps1_script.is_file():
            print(f"ERROR: hook script not found: {tests_ps1_script}", file=sys.stderr)
            return 1

        print(f"Running .ps1 matrix against {tests_ps1_script.relative_to(repo_root)} …")
        failures = run_matrix(tests_ps1_script, _run_ps1_case, TESTS_CASES)
        if failures:
            for f in failures:
                print(
                    f"  FAIL case {f['id']}: {f['description']}"
                    f" — expected={f['expected']!r}, got={f['actual']!r}"
                )
            exit_code = 1
        else:
            print(f"  OK: all {len(TESTS_CASES)} cases passed")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
