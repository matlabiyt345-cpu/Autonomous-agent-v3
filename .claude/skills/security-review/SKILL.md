---
name: security-review
description: Check code and config for security problems such as leaked secrets, injection, unsafe file access, and missing input validation. Use for security audits.
---

# Security review

1. Search for secret-shaped strings and for env-variable use in logs or URLs.
2. Check every subprocess call for shell injection. Prefer argument lists over `shell=True`.
3. Check file paths for traversal (`..`, absolute paths).
4. Check that errors do not print tokens, full URLs with keys, or stack traces to public output.
5. Report each finding with severity (high, medium, low), location, and fix. Do not print real secret values in the report.
