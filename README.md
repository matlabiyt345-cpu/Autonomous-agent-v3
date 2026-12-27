# Autonomous Agent v3 (two engines, runs on GitHub Actions)

An unattended coding agent: you give it a task (GitHub "Run workflow" or Telegram `/run ...`), it explores the repo,
plans, edits, runs tests, fixes failures, commits to a branch and opens a PR, then reports back on Telegram.

Two engines, picked automatically (`ENGINE=auto`):

| engine | when | what it is |
|---|---|---|
| **claude-code** (`agent/run.py`) | you have `DEEPSEEK_API_KEY` (or `ANTHROPIC_API_KEY`) | the real Claude Code CLI (`claude -p`) with its own Read/Edit/Bash/Grep tools, guard hook and `memory.md`. DeepSeek models are reached through DeepSeek's official Anthropic-compatible endpoint |
| **builtin** (`agent/main.py`) | only Gemini / Groq / unknown keys, or claude-code failed | the multi-provider loop below (DeepSeek/Gemini/Groq/unknown-key failover, PR flow, Telegram approvals) |

If claude-code fails and other keys exist, the builtin engine takes over automatically. Both engines share `.claude/skills/` (27 skills) and `CLAUDE.md`.

## 1. Setup (5 minutes)
1. Push this repo to GitHub.
2. **Settings -> Secrets and variables -> Actions**, add whichever keys you have:
   * `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY` - several keys per provider allowed (comma/newline separated; they rotate on rate limits).
   * `API_KEYS` - keys whose provider you don't know, one per line. The provider is auto-detected (key prefix, then probing the provider
     APIs) and the best chat model is picked from that provider's own model list. Optional forms: `groq:KEY`, `https://my.host/v1|KEY`.
   * Optional: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `CLOUDFLARE_URL` (see section 4).
3. **Settings -> Actions -> General**: Workflow permissions = *Read and write*, and tick *Allow GitHub Actions to create and approve pull requests*.
4. **Actions -> Autonomous AI Agent Runner -> Run workflow**, write the task. Start with: `Read the repo and write a summary of what it does to outputs/summary.md`.

## 2. Models
Only DeepSeek, Gemini and Groq are used, by their real model names:
| provider | fast (default) | strong (after 2 failed steps) |
|---|---|---|
| DeepSeek | `deepseek-flash` (non-thinking) | `deepseek-v4-pro` (thinking) |
| Gemini | `gemini-2.5-flash` | `gemini-2.5-pro` |
| Groq | `llama-3.3-70b-versatile` | - |

DeepSeek retired the old names `deepseek-chat`/`deepseek-reasoner` on 2026-07-24; they are only used if your key still lists them. Override with repo variables/secrets `DEEPSEEK_MODEL`, `GEMINI_MODEL`, `GROQ_MODEL` (+ `*_STRONG_MODEL`), comma separated = fallback order.
Names are checked against each key's `/models` list at start; if a name is missing the best available chat model is used instead.
Order: DeepSeek -> Gemini -> Groq (`LLM_MODE=deepseek|gemini|groq|fast|strong` forces a preference). On 429/5xx/timeout/bad JSON/oversized
prompt it fails over to the next key/provider automatically; revoked keys are dropped for the run.

## 3. What it can do (tools)
`read_file` (ranges) · `edit_file` (exact + indentation-tolerant, atomic multi-edit, instant syntax feedback, optional rollback) · `write_file` ·
`grep` · `glob` · `list_files` · `terminal` (secret-free shell, up to 900 s) · `verify` (auto-detects pytest / compileall / npm test+lint+typecheck,
or your `.agent.json` `{"verify": ["cmd"]}`) · `git_status/diff/log/branch/commit/push/pr` · `web_search` · `web_fetch` (SSRF-guarded) ·
`todo_write` (plan kept in context) · `use_skill` / `list_skills` / `install_skill` · `notify` · `send_file` · `visual_check`.
Read-only tools can be batched (up to 6 in parallel) in one step. `done` is refused once if files changed but `verify` wasn't run,
or if code changed in pr-mode without a commit. Put project rules in `AGENTS.md` / `CLAUDE.md` and the agent follows them.

## 4. Telegram + approvals (optional)
Deploy `cloudflare_worker.js` (vars: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `GH_OWNER`, `GH_REPO`, `GH_PAT`; optional `WEBHOOK_SECRET`; KV binding `APPROVALS`),
set the webhook (`https://api.telegram.org/bot<TOKEN>/setWebhook?url=<WORKER_URL>`), and add the Worker URL as secret `CLOUDFLARE_URL`.
Commands: `/run <task>` · `/run deepseek <task>` · `/run --nopr <task>` (no branch/PR, files stay in `outputs/`).
Dangerous actions (editing workflow files, deleting directories, pushing to main) ask you Yes/No on Telegram; without Telegram they are denied.

## 5. Skills
`.claude/skills/` holds 27 skills: `docx pdf pptx xlsx frontend-design webapp-testing mcp-builder skill-creator web-artifacts-builder theme-factory`
(Apache-2.0, from github.com/anthropics/skills, licenses kept), my `debugging pr-workflow actions-runner repo-exploration`, and 13 more from the Opus-built repo (`web-research`, `testing-qa`, `code-review`, `security-review`, `video-visual-qa`, ...).

## 6. Tests (no API keys needed)
`python -m pytest -q` (346 tests: guard hook, redaction, claude-code engine, engine selection) and `python tests/engine/test_llm.py && python tests/engine/test_tools.py && python tests/engine/test_agent_e2e.py` (needs `git` and `pytest`). They run against a local mock of
the three provider APIs; real providers/Actions/Telegram are only exercised once you add your secrets.

## Security notes
* builtin engine: the agent shell runs with every secret stripped from its environment.
* claude-code engine: the CLI needs the key in its own process, so the agent shell can in principle reach it. The guard hook blocks `printenv`, `$KEY` names, `os.environ`/`process.env` and `.env` files, and outputs are redacted, but this is best-effort. Use a DeepSeek key with a low spending limit.
* Workflow files, `.claude/hooks` and `.claude/settings.json` cannot be edited by the claude-code agent; the builtin engine asks for Telegram approval.

## Honest limits
The claude-code + DeepSeek path follows the documented DeepSeek / Claude Code integration but was not run against the live API here. Quality tracks the model: DeepSeek/Gemini/Groq are good but not Claude-level on hard multi-file work. The loop, verification gates and fail-over
raise accuracy a lot but cannot guarantee any percentage. Outputs in `outputs/` and PRs survive the run; everything else on the runner is wiped.
