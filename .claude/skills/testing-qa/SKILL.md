---
name: testing-qa
description: Write and run automated tests (pytest, unittest, Jest, or shell checks) and report coverage of edge cases. Use when asked for tests or to verify behavior.
---

# Testing and QA

1. Find the existing test layout and framework. Match it.
2. Cover: normal input, empty or None input, boundary values, invalid types, error paths, and security cases.
3. Keep each test to one behavior with a clear name.
4. Use fakes or monkeypatch for network, subprocess, and clock. Do not call real APIs in tests.
5. Run the full suite and fix failures in the code under test when the code is wrong.
6. Report: total passed, total failed, and anything not covered.
