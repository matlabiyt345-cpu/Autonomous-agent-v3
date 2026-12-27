---
name: api-integration
description: Call HTTP APIs safely with timeouts, retries, and error handling, and read their JSON responses. Use when code must talk to an external service.
---

# API integration

1. Read the API docs for the endpoint, method, and auth. Put keys in headers or the request body, never in the URL.
2. Set a timeout on every request. Retry only idempotent calls, with backoff, at most 3 times.
3. Check the HTTP status and parse errors. Do not print the full response if it may hold secrets.
4. Keep API keys in environment variables. Never hard-code them.
5. Test the code with a fake HTTP response. Do not call the live API in tests.
