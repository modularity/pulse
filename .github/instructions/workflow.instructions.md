---
description: "ALWAYS READ BEFORE MAKING ANY FILE CHANGES. Defines the required workflow for any implementation work in this repo — applies to all agents and all sessions."
applyTo: "**"
---

# Implementation Workflow

Before making **any** file change in this repo, you must complete the pre-implementation checklist below. There are no exceptions — analysis, planning, and documentation work are all subject to this workflow.

---

## Pre-implementation checklist

**Before writing a single line — in this exact order:**
1. `gh issue view <N>` — confirm the issue exists and is open
2. `gh issue develop <N> --name "<short-name>" --checkout` — create a linked branch
3. Only then: make file changes

### Step 1 — Confirm a GitHub issue exists

Every piece of work must be traceable to an open issue. Check:

```bash
gh issue list --state open --json number,title --limit 50
```

If no issue exists for the work you are about to do:
1. **Stop. Do not create any files or make any edits yet.**
2. Create the issue first (follow `.github/skills/gh-issue-writer/SKILL.md`).
3. Record the issue number. Proceed only after the issue is created.

### Step 2 — Confirm you are on a feature branch (not main)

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

### Step 3 — Proceed with implementation

Only after Steps 1 and 2 are complete:
- Make changes on the feature branch
- Reference the issue number in the commit message: `Closes #N`
- Push the branch: `git push -u origin <branch-name>`

---

## What counts as "implementation work"

This workflow applies to **all** of the following — there is no category of work exempt:

- Creating or modifying any file in `src/`, `tests/`, `data/`
- Creating or modifying any file in `.github/` (agents, skills, instructions, workflows, hooks)
- Creating or modifying `README.md`, `ARCHITECTURE.md`, `pyproject.toml`, or `requirements*.txt`
- Any terminal command that writes to a file in the workspace


### Paired hook scripts (.sh / .ps1)

When adding or modifying a file in `.github/hooks/scripts/`, both the `.sh` and `.ps1` variants must be updated together and must implement the same observable behavior. Behavioral equivalence is a success criterion for any issue that touches paired scripts. In the PR diff, both files must appear. A PR that modifies only one variant is incomplete.

**Analysis, planning, and research are not implementation.** You may read files, run `gh issue list`, run `git status`, and produce recommendations without being on a branch. The workflow triggers the moment you are ready to write anything.

---

## Why this matters

Work done directly on `main` without an issue:
- Cannot be reviewed before it lands
- Cannot be tracked in the project history
- Cannot be reverted cleanly without affecting unrelated commits
- Cannot be assigned a priority relative to other work
- Creates confusion about what was intentional vs. exploratory

**If you are uncertain whether the work is scoped well enough to warrant an issue, it is not ready to implement.** Define the scope first, then create the issue, then create the branch.

---

## Negative examples — do not do this

- ❌ Edit a file and then file an issue describing what you changed
- ❌ Propose a fix in chat and apply it before confirming an issue number
- ❌ Use `git checkout -b` with a branch name that is not linked to an issue via `gh issue develop`
- ❌ Commit directly to `main` citing a future issue that does not exist yet

---

## Summary

```
Analysis / planning  →  no branch needed
Creating an issue    →  no branch needed
Making file changes  →  MUST have issue + feature branch first
```
