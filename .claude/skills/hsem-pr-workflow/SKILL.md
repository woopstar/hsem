---
name: hsem-pr-workflow
description: Activate when creating, updating, or managing a pull request for the HSEM repository. Covers conventional commits, PR description, quality gates, and merge rules.
---

# HSEM Pull Request Workflow

Activate this skill when:

- Creating a new pull request
- Updating an existing PR after follow-up commits
- Preparing to merge a PR

## Pre-PR Checklist

Before opening a PR, all four quality gates must pass:

```bash
./scripts/quality.sh lint     # ruff format + ruff check + prettier
./scripts/quality.sh typing   # mypy — 0 errors
./scripts/quality.sh quality  # pyright + vulture — 0 errors
./scripts/quality.sh test     # pytest with coverage
```

Or run all at once:

```bash
./scripts/quality.sh all
```

Verify: `git --no-optional-locks status` shows only intended changes.

- Never bypass the pre-commit hooks (`--no-verify`, `-c core.hooksPath=/dev/null`),
  even after running the gates by hand: the hooks are the same checks CI runs.
- Commit before running `./scripts/quality.sh patch-coverage`: it diffs
  `origin/main...HEAD`, so uncommitted new files are left out of the diff.

### A test fails that your change does not touch

Before you treat it as your regression or "fix" it, run it on `origin/main` in a
throwaway detached worktree:

```bash
git -C /workspaces/hsem worktree add --detach /workspaces/worktrees/hsem-main-check origin/main
# run the failing tests there, then:
git -C /workspaces/hsem worktree remove --force /workspaces/worktrees/hsem-main-check
```

If it fails there too, it is pre-existing: name it in the PR description, and leave it
out of the change.

Run everything from the task's own worktree (see `hsem-pre-flight` Step 1), never from
the shared main checkout at `/workspaces/hsem`.

### Branch Sanity Check (Before Every Commit)

Confirm nothing moved the branch underneath you:

```bash
git fetch origin
git merge-base --is-ancestor origin/main HEAD && echo "based on origin/main"
git reflog -3
```

- `merge-base` fails when `main` has moved on since you branched. That is expected
  after another PR merges. Rebase in your own worktree
  (`git rebase origin/main`) and re-run the quality gates before pushing. For a
  6.3.x backport, check against `origin/v6.3.0-hotfix` instead.
- `git reflog -3` must show only your own commits, checkouts and rebases. An
  entry you did not make means another process touched the branch: stop and
  inspect it before committing.

## Translation Sync

Before opening a PR, run the `hsem-translation-sync` skill if any user-facing
string changed (entity name, config/options flow label, selector, error,
service):

```bash
python3 scripts/validate_translations.py
```

Must report 0 missing keys, 0 stale keys, 0 placeholder mismatches across
`da.json`, `de.json`, and `es.json`. See `hsem-translation-sync` for the fix
workflow and terminology glossary.

## Documentation Update

Before opening a PR, check and update ALL documentation that describes changed behavior:

- [ ] `docs/planner-guide.md` — if planner inputs/outputs/cost function changed
- [ ] `docs/planner-spec.md` — if planner semantics changed
- [ ] `docs/config-flow-reference.md` — if config/options flow steps changed
- [ ] `docs/ev-charge-plan-setup.md` — if EV planned load changed
- [ ] `.github/memories.md` — if canonical patterns or module map changed
- [ ] `README.md` — if user-facing features changed
- [ ] `docs/huawei_entities.md` — if new Huawei entities wired
- [ ] `translations/{en,da,de,es}.json` — if user-facing strings changed (see
      `hsem-translation-sync`)

**A PR is not done until all affected docs are consistent with the implementation.**

## Commit Messages — Conventional Commits

Format: `<type>(<scope>): <description>`

Types: `feat`, `fix`, `chore`, `docs`, `refactor`, `perf`, `test`, `ci`

Scopes should be specific to the domain: `sensor`, `flow`, `config`, `planner`, `milp`, etc.

Examples:

```
fix(planner): correct cycle cost denominator — Fixes #444
feat(sensor): add temperature-adaptive charge rate — Fixes #123
```

## GitHub Operations — `gh` CLI (Primary), MCP Tools (When Available)

