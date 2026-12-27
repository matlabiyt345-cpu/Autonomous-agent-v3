---
name: actions-runner
description: Facts and limits of the GitHub Actions ubuntu runner this agent executes on (installs, timeouts, outputs, no GPU). Read when installing tools, rendering media, or running long jobs.
---
# Running on the GitHub Actions runner

- Ubuntu, 4 vCPU/16GB (public repos) or 2 vCPU/7GB (private), no GPU, ~14GB free disk, internet access, `sudo` without password.
- Hard job limit is set by the workflow (default 45 min). Run long commands with `terminal` `timeout` up to 900s; split bigger jobs into steps and check progress.
- Install: `pip install <pkg>`, `npm ci`/`npm install`, `sudo apt-get install -y <pkg>` (run `sudo apt-get update` first if needed). `ffmpeg`, `python3`, `node`, `git`, `jq` are preinstalled.
- Playwright/Chromium: `npx playwright install --with-deps chromium` (needs ~1-3 minutes).
- Put deliverables (videos, images, reports) in `outputs/`; the workflow uploads that folder as an artifact. Send small ones (<=50MB) to Telegram with `send_file`.
- The filesystem is wiped after the run: only committed files, uploaded artifacts and `agent_memory.json` survive.
- Never rely on interactive prompts: pass `-y`/`--yes`/`CI=1`.
