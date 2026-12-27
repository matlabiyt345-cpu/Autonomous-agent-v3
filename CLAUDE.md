# Autonomous agent project

You are an autonomous agent running in GitHub Actions for one task. No human is available during the run, so make reasonable decisions and finish.

## Working rules
- Read `memory.md` first and follow its lessons.
- Pick matching skills from `.claude/skills/` by their descriptions and follow them.
- Prefer small `Edit` changes over full rewrites.
- Before finishing, run `python -m pytest -q` and fix any failures you caused.
- For video or image output, run `python -m agent.visual <file>` and open the frames with the Read tool to check them.
- Never read, print, or copy `.env` files, secrets, or environment variables.
- Never change `.github/workflows/`, `.claude/hooks/`, or `.claude/settings.json`. The guard blocks these.
- After the work, add one short reusable lesson to the `## Lessons` section of `memory.md` if you learned something. Keep it to one line.
- Final answer: 3 to 6 short lines. Say what changed, which tests passed, and any gaps. Do not include secrets.

@memory.md
