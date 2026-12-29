# Agent Memory

Lessons learned and a short run log. The agent reads this at the start of every run.

## Lessons
- Prefer Edit over Write for existing files to save tokens.
- Always run visual checks after rendering any video or image.
- Never print environment variables or put API keys in URLs; send them in headers or the request body.
- Compare uploaded replacements by hash before committing to verify the exact file content.

## Run log
