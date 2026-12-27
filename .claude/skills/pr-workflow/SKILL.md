---
name: pr-workflow
description: Branch, commit, push and open a pull request cleanly from GitHub Actions. Use whenever the task changes repository source and git mode is pr.
---
# PR workflow

1. `git_status` to see what is dirty. Never commit secrets, `node_modules`, build output or unrelated files.
2. `git_branch` with `agent/<short-kebab-slug>` (never work on main).
3. Review your own change: `git_diff`. Remove debug prints, dead code, accidental edits.
4. `verify` must be green (or explain precisely why a failure is pre-existing).
5. `git_commit` with an imperative first line (<=72 chars), optional body explaining why.
6. `git_push`, then `git_pr` with: **What** changed, **Why**, **How tested** (commands + results), and any follow-ups.
7. If PR creation fails with 403, the repo setting "Allow GitHub Actions to create and approve pull requests" is off: leave the pushed branch and tell the user the branch name in `done`.
