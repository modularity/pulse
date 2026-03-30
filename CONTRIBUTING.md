# Contributing to pulse

## Overview

Every piece of work in this repo flows through a three-step gate: **issue → feature branch → file change**. No file may be created or edited without a matching open issue and a non-`main` branch.

> **Copilot/agent developer workflow:** All information about agents, skills, hooks, guardrails, and agent reference cards lives in [AGENTS.md](AGENTS.md). Read that document before invoking any agent or assigning an issue to Copilot.

---

## Hard Constraints

### Workflow gate (issue → branch → file change)

> Verbatim from `.github/instructions/workflow.instructions.md`

Before making **any** file change in this repo, you must complete the pre-implementation checklist below. There are no exceptions — analysis, planning, and documentation work are all subject to this workflow.

#### Step 1 — Confirm a GitHub issue exists

Every piece of work must be traceable to an open issue. Check:

```bash
gh issue list --state open --json number,title --limit 50
```

If no issue exists for the work you are about to do:
1. **Stop. Do not create any files or make any edits yet.**
2. Create the issue first (follow `.github/skills/gh-issue-writer/SKILL.md`).
3. Record the issue number. Proceed only after the issue is created.

#### Step 2 — Confirm you are on a feature branch (not main)

```bash
git branch --show-current
```

If the output is `main`:
1. **Stop. Do not make any changes on main.**
2. Create a feature branch:
   ```bash
   git checkout -b feat/<short-description>
   # or
   git checkout -b fix/<short-description>
   ```
3. Verify the branch name is not `main` before continuing.

Branch naming convention:
- `feat/<short-description>` — new capabilities
- `fix/<short-description>` — bug fixes
- `docs/<short-description>` — documentation-only changes
- `chore/<short-description>` — tooling, agents, skills, config

#### Step 3 — Proceed with implementation

Only after Steps 1 and 2 are complete:
- Make changes on the feature branch
- Reference the issue number in the commit message: `Closes #N`
- Push the branch: `git push -u origin <branch-name>`

#### What counts as "implementation work"

This workflow applies to **all** of the following — there is no category of work exempt:

- Creating or modifying any file in `src/`, `tests/`, `data/`
- Creating or modifying any file in `.github/` (agents, skills, instructions, workflows, hooks)
- Creating or modifying `README.md`, `ARCHITECTURE.md`, `pyproject.toml`, or `requirements*.txt`
- Any terminal command that writes to a file in the workspace

**Analysis, planning, and research are not implementation.** You may read files, run `gh issue list`, run `git status`, and produce recommendations without being on a branch. The workflow triggers the moment you are ready to write anything.

---

### Issue creation rules

> Verbatim from `.github/skills/gh-issue-writer/SKILL.md`

**Never** use inline `--body` with multi-line strings on Windows. PowerShell heredoc and quoting is hostile to markdown. The only reliable cross-platform pattern:

```powershell
# Step 1 — Write body to temp file
Set-Content -Path .tmp_issue_body.md -Encoding utf8 -Value $body

# Step 2 — Check for duplicates by title keywords before creating
gh issue list --state open --search "<keyword>"

# Step 3 — Create using --body-file
gh issue create `
  --title "<title>" `
  --label "<label1>,<label2>" `
  --body-file .tmp_issue_body.md

# Step 4 — Verify URL returned, then delete temp file
Remove-Item .tmp_issue_body.md
```

On Linux/macOS the same pattern works; `--body-file` is always safer than inline.

Before creating, run:

```sh
gh issue list --state open --search "<two or three keywords from the title>"
```

If a match exists with >70% title similarity, add a comment to the existing issue instead of creating a new one.

Every issue must contain these sections **in order**:

```markdown
## Problem / Goal

## Background
<!-- optional — include if non-obvious -->

## Root cause / Analysis
<!-- for bugs -->
## Dependencies
<!-- for features/tasks — replace the section above with this one -->

## Chosen approach
<!-- OR -->
## Required changes

## Design decisions settled
<!-- explicit non-decisions + rationale -->

## Success criteria
- [ ] <!-- concrete, verifiable checkbox -->

## Files to change

