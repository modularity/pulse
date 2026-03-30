---
name: pr-description
description: "**WORKFLOW SKILL** — Produce reviewer-ready PR descriptions for Copilot-opened pull requests using a canonical body template. Applies after implementation is complete, before gh pr create. WHEN: \"write PR description\", \"open a pull request\", \"create PR body\", \"populate PR template\", \"apply pr-description skill\". FOR SINGLE OPERATIONS: Use gh pr edit directly for minor body tweaks."
license: MIT
metadata:
  version: "0.1.0"
---
# Skill: pr-description

**Purpose:** Canonical PR body template and population rules for Copilot-opened pull requests. Produces uniform, reviewer-ready PR descriptions that are directly traceable to the linked issue.

A skill encodes *what* and *why*. It does not execute. It does not modify `src/`, `tests/`, or any other file. It does not create or push commits.

---

## Invocation models

**Proactive (Copilot):** When directed to open a PR after completing an issue, Copilot loads this skill and writes the PR body to the template below before opening the PR.

**Reactive (developer):** If a PR description is thin or was opened without this skill, the developer invokes:

```
@workspace apply .github/skills/pr-description/SKILL.md to PR #NN
```

Copilot rewrites the PR body in place using the template and population rules below.

---

## PR body template

```markdown
## Problem
<!-- One sentence from the issue: what was broken or missing -->

## Approach
<!-- One paragraph: what was changed and why this approach was chosen -->

## Files changed
<!-- Bulleted list: file — what changed -->

## Review checklist
<!-- Success criteria checkboxes copied directly from the issue body -->
<!-- Each checkbox is the reviewer's verification target -->
- [ ] ...

<!-- After approving: if no changes were requested, apply the `first-pass` label before merging:
     gh pr edit <N> --add-label "first-pass" -->

## Change type
<!-- One of: data-only | code+test | multi-module | new file -->
<!-- Definition from issue-assignment skill Gate 6 -->

## Test evidence
<!-- One line per test added: test name — what it covers -->

Closes #N
```

---

## Population rules

### Problem
Copy the first sentence of the issue's `## Problem / Goal` section verbatim. Do not paraphrase.

### Approach
Summarize the issue's `## Required changes` (or `## Chosen approach`) section in 2–3 sentences of plain prose. Explain what was changed and why this approach was chosen over alternatives, if any are noted in the issue.

### Files changed
Copy the issue's `## Files to change` section, reformatted as a bulleted list. Each bullet: `file path — what changed`. Do not include files listed under `## Not involved`.

### Review checklist
Copy every `- [ ]` checkbox from the issue's `## Success criteria` section verbatim. Do not paraphrase, reorder, or omit any checkbox. The reviewer verifies the same words the issue author wrote.

### Change type
Apply the Gate 6 classification from `.github/skills/issue-assignment/SKILL.md`:

| Type | Signals |
|------|---------|
| **data-only** | Only `data/*.json` files change; no `src/` changes |
| **code+test** | `src/` + `tests/` changes, single module |
| **multi-module** | Changes span 2+ `src/` files |
| **new file** | New `src/` or `tests/` module introduced |

Write exactly one of: `data-only`, `code+test`, `multi-module`, or `new file`.

### Test evidence
List each new test function name and a one-line description of what it covers. Format:

```
`test_function_name` — what behavior it verifies
```

If no tests were added (e.g., a `data-only` change), write: `No new tests — change type is data-only.`

### Closes #N
Always present. Replace `N` with the issue number. This resolves the linked issue automatically on merge.

---

## What this skill does NOT do

- Rewrite the issue body
- Add commentary or explanation beyond the template sections
- Modify `src/` or `tests/`
- Create or push commits
- Invent information not present in the issue or the completed work
