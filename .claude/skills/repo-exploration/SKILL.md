---
name: repo-exploration
description: Fast, low-token way to understand an unfamiliar repository before changing it. Use at the start of any non-trivial coding task.
---
# Repo exploration

1. `list_files` depth 2, then `read_file` README/AGENTS.md/package.json/pyproject/requirements to learn language, entry points, scripts, test command.
2. `glob` for tests (`**/test_*.py`, `**/*.test.*`) to learn the testing style, and `.github/workflows/*` to learn how CI checks things.
3. To find where something lives, `grep` the symbol or an error string (use `files_only` first, then a narrow `grep` with `context=2`).
4. Read only the relevant region (`offset`/`limit`), and batch independent reads in one `calls` step.
5. Note conventions (naming, error handling, logging, imports) and mimic them.
6. Write the plan with `todo_write` before editing.
