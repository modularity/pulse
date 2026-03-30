---
name: gh-issue-writer
description: "**WORKFLOW SKILL** — Capture out-of-scope insights and file them as Copilot-ready GitHub issues. Encodes issue body structure, Copilot-readiness gates, and shell command sequencing rules. WHEN: \"capture out-of-scope bug\", \"file a GitHub issue\", \"write a copilot-ready issue\", \"create an issue for a future task\", \"record insight as GitHub issue\". INVOKES: gh issue create. FOR SINGLE OPERATIONS: Use gh issue create directly for already-scoped work."
license: MIT
metadata:
  version: "0.1.0"
---
# Skill: gh-issue-writer

**Purpose:** Portable knowledge package for capturing out-of-scope insights as Copilot-ready GitHub issues.

A skill encodes *what* and *why*. It does not execute. Load it on demand; it does not inject into every context.

---

## When to capture

An insight warrants a GH issue — not inline handling — when **all** of these are true:

1. It is outside the active task scope (fixing it now would derail the current PR/branch).
2. It has standalone value (another agent or developer could pick it up independently).
3. Enough is known to write a self-contained, unambiguous spec (design decisions resolved).

**Insight types that qualify:**
- Crashes / regressions
- Design challenges with a clear preferred path
- Refactor opportunities
- Missing test coverage
- Stale watchlist entries
- Performance concerns
- Documentation gaps

---

## Issue body structure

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

> **When modifying an existing function:** include its current signature verbatim (copy from the source file) and a one-sentence description of what each parameter and return value currently does. Do not paraphrase — quote. This anchors the change in live code and prevents the implementing agent from having to infer the data model.

---

Before filing, run `git ls-files <path>` for every file or directory listed in "Files to change" that is being modified or removed (not newly created). If the output is empty, the path is not tracked by git and the issue cannot be implemented via a PR — stop and resolve the premise before filing.

> **Command sequencing:** Never bundle the body-file write and `gh issue create` in a
> single `;`-separated command. Write the body file first, confirm it succeeded, then
> run `gh issue create` as a separate call. This ensures the creation URL is visible
> and attributable.

## Copilot-readiness checklist

Before filing, verify:

- [ ] Scope is self-contained — no unresolved external dependencies
- [ ] All design decisions are settled — no "TBD" or open questions in the body
- [ ] Success criteria are explicit checkboxes, not prose
- [ ] Affected files are listed; unaffected files are explicitly excluded
- [ ] `pytest --tb=short` and `ruff check` are listed in success criteria for code changes
- [ ] All codebase-specific terms used in the body (function names, model fields, data concepts such as "matched", "tracked", "store", "watchlist entry") are either defined inline at first use or cited to the exact file where they are defined (e.g., "`matched` — see `match_packages_to_watchlist()` in `src/deps.py`").
- [ ] Each test scenario states the complete setup: (a) initial store/mock state, (b) the action under test, (c) the specific assertion — not just a label. Example of sufficient: "store contains `encode/httpx`; SBOM mock returns package `httpx`; assert `store.add_repo` called once with `encode/httpx`." Example of insufficient: "assert `store.add_repo` was called."
- [ ] If any file in "Files to change" is a hook script (`.sh` or `.ps1` in `.github/hooks/scripts/`) that calls an external network endpoint (`gh`, `curl`, `wget`, `http*`), confirm in "Design decisions settled" one of: (a) the target URL is on the coding agent network allowlist (repo Settings → Copilot → Coding agent → Network allowlist), (b) the call uses the REST API (`https://api.github.com/repos/...`) rather than GraphQL (`https://api.github.com/graphql`) — note: `gh` CLI mutations use GraphQL; `gh api --method POST <REST-path>` does not, or (c) network access is not required for the hook to function correctly.
- [ ] If "Files to change" includes a `.sh` or `.ps1` hook script, confirm the paired platform variant is also listed and implements equivalent behavior.
- [ ] After filing, run `gh issue list --state open --search "<exact title>"` and confirm exactly one result is returned. If two results appear, close the lower-numbered issue with comment "Duplicate of #N".

---

## Label taxonomy

Pick the **most specific** label from the group that matches the insight type. Always add `agent-task` for work intended for Copilot.

### Problem group (something is broken or not actionable)
| Label | When to use |
|-------|-------------|
| `bug` | Crash, regression, silent wrong result |
| `security` | Vulnerability or security-posture gap |
| `invalid` | Issue is not reproducible or out of scope |
| `duplicate` | Issue already tracked elsewhere |
| `wontfix` | Intentionally will not be addressed |

### Work-type group (what kind of work)
| Label | When to use |
|-------|-------------|
| `enhancement` | New capability or feature |
| `chore` | Tooling, config, agent/skill/hook changes |
| `refactor` | Code restructuring with no behavior change |
| `documentation` | Docs, README, ARCHITECTURE, RUNBOOK |
| `test` | New or improved test coverage |
| `dx` | Developer experience improvements |

### Priority / urgency group
| Label | When to use |
|-------|-------------|
| `jit` | Must be resolved before the next release or deploy |

### Process / meta group
| Label | When to use |
|-------|-------------|
| `agent-task` | Work suitable for Copilot SWE-agent assignment |
| `first-pass` | Copilot PR merged without any requested changes — first-pass quality signal |
| `good first issue` | Well-scoped, low-risk, good onboarding task |
| `help wanted` | Needs human input or pairing |
| `question` | Needs discussion before a solution can be specified |

---

## Label hygiene

- **Always pick from the taxonomy above.** Do not create new labels without explicit developer approval.
- If no existing label fits, note the gap in `## Design decisions settled` in the issue body and use the closest available label.
- If a new label is approved, its color must satisfy two rules:
  1. W3C relative luminance < 0.179 (ensures white text on GitHub)
  2. Uses a hex color from an existing hue family in the palette: rose, lime/olive, emerald, cyan/sky, blue/indigo, violet/purple/fuchsia, or cool-slate
  - Verify with: `python -c "def l(h): r,g,b=[int(h[i:i+2],16)/255 for i in(0,2,4)]; lin=lambda v:v/12.92 if v<=0.03928 else((v+0.055)/1.055)**2.4; print(0.2126*lin(r)+0.7152*lin(g)+0.0722*lin(b))"; l('YOURHEX')`

---

## Cross-platform execution rules

**CRITICAL — do not skip.**

**Never** use inline `--body` with multi-line strings on Windows. PowerShell heredoc and quoting is hostile to markdown. The only reliable cross-platform pattern:

```powershell
# Step 1 — Write body to temp file using a single-quote here-string.
# IMPORTANT: Use @'...'@ (single-quote), NOT @"..."@ (double-quote).
# @"..."@ still interprets backtick sequences (e.g. `t → tab, `r → CR),
# corrupting paths like tests/ → <tab>ests/ before gh ever reads the file.
@'
<paste body here>
'@ | Set-Content -Path .tmp_issue_body.md -Encoding utf8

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

---

## Duplicate prevention

Before creating, run:

```sh
gh issue list --state open --search "<two or three keywords from the title>"
```

If a match exists with >70% title similarity, add a comment to the existing issue instead of creating a new one.

---

## Dependencies

- `gh` CLI installed and authenticated (`gh auth status`)
- Existing repo labels: `bug`, `security`, `invalid`, `duplicate`, `wontfix`, `enhancement`, `chore`, `refactor`, `documentation`, `test`, `dx`, `jit`, `agent-task`, `good first issue`, `help wanted`, `question`
- `.github/copilot-instructions.md` — repo conventions this skill references
