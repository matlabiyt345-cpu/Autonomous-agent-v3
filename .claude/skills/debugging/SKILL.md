---
name: debugging
description: Systematic root-cause debugging for failing tests, crashes, wrong output, or "it doesn't work" tasks. Use before changing code in response to an error.
---
# Debugging

1. **Reproduce first.** Run the exact failing command and capture the full error. If you cannot reproduce, say so and find out why (env, inputs, versions) before editing anything.
2. **Read the error from the bottom.** The last frame in your code is usually where to start; the message tells you what, the stack tells you where.
3. **Form one hypothesis, test it cheaply** (print/log, a one-line script, `grep` for callers, `git log -p -S<symbol>` to see when it broke). Do not change code to "see what happens" more than once.
4. **Fix the cause, not the symptom.** Do not add try/except, skip tests, loosen assertions, or hardcode expected values to make a check pass.
5. **Re-run the same reproduction** and then `verify`. A fix without a passing re-run is not a fix.
6. **Check for siblings:** `grep` for the same pattern elsewhere; fix all occurrences or report them.
7. If three hypotheses fail, widen the search: read the dependency's source/docs (`web_fetch`), minimise the repro, or bisect with `git`.