- **The `gh` CLI IS available and authenticated in the devcontainer** (`/usr/bin/gh`,
  installed via devcontainer features). Use it for GitHub API operations: PRs, issues,
  reviews, branches, releases.
- **GitHub MCP tools are not present in every session.** Never assume they exist. When
  both are available either path is fine; when they are not, `gh` is the only path.

| Operation                      | `gh` command                                           | MCP tool (when available)         |
| ------------------------------ | ------------------------------------------------------ | --------------------------------- |
| Create a PR                    | `gh pr create --base main --title ... --body-file -`   | `create_pull_request`             |
| Update a PR (title/body)       | `gh pr edit <n> --title ... --body-file -`             | `update_pull_request`             |
| Read a PR / diff / comments    | `gh pr view <n> --json ...` / `gh pr diff <n>`         | `pull_request_read`               |
| Review a PR                    | `gh pr review <n>`                                     | `pull_request_review_write`       |
| Create / update / close issues | `gh issue create` / `gh issue edit` / `gh issue close` | `issue_write` / `issue_read`      |
| List / search issues & PRs     | `gh issue list` / `gh search issues`                   | `list_issues` / `search_issues`   |
| Merge a PR                     | `gh pr merge <n>`                                      | `merge_pull_request`              |
| Create / list branches         | `git push -u origin <branch>`                          | `create_branch` / `list_branches` |

- **Multiline bodies:** pass `--body-file <path>`, or `--body-file -` and pipe a
  heredoc. Do not inline a long markdown body as a single shell argument.
- **Prefer `rtk gh ...`** — RTK filters `gh` output and cuts 26-87 % of the tokens.
- **Local git is still fine** for `git add` / `git commit` / `git checkout` / `git push`.

## Creating a PR

### PR Title

Must follow Conventional Commits format: `<type>(scope): <description>`

### PR Description Must Include

- Summary of changes
- Branch name
- Files changed
- What changed and why
- Tests added or updated
- Test and lint results
- Known limitations or open questions
- Any required configuration changes
- `Fixes #<ISSUE_NUMBER>` (if applicable)

### PR Scope Rules

- [ ] Single platform per PR
- [ ] No feature creep
- [ ] No mixed cleanups with features
- [ ] One issue per PR
- [ ] No unmerged dependencies

## Keeping an Open PR Up to Date

After every follow-up commit on a branch that already has an open PR:

1. **Update the PR title** if the scope or description has changed
2. **Update the PR body** to reflect ALL changes made so far
3. **Tick off** completed items in any checklist inside the PR description
4. **Never leave the PR description stale** after follow-up commits

### How to Update a PR

Use `gh pr edit <n> --title ... --body-file <path>` (or the `update_pull_request` MCP
tool when the session has it).

Always pass the body via `--body-file` — never inline a long markdown body as a single
shell argument.

## Merge Rules

Before merging ANY PR:

- [ ] All four quality gates pass (`./scripts/quality.sh all`)
- [ ] All CI/status checks are green
- [ ] Code review requirements are met (if applicable)
- [ ] Tests passing locally and in CI
- [ ] All documentation updated and consistent

**Never merge without explicit user permission.**

After merge, delete the branch locally and remotely, and remove the task's worktree:

```bash
git -C /workspaces/hsem worktree remove /workspaces/worktrees/hsem-<issue>
git -C /workspaces/hsem branch -D <type>/<issue>-<slug>
git -C /workspaces/hsem worktree prune
```

- `gh pr merge --squash --delete-branch` deletes the remote branch. The devcontainer's
  `gh` (2.100) also removes the local branch and its worktree, so check
  `git worktree list` and only remove what is left.
- Remove only your own worktree, and never one with uncommitted changes
  (`git -C <path> status --porcelain` must be empty).

## PR Review Request

If requesting a Copilot code review:

```bash
# Use the request_copilot_review tool
```

## Definition of Done

A PR is complete when:

- [ ] All tests pass locally and in CI
- [ ] New behavior is covered by tests
- [ ] Code follows project style and conventions
- [ ] All lint/type/quality checks pass
- [ ] Documentation is updated
- [ ] No secrets committed
- [ ] No technical debt introduced
- [ ] PR description is accurate and complete
