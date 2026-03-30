# Agents

## 1 — Why agents here

This service exists to track signal in a noisy stream of upstream repo changes — filtering releases, tags, and metadata into a prioritised feed that humans can act on. The agent workflow applies the same principle to the development process itself: agents handle scoped, well-specified implementation tasks; humans handle decisions that require judgment — issue quality, PR review, and merge. Scoped issues, write-containment hooks, and a mandatory human review gate keep velocity high without sacrificing accountability. This repo exists to demonstrate both working together.

---

## 2 — Prerequisites

- [ ] GitHub Copilot subscription active on your account
- [ ] VS Code Insiders installed (required for Copilot Coding Agent mode)
- [ ] `gh auth login` completed: `gh auth status` shows the correct account
- [ ] Repo cloned and Python env active (see [GETTING_STARTED.md](GETTING_STARTED.md))

---

## 3 — How to invoke an agent

1. Find an open issue labelled `agent-task` in the [issue tracker](../../issues)
2. Confirm the issue has success criteria checkboxes — if it does not, it is not ready to assign
3. Assign to Copilot: on the issue page → **Assignees** → select **Copilot**

That is the complete invocation. The agent reads the issue, creates a branch, implements, and opens a PR.

---

## 4 — What to expect

- The agent creates a feature branch and opens a PR. It does not push to `main` directly — [`workflow.instructions.md`](.github/instructions/workflow.instructions.md) enforces this as a hard gate.
- The agent may ask a clarifying question before or during implementation. Respond in the Copilot Chat panel or as a comment on the issue.
- CI must pass before merging. A failing check is a signal to add a clarifying comment on the PR — the agent will respond.
- Hooks may block certain tool calls during implementation. This is intentional guardrail behavior. It is not a failure — it is the guardrail working.
- The agent closes the issue when the PR merges. Do not close it manually beforehand.

---

## 5 — Your responsibilities

- **Issue quality before assignment**: success criteria checkboxes must be present and unambiguous. An under-specified issue produces an under-specified implementation.
- **PR review is always human**: read the diff, run the tests locally if in doubt, verify the success criteria are met.
- **Merge is always human**: the agent never merges its own PR.

---

## 6 — Automation layer

### 6.1 Agents

| Name | When to invoke | Tool scope | Allowed write targets |
|---|---|---|---|
| **Feature Acceptance** | During PR review — after CI is green, before approving — to verify every success-criteria checkbox in the linked issue | `read`, `search`, `execute/runInTerminal` | None — read-only; runs commands in a sandboxed terminal only |
| **PR Review** | When reviewing an open PR — after CI is green and before approving; not for pre-push use | `read`, `search` | None — read-only |
| **Test Guardian** | When reviewing test coverage, identifying untested code paths, or generating missing pytest tests | `read`, `edit`, `search` | `tests/` only |
| **Docs Update** | After a feature wave merges, to keep `README.md` and `ARCHITECTURE.md` current with the command surface and module inventory | `read`, `search`, `edit` | `README.md`, `ARCHITECTURE.md` only |
| **GH Issue Writer** | When an agent session surfaces a valuable insight (bug, design challenge, refactor, doc gap) that is outside the current task scope | `read`, `search`, `execute/runInTerminal` | None — runs `gh` CLI only; no file writes |
| **Roadmap Planner** | When planning a batch of Copilot agent assignments; analyzes open issues, maps dependencies, sequences phases | `read`, `search`, `execute/runInTerminal` | None — produces a plan for developer review; does not assign or create issues automatically |

### 6.2 Skills