## Not involved
```

Before filing, verify the Copilot-readiness checklist:

- [ ] Scope is self-contained — no unresolved external dependencies
- [ ] All design decisions are settled — no "TBD" or open questions in the body
- [ ] Success criteria are explicit checkboxes, not prose
- [ ] Affected files are listed; unaffected files are explicitly excluded
- [ ] `pytest --tb=short` and `ruff check` are listed in success criteria for code changes

---

### Copilot assignment rules

> Verbatim from `.github/skills/issue-assignment/SKILL.md`

Run this skill for every issue before assigning it to Copilot. An issue that fails any gate should be edited first — assigning an under-specified or conflicted issue wastes an agent run and produces rework.

Work through each gate in order. An issue is agent-ready only when all gates pass.

**Gate 1 — Dependencies are landed**

For each issue or PR listed as a dependency in the issue body:
```bash
gh issue view <N> --json state,stateReason
gh pr view <N> --json state,mergedAt
```

**Pass:** All referenced issues are `CLOSED` with stateReason `COMPLETED`. All referenced PRs have state `MERGED`.
**Fail:** Any dependency is still open or in review. → Do not assign. Add a note to the issue: "Blocked on #N."

**Gate 2 — No file conflicts with open PRs**

List files the issue declares it will modify (from "Files to change" section). Then check open PRs:
```bash
gh pr list --state open --json number,title,files
```

**Pass:** No open PR modifies any of the same files.
**Fail:** A file conflict exists. → Either wait for the conflicting PR to merge, or note the dependency explicitly and coordinate branch order.

**Gate 3 — Scope is appropriate for a single agent task**

Count the distinct files listed in "Files to change." Read the issue body for scope signals.

**Pass:**
- Touches ≤ 3 files (or a single clearly-bounded new file)
- A single root cause or feature with no independent sub-concerns
- No section of the body says "TBD," "to be decided," or "investigate first"

**Fail (too large):** More than 3 files, or the body contains multiple independent concerns. → Suggest splitting into two issues before assigning.
**Fail (under-specified):** Any "TBD" or open design question in the body. → Resolve the question and update the issue before assigning.

**Gate 4 — Success criteria are verifiable checkboxes**

Read the "Success criteria" or "Acceptance criteria" section.

**Pass:** Every item is a `- [ ]` checkbox that is concrete and testable: a specific test name passes, a specific command produces a specific output, ruff is clean.
**Fail:** Criteria written as prose ("the feature works correctly," "tests are added"). → Rewrite as explicit checkboxes before assigning.

**Gate 5 — Tests are specified**

For any issue that modifies `src/`:

**Pass:**
- The test file is named explicitly (e.g., `tests/test_cli.py`)
- Either specific test function names are listed, or a count and clear description is given
- Mocking strategy is stated for any external calls (`subprocess.run`, `httpx`, `respx`)

**Fail:** "Tests to add" section is absent or vague. → Specify at minimum: file name, number of tests, and one example test name. Copilot will generate better tests with explicit targets.

**Gate 6 — Change type classification**

Classify the issue to set review expectations:

| Type | Signals | Review effort |
|------|---------|---------------|
| **Data-only** | Only `data/*.json` files change, no `src/` changes | Low — spot-check JSON validity and confirm entries |
| **Code + test** | `src/` + `tests/` changes, single module | Medium — review logic, run tests locally |
| **Multi-module** | Changes span 2+ `src/` files | High — trace data flow across module boundaries |
| **New file** | New `src/` or `tests/` module introduced | High — full review of public API and test coverage |

Record the type on the issue or in the planning session. This is not a pass/fail gate — it informs how much review time to budget per PR.

After all gates pass, assign using the `@copilot` special value. Plain `copilot` and `copilot[bot]` are not valid assignee handles and will return "not found".

```bash
# Single issue
gh issue edit 81 --add-assignee "@copilot"

# Batch — multiple issue numbers in one call (no scripting needed)
gh issue edit 81 83 85 91 90 72 --add-assignee "@copilot"
```

---

### Testing rules

> Verbatim from `.github/instructions/testing.instructions.md`

#### General Guidelines
- **Always use fixtures from `tests/conftest.py`** rather than creating inline setup code in test files.
- **Test naming:** Use the pattern `test_<action>_<condition>_<expected_result>` (e.g., `test_sync_missing_repo_returns_404`).
- **Assertions:** Every test must have at least one assertion beyond HTTP status code — always verify response body content or returned data.
- **Mocking:** Use `respx` to mock all GitHub API calls. **Never** make real HTTP requests in tests.
- **Single responsibility:** Each test function should test exactly one behavior. Avoid multi-step scenario tests in a single function.
- **Grouping:** Group related tests in a class named `Test<FeatureName>` (e.g., `TestWatchlistRoutes`).

---

## Report Formats

### Feature Acceptance Report

```
Feature Acceptance Report — Issue <OWNER>/<REPO>#<N>: <issue title>

  ✅ <checkbox text>
  ✅ <checkbox text>
  ❌ <checkbox text> — <one-line failure reason>
  ⚠  "<checkbox text>" — manual verification required

  <X> of <Y> auto-verifiable criteria passed. <Z> requires human confirmation.
  Verdict: READY FOR HUMAN REVIEW
```

Verdict rules:
- If **all** auto-verifiable criteria (CLI + test) passed → `Verdict: READY FOR HUMAN REVIEW`
- If **any** auto-verifiable criterion failed → `Verdict: NOT READY — see failures above`
- Manual items never affect the verdict; they are always surfaced as `⚠`.

### PR Review Report

```
PR Review Report

Step 1 — CLI/test cross-check
  ✅ watch validate: TestWatchValidate class found, success + error paths covered
  ❌ deps: no TestDeps class in test_cli.py

Step 2 — Test convention review
  ✅ test_watch_validate_reports_200 — name, class, fixture, assertion all OK
  ⚠  test_sync_timeout — missing Test class grouping (tests/test_cli.py:42)

Verdict: NEEDS FIXES before merge (1 failure, 1 warning)
```

Verdict options: `APPROVED` / `NEEDS FIXES before merge` / `APPROVED with warnings`

### Issue Assignment Report

```
Issue #NN — [title]
  Gate 1 (dependencies):   PASS / FAIL — [detail]
  Gate 2 (file conflicts):  PASS / FAIL — [detail]
  Gate 3 (scope):           PASS / FAIL — [detail]
  Gate 4 (success criteria): PASS / FAIL — [detail]
  Gate 5 (tests specified): PASS / FAIL — [detail]
  Gate 6 (change type):     [data-only / code+test / multi-module / new file]

  Verdict: AGENT-READY  |  NEEDS EDIT — [list what must be fixed]
```

### Docs Update Verification

```
Docs Update Verification

  README Commands table
    ✅ changes setup
    ✅ changes sync
    ✅ changes deps          ← newly added
    ✅ changes watch validate ← newly added

  ARCHITECTURE Module Responsibilities
    ✅ cli.py
    ✅ deps.py               ← newly added

  All N commands present in README. All M modules present in ARCHITECTURE.
  Docs are current.
```

### Test Guardian Report

```
## Test Guardian Report

### Tests Added
- <file>: <TestClass.test_function_name> — <one-line description of what it covers>
...

### Remaining Gaps
- <source file or route>: <description of what is still not covered and why>
...
```

---

## File Map

### Agents

- [`.github/agents/feature-acceptance.agent.md`](.github/agents/feature-acceptance.agent.md)
- [`.github/agents/pr-review.agent.md`](.github/agents/pr-review.agent.md)
- [`.github/agents/test-guardian.agent.md`](.github/agents/test-guardian.agent.md)
- [`.github/agents/docs-update.agent.md`](.github/agents/docs-update.agent.md)
- [`.github/agents/gh-issue-agent.agent.md`](.github/agents/gh-issue-agent.agent.md)
- [`.github/agents/roadmap-planner.agent.md`](.github/agents/roadmap-planner.agent.md)

### Skills

- [`.github/skills/gh-issue-writer/SKILL.md`](.github/skills/gh-issue-writer/SKILL.md)
- [`.github/skills/issue-assignment/SKILL.md`](.github/skills/issue-assignment/SKILL.md)
- [`.github/skills/pr-description/SKILL.md`](.github/skills/pr-description/SKILL.md)

### Instructions

- [`.github/instructions/workflow.instructions.md`](.github/instructions/workflow.instructions.md)
- [`.github/instructions/testing.instructions.md`](.github/instructions/testing.instructions.md)

### Hook configs and scripts

- [`.github/hooks/restrict-implementation.json`](.github/hooks/restrict-implementation.json)
- [`.github/hooks/restrict-test-guardian.json`](.github/hooks/restrict-test-guardian.json)
- [`.github/hooks/scripts/restrict-to-src.sh`](.github/hooks/scripts/restrict-to-src.sh)
- [`.github/hooks/scripts/restrict-to-src.ps1`](.github/hooks/scripts/restrict-to-src.ps1)
- [`.github/hooks/scripts/restrict-to-tests.sh`](.github/hooks/scripts/restrict-to-tests.sh)
- [`.github/hooks/scripts/restrict-to-tests.ps1`](.github/hooks/scripts/restrict-to-tests.ps1)
