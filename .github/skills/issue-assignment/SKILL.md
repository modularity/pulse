---
name: issue-assignment
description: "**ANALYSIS SKILL** — Run pre-assignment readiness gates on GitHub issues before assigning them to Copilot. Checks dependencies, file conflicts, scope size, success criteria, and test specifications. WHEN: \"assign issue to copilot\", \"check if issue is agent-ready\", \"pre-assignment readiness check\", \"verify issue before assigning\", \"validate issue scope before delegation\"."
license: MIT
metadata:
  version: "0.1.0"
allowed-tools: ["gh issue view", "gh pr view", "gh pr list"]
---
# Skill: issue-assignment

**Purpose:** Pre-assignment readiness checklist for GitHub issues intended for Copilot agent execution. Verifies that an issue is sufficiently specified, conflict-free, and scoped before being assigned.

A skill encodes *what* and *why*. It does not execute. Invoke it before assigning any issue to Copilot — either standalone or as a step directed by the Roadmap Planner agent.

---

## When to use

Run this skill for every issue before assigning it to Copilot. An issue that fails any gate should be edited first — assigning an under-specified or conflicted issue wastes an agent run and produces rework.

---

## Readiness checklist

Work through each gate in order. An issue is agent-ready only when all gates pass.

### Gate 0 — Direct implementation required?

Check whether any file in the "Files to change" section starts with `.github/`. If so, confirm against the `CONTRIBUTING.md` guardrails table whether a Copilot coding agent has an authorized write path to that location.

**Pass:** No file in "Files to change" is under a path blocked by the guardrails policy.
**Fail:** One or more files are under a blocked path. → Do not assign to `@copilot`. The issue must be implemented directly. Post a comment on the issue: "This issue targets `.github/<path>` which has no authorized agent write path. Implement directly per CONTRIBUTING.md guardrails."

### Gate 1 — Dependencies are landed

For each issue or PR listed as a dependency in the issue body:
```bash
gh issue view <N> --json state,stateReason
gh pr view <N> --json state,mergedAt
```

**Pass:** All referenced issues are `CLOSED` with stateReason `COMPLETED`. All referenced PRs have state `MERGED`.
**Fail:** Any dependency is still open or in review. → Do not assign. Add a note to the issue: "Blocked on #N."

### Gate 2 — No file conflicts with open PRs

List files the issue declares it will modify (from "Files to change" section). Then check open PRs:
```bash
gh pr list --state open --json number,title,files
```

**Pass:** No open PR modifies any of the same files.
**Fail:** A file conflict exists. → Either wait for the conflicting PR to merge, or note the dependency explicitly and coordinate branch order.

### Gate 3 — Scope is appropriate for a single agent task

Count the distinct files listed in "Files to change." Read the issue body for scope signals.

**Pass:**
- Touches ≤ 3 files (or a single clearly-bounded new file)
- A single root cause or feature with no independent sub-concerns
- No section of the body says "TBD," "to be decided," or "investigate first"

**Fail (too large):** More than 3 files, or the body contains multiple independent concerns. → Suggest splitting into two issues before assigning.
**Fail (under-specified):** Any "TBD" or open design question in the body. → Resolve the question and update the issue before assigning.

### Gate 4 — Success criteria are verifiable checkboxes

Read the "Success criteria" or "Acceptance criteria" section.

**Pass:** Every item is a `- [ ]` checkbox that is concrete and testable: a specific test name passes, a specific command produces a specific output, ruff is clean.
**Fail:** Criteria written as prose ("the feature works correctly," "tests are added"). → Rewrite as explicit checkboxes before assigning.

### Gate 5 — Tests are specified

For any issue that modifies `src/`:

**Pass:**
- The test file is named explicitly (e.g., `tests/test_cli.py`)
- Either specific test function names are listed, or a count and clear description is given
- Mocking strategy is stated for any external calls (`subprocess.run`, `httpx`, `respx`)

**Per-test data state (required for any test that involves `FileStore`, mocks, or external calls):**
Each test listed must describe: (a) the initial state — what the store contains or what the mock returns before the action; (b) the action under test — the function call or CLI invocation; (c) the specific assertion — the exact call, return value, or output checked. A test spec that names only the assertion ("assert `store.add_repo` was called") is insufficient and fails this gate. Rewrite it as a concrete scenario before assigning.