| Name | What it encodes | When to load |
|---|---|---|
| **gh-issue-writer** | Canonical eight-section issue body template, Copilot-readiness checklist, label taxonomy, duplicate-prevention procedure, and cross-platform `--body-file` execution rules | Before capturing any out-of-scope insight as a GitHub issue; the GH Issue Writer agent loads it in Step 1 |
| **issue-assignment** | Six-gate readiness checklist (dependencies, file conflicts, scope, success criteria, tests specified, change type), `@copilot` assignment handle, and common failure patterns | Before assigning any issue to Copilot — either standalone or as directed by the Roadmap Planner |
| **pr-description** | Canonical PR body template and population rules for Copilot-opened pull requests (Problem, Approach, Files changed, Review checklist, Change type, Test evidence, Closes #N) | When opening or retroactively updating a PR description |

### 6.3 Instructions

| File | `applyTo` | Summary |
|---|---|---|
| `.github/instructions/workflow.instructions.md` | `**` | Defines the required three-step gate (issue → branch → file change) that applies to all implementation work without exception |
| `.github/instructions/testing.instructions.md` | `tests/**/*.py` | Pytest naming conventions (`test_<action>_<condition>_<expected_result>`), fixture usage, `respx` mocking, assertion quality, and `Test<FeatureName>` class grouping |

### 6.4 Hooks

| Hook config file | Script | Agent it guards | What it blocks |
|---|---|---|---|
| `.github/hooks/restrict-implementation.json` | `.github/hooks/scripts/restrict-to-src.sh` | Implementation agent (Copilot coding sessions) | Write operations targeting any `.github/` protected subdirectory: `agents`, `hooks`, `workflows`, `skills`, `instructions`, `policies`, `acl` |
| `.github/hooks/restrict-test-guardian.json` | `.github/hooks/scripts/restrict-to-tests.sh` | Test Guardian agent | Write operations targeting any path outside `tests/` |

### 6.5 Agent Reference Cards

<details>
<summary><strong>docs-update</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | `README.md` and `ARCHITECTURE.md` only — specific sections: Commands table, Quick Start block, and Prerequisites in README; Module Responsibilities table, Component Diagram, and Data Flow sections in ARCHITECTURE.md |
| **Not allowed** | Rewrite narrative sections; change formatting, heading levels, or structure of any section; delete or alter existing rows, bullets, or paragraphs (unless they contain a factual error about a command being added); create GitHub issues or pull requests; modify any file outside `README.md` and `ARCHITECTURE.md` |
| **Expected inputs** | Invoked after a feature wave merges; reads `src/cli.py` and all `src/*.py` to detect gaps — no additional context required beyond those files being present |
| **Guaranteed outputs** | Minimal edits to README.md (Commands table rows, Quick Start entries, Prerequisites notes) and/or ARCHITECTURE.md (Module Responsibilities rows, Component Diagram insertions, Data Flow sections); if no gaps are found in Step 3, no file edits are made and the agent reports "Docs are current." |
| **Run summary format** | Prints a "Docs Update Verification" report (Step 5) with ✅/❌ per CLI command and per module. **Human decision:** is the updated content accurate, or did the agent drift from the source? Verify that new rows reflect actual command behavior and that no narrative text was altered. |

</details>

<details>
<summary><strong>feature-acceptance</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | None — read-only; tool scope is `read`, `search`, `execute/runInTerminal` only |
| **Not allowed** | Modify any file in `src/`, `tests/`, or `.github/`; push or commit anything; approve or merge the pull request |
| **Expected inputs** | An open issue number with a "Success criteria" section containing `- [ ]` checkboxes; the linked PR must be open with CI green |
| **Guaranteed outputs** | "Feature Acceptance Report" printed to terminal with ✅ (pass), ❌ (fail), or ⚠ (manual) per checkbox and a binary verdict line (`READY FOR HUMAN REVIEW` or `NOT READY — see failures above`) |
| **Run summary format** | Prints report to terminal; does not post a PR comment or make any commits. **Human decision:** do the acceptance notes indicate the PR is ready to merge, or is a follow-up required? Act on the verdict using `gh pr review --approve` or `--request-changes`. |

</details>

<details>
<summary><strong>gh-issue-agent</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | None — runs `gh` CLI only; no file writes (tool scope: `read`, `search`, `execute/runInTerminal`) |
| **Not allowed** | Touch `src/`, `tests/`, `data/`, or `.github/skills/` files; use inline `--body` for multi-line issue content; create a partial issue (design decisions unresolved); create a duplicate without developer confirmation; silently fail on `gh issue create` errors |
| **Expected inputs** | An out-of-scope insight from a current agent session — bug, design challenge, refactor opportunity, or documentation gap; all design decisions must be settled and stated before invocation |
| **Guaranteed outputs** | A new GitHub issue created via `gh issue create --body-file` with the canonical eight-section body, primary label, and `agent-task` label; issue URL reported to the developer; `gh issue view <N>` run to validate labels and body |
| **Run summary format** | Reports issue URL and a one-line summary of what was captured. **Human decision:** review the created issue for completeness — verify the eight sections are present, scope is correct, and success criteria are checkboxes — before assigning to Copilot. |

</details>

<details>
<summary><strong>pr-review</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | None — read-only (tool scope: `read`, `search`) |
| **Not allowed** | No explicit file-write exclusions; constrained to read-only by its tool scope; not intended for pre-push use |
| **Expected inputs** | An open PR number — after CI is green and before approving |
| **Guaranteed outputs** | "PR Review Report" covering Step 1 (CLI/test cross-check: each command in `src/cli.py` verified against `tests/test_cli.py`) and Step 2 (test convention review: up to 10 functions in the branch diff checked against testing conventions); final verdict (`APPROVED`, `NEEDS FIXES before merge`, or `APPROVED with warnings`) |
| **Run summary format** | Prints report to terminal; does not approve or request changes automatically. **Human decision:** act on the verdict — `gh pr review --approve`, `--request-changes`, or `--comment` — and apply the `first-pass` label before approving on a first review. |

</details>

<details>
<summary><strong>roadmap-planner</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | None — produces a plan for developer review; does not assign or create issues automatically (tool scope: `read`, `search`, `execute/runInTerminal`) |
| **Not allowed** | Create new issues without explicit developer confirmation; recommend assignments without stating why issues are conflict-free; assume a dependency is satisfied without verifying via `gh issue view` or `gh pr view`; skip Step 10 (clarifying questions); guess on tradeoffs between two valid approaches |
| **Expected inputs** | Open issues list (all open issues with full bodies via `gh issue list`); open PRs with CI state; `src/` for validating issue descriptions; `.github/copilot-instructions.md` and `README.md` for service context |
| **Guaranteed outputs** | Roadmap plan printed to terminal: pre-merge gate, phase table, sequencing diagram, backlog gaps list, and assignment reminder; clarifying questions surfaced before the final plan is printed; issues are NOT created or assigned |
| **Run summary format** | Prints plan to terminal only. **Human decision:** answer all decision-point questions, approve which phases to trigger, and confirm (or decline) each backlog gap before any issue is created. Run the issue-assignment skill on each issue before assigning to Copilot. |

</details>

<details>
<summary><strong>test-guardian</strong></summary>

| Field | Detail |
|-------|--------|
| **Boundary** | `tests/` only — enforced by the `restrict-test-guardian.json` PreToolUse hook |
| **Not allowed** | Modify any file in `src/`; modify `.github/`, `ci.yml`, or any `.md` file outside `tests/`; delete or overwrite existing test functions — only append; create test files outside `tests/`; use setup patterns not established in `tests/conftest.py` |
| **Expected inputs** | Invoked when reviewing test coverage or generating missing tests; reads all `src/` files and all `tests/` files — no specific issue or PR URL required |
| **Guaranteed outputs** | New test functions appended to the most relevant existing file in `tests/` (or a new `tests/test_<module>.py` created if none applies); "Test Guardian Report" printed with "Tests Added" and "Remaining Gaps" sections |
| **Run summary format** | Prints "Test Guardian Report" to terminal. **Human decision:** do the new tests adequately cover the success criteria, or did the agent miss a case? Run `pytest --tb=short -q` on the updated test files to confirm all new tests pass before merging. |

</details>

### 6.6 Guardrails

| Agent | Protected paths | Constraint mechanism | Violation behavior |
|-------|----------------|---------------------|-------------------|
| **docs-update** | All paths outside `README.md` and `ARCHITECTURE.md` | Agent-level `must NOT do` instructions in `docs-update.agent.md` | No hook enforcement; constraint is behavioral — the agent's instructions prohibit out-of-scope writes |
| **feature-acceptance** | All file paths (write operations not possible) | Tool scope limited to `read`, `search`, `execute/runInTerminal` — no write tools in scope | N/A — write tools are absent from the tool scope; any write attempt fails at tool availability |
| **gh-issue-agent** | All file paths (write operations not possible) | Tool scope limited to `read`, `search`, `execute/runInTerminal` — no write tools in scope | N/A — write tools are absent; agent writes only via `gh` CLI subprocess calls |
| **pr-review** | All file paths (write operations not possible) | Tool scope limited to `read`, `search` only | N/A — write tools are absent from the tool scope |
| **roadmap-planner** | All file paths (write operations not possible) | Tool scope limited to `read`, `search`, `execute/runInTerminal` — no write tools in scope | N/A — write tools are absent; plan is printed to terminal only |
| **test-guardian** | All paths outside `tests/` | `restrict-test-guardian.json` → `restrict-to-tests.sh` / `restrict-to-tests.ps1` at the `PreToolUse` boundary | Hook script returns `permissionDecision: deny` — "Test Guardian may only edit files inside tests/. Blocked: `<path>`" — the tool call is blocked before execution |
| **Implementation agent** (Copilot coding sessions) | `.github/agents`, `.github/hooks`, `.github/workflows`, `.github/skills`, `.github/instructions`, `.github/policies`, `.github/acl`, and files placed directly inside `.github/` | `restrict-implementation.json` → `restrict-to-src.sh` / `restrict-to-src.ps1` at the `PreToolUse` boundary; `workflow.instructions.md` (`applyTo: **`) injects the three-step gate into every session | Hook script returns `permissionDecision: deny` — "Implementation agent may not edit .github/ config directories. Blocked: `<path>`" — the tool call is blocked before execution |

> **`.github/` changes are implemented directly by the developer.** No Copilot coding agent has an authorized write path to `.github/agents/`, `hooks/`, `workflows/`, `skills/`, `instructions/`, or files placed directly inside `.github/`. Issues that propose changes to these paths must be implemented directly — not assigned to `@copilot`. The hook enforces this at tool-call time; the policy is stated here so issues are correctly classified before reaching the assignment step.

### 6.7 Signals

| Agent | Completion signal | Verification step |
|-------|------------------|------------------|
| **docs-update** | Prints "Docs Update Verification" report with ✅/❌ per CLI command and module | Re-read the README.md Commands table and ARCHITECTURE.md Module Responsibilities table; confirm every command in `src/cli.py` has a matching row and no narrative text was altered |
| **feature-acceptance** | Prints "Feature Acceptance Report" ending with a verdict line: `READY FOR HUMAN REVIEW` or `NOT READY — see failures above` | Check the verdict line; review all ❌ failures with their one-line reasons; manually confirm each ⚠ item before approving |
| **gh-issue-agent** | Reports the new issue URL and a one-line capture summary; runs `gh issue view <N>` to confirm labels and body | Open the returned URL; confirm the eight-section body is present, primary label and `agent-task` label are applied, and no "TBD" items remain |
| **pr-review** | Prints "PR Review Report" with a verdict: `APPROVED`, `NEEDS FIXES before merge`, or `APPROVED with warnings` | Check the verdict; review each ❌ failure (must fix before merge) and each ⚠ warning (should fix); then act with `gh pr review` |
| **roadmap-planner** | Prints a roadmap plan to terminal (pre-merge gate, phase table, sequencing diagram, backlog gaps, assignment reminder) and surfaces a numbered list of decision-point questions | Answer all decision-point questions; confirm phases are conflict-free; run the issue-assignment skill on each issue before triggering any assignment |
| **test-guardian** | Prints "Test Guardian Report" with "Tests Added" and "Remaining Gaps" sections | Run `pytest --tb=short -q` on the updated test files; confirm each new test class follows naming and fixture conventions from `.github/instructions/testing.instructions.md` |
