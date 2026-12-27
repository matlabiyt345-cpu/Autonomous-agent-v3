---
name: python-debugging
description: Find and fix Python errors, tracebacks, failing tests, and import problems. Use when a Python script or test fails.
---

# Python debugging

1. Reproduce the failure with the exact command. Save the full error.
2. Read the last traceback frame in the project code, not the library frame.
3. Form one hypothesis, change one thing, run again.
4. Fix the cause, not the symptom. Do not silence exceptions just to pass a test.
5. Add a regression test for the bug. Run `python -m pytest -q`.
6. Use `python -m py_compile` to check syntax after edits.