**Fail:** "Tests to add" section is absent or vague. → Specify at minimum: file name, number of tests, and one example test name. Copilot will generate better tests with explicit targets.
**Fail (missing data state):** Any test scenario lacks an explicit initial state description. → Rewrite the test scenario with setup, action, and assertion before assigning.

### Gate 6 — Change type classification

Classify the issue to set review expectations:

| Type | Signals | Review effort |
|------|---------|---------------|
| **Data-only** | Only `data/*.json` files change, no `src/` changes | Low — spot-check JSON validity and confirm entries |
| **Code + test** | `src/` + `tests/` changes, single module | Medium — review logic, run tests locally |
| **Multi-module** | Changes span 2+ `src/` files | High — trace data flow across module boundaries |
| **New file** | New `src/` or `tests/` module introduced | High — full review of public API and test coverage |

Record the type on the issue or in the planning session. This is not a pass/fail gate — it informs how much review time to budget per PR.

### Gate 7 — Apply agent label

Before assigning the issue to `@copilot`, apply the label that matches the agent which will perform the work:

| Agent | Label |
|-------|-------|
| Docs Update | `agent:docs-update` |
| Feature Acceptance | `agent:feature-acceptance` |
| GH Issue Writer | `agent:gh-issue-writer` |
| PR Review | `agent:pr-review` |
| Roadmap Planner | `agent:roadmap-planner` |
| Test Guardian | `agent:test-guardian` |

```bash
gh issue edit <N> --add-label "agent:<name>"
```

**Pass:** Exactly one `agent:*` label is present on the issue before `--add-assignee "@copilot"` is run.
**Fail:** No matching agent label applied. → Select the correct label from the table above and apply it now.

This label is the primary key for per-agent analytics (volume, success rate, rework rate) computed from GitHub's API. Skipping it makes per-agent reporting impossible.

---

## Output format

After running all gates, report:

```
Issue #NN — [title]
  Gate 1 (dependencies):   PASS / FAIL — [detail]
  Gate 2 (file conflicts):  PASS / FAIL — [detail]
  Gate 3 (scope):           PASS / FAIL — [detail]
  Gate 4 (success criteria): PASS / FAIL — [detail]
  Gate 5 (tests specified): PASS / FAIL — [detail]
  Gate 6 (change type):     [data-only / code+test / multi-module / new file]
  Gate 7 (agent label):     PASS / FAIL — [label applied]

  Verdict: AGENT-READY  |  NEEDS EDIT — [list what must be fixed]
```

---

## Execution — assigning to Copilot

After all gates pass, assign using the `@copilot` special value. Plain `copilot` and `copilot[bot]` are not valid assignee handles and will return "not found".

```bash
# Single issue
gh issue edit 81 --add-assignee "@copilot"

# Batch — multiple issue numbers in one call (no scripting needed)
gh issue edit 81 83 85 91 90 72 --add-assignee "@copilot"
```

Confirm the assignment landed by checking the URL printed in the output, or:

```bash
gh issue view 81 --json assignees --jq '.assignees[].login'
```

---

## Common failure patterns

- **Description references removed code**: Issue was written against an older architecture (e.g., FastAPI routes that no longer exist). Verify the file and function exist before assigning.
- **Implicit dependency**: Issue body says "after the store is refactored" without citing a specific issue number. Find the issue, verify it merged, add the explicit reference.
- **Scope creep via "while we're in there"**: Body says "also clean up X while implementing Y." These are two issues. Split them.
- **Mocking gap**: Issue adds a `subprocess.run` call but tests section does not mention patching it. Copilot will likely make real subprocess calls in tests. Specify the mock.

---

## Label taxonomy (Process / meta group)

| Label | When to use |
|-------|-------------|
| `agent-task` | Work suitable for Copilot SWE-agent assignment |
| `first-pass` | Copilot PR merged without any requested changes — first-pass quality signal |
| `good first issue` | Well-scoped, low-risk, good onboarding task |
| `help wanted` | Needs human input or pairing |
| `question` | Needs discussion before a solution can be specified |
