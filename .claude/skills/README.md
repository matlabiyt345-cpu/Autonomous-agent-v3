# Skills

Each folder is a skill: `SKILL.md` (name + description frontmatter, then instructions) plus optional scripts.
The agent lists them in its prompt and loads one on demand with `use_skill`.

* `debugging`, `pr-workflow`, `actions-runner`, `repo-exploration`: written for this agent.
* `docx`, `pdf`, `pptx`, `xlsx`, `frontend-design`, `webapp-testing`, `mcp-builder`, `skill-creator`,
  `web-artifacts-builder`, `theme-factory`: copied from https://github.com/anthropics/skills (Apache License 2.0;
  each folder keeps its `LICENSE.txt`). Copyright Anthropic, PBC.

Add more with the `install_skill` tool (only permissively-licensed skills install) or by dropping a folder here.
Update the Anthropic ones by re-copying from the upstream repository.

The other skills (`web-research`, `testing-qa`, `code-review`, `security-review`, `video-visual-qa`, `git-workflow`, ...) came from the Opus-built repo. Both engines read this folder.
