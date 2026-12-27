---
name: git-workflow
description: Use git safely to inspect history, create branches, commit, and prepare changes. Use for version-control tasks in the repo.
---

# Git workflow

1. Check state first: `git status` and `git log --oneline -5`.
2. Work on a branch for risky changes. Never force-push.
3. Commit with a clear message in the imperative mood. Stage specific files when possible.
4. Do not commit secrets, `.env` files, or generated files such as `__pycache__`.
5. Never change `.github/workflows/` through this skill. Report what should change instead.
