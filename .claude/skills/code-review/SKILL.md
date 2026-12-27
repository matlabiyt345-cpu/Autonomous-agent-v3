---
name: code-review
description: Review a code change for bugs, edge cases, security issues, and missing tests. Use before merging or when asked to check code quality.
---

# Code review

1. Read the diff (`git diff`) or the named files. Do not review files you did not read.
2. Check in this order: correctness, error handling, security (input, secrets, injection), concurrency, performance, readability.
3. For each finding give file:line, the risk, and a minimal fix.
4. Run the tests after any change you make. Report what passed.
5. Do not rewrite code the user did not ask you to change.
