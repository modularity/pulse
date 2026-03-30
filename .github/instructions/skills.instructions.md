---
description: "Sensei-compliant authoring standard for all SKILL.md files in this repo. Applies to every new or updated skill."
applyTo: ".github/skills/**"
---

# Skill Authoring Standard

## Required frontmatter fields

Every `SKILL.md` must include all four fields:

| Field | Required | Notes |
|-------|----------|-------|
| `name` | yes | lowercase, hyphens only, ≤ 64 chars, matches directory name |
| `description` | yes | ≥ 150 chars, ≤ 60 words, ≤ 1024 chars |
| `license` | yes | `MIT` — matches repo convention |
| `metadata.version` | yes | semver string, e.g. `"0.1.0"` |
| `allowed-tools` | ANALYSIS skills only | omit for WORKFLOW/UTILITY |

## `description` format

Order matters:

1. **Skill type prefix** — one of `**WORKFLOW SKILL**`, `**ANALYSIS SKILL**`, `**UTILITY SKILL**`
2. Em dash ` — ` then action verb + domain summary
3. `WHEN:` block — exactly 5 quoted trigger phrases
4. `INVOKES:` — tools/commands the skill drives (WORKFLOW skills)
5. `FOR SINGLE OPERATIONS:` — shortcut for trivial one-step cases

## `name` constraints

- Lowercase letters and hyphens only — no underscores, no spaces
- Max 64 characters
- Must match the directory name exactly (e.g. `gh-issue-writer/SKILL.md` → `name: gh-issue-writer`)

## `WHEN:` format

Five quoted trigger phrases, comma-separated:

    WHEN: "phrase one", "phrase two", "phrase three", "phrase four", "phrase five".

Use natural-language phrases a developer would actually type. Do **not** use `USE FOR:` — it scores lower and causes keyword contamination with fast-pattern-matching models in multi-skill environments.

## `DO NOT USE FOR:` — discouraged in frontmatter

Do **not** add `DO NOT USE FOR:` to the `description` field. It introduces keyword contamination that degrades routing accuracy in multi-skill environments. Exclusion guidance belongs in the skill body only.

## `allowed-tools` — ANALYSIS skills only

Add `allowed-tools` only when the skill is explicitly read-only:

    allowed-tools: ["gh issue view", "gh pr view", "gh pr list"]

Omit for WORKFLOW and UTILITY skills whose tool set cannot be fully enumerated at authoring time.

## Scoring tiers (sensei rubric)

| Score | Criteria |
|-------|----------|
| **High** | All required fields; description ≥ 150 chars, ≤ 60 words; `WHEN:` 5 phrases; type prefix; `INVOKES:` or `FOR SINGLE OPERATIONS:` |
| **Medium** | Description ≥ 150 chars but missing trigger phrases or type prefix |
| **Low** | Description < 150 chars or missing required spec fields |

Target **High** for all new skills. **Low** must be remediated before merge.