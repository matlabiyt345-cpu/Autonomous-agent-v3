import pytest

from agent.security import SECRET_ENV_NAMES, TOKEN_PATTERNS, redact

FAKE_ENV = {
    "ANTHROPIC_API_KEY": "sk-ant-api03-ABCDEFGH12345678",
    "GEMINI_API_KEY": "AIzaSyFAKEKEY1234567890ABCDE",
    "GROQ_API_KEY": "gsk_abcdefghijklmnopqrstu12",
    "TELEGRAM_BOT_TOKEN": "123456789:AAFakeTelegramTokenValue_xyz",
    "TELEGRAM_CHAT_ID": "987654321",
    "GITHUB_TOKEN": "ghp_abcdefghijklmnopqrstuvwxyz12",
    "CLOUDFLARE_URL": "https://worker.example.dev",
}


# 1. Each known secret name is masked when its value shows up in text.
@pytest.mark.parametrize("name", list(FAKE_ENV))
def test_each_env_secret_is_redacted(name):
    value = FAKE_ENV[name]
    out = redact(f"leak: {value} end", FAKE_ENV)
    assert value not in out
    assert "[REDACTED]" in out


# 2. Secret names are listed for redaction.
def test_secret_names_cover_all_fake_env():
    assert set(FAKE_ENV) <= set(SECRET_ENV_NAMES)


# 3. Empty input returns an empty string.
def test_redact_none_returns_empty():
    assert redact(None, FAKE_ENV) == ""


# 4. Empty string returns an empty string.
def test_redact_empty_string_returns_empty():
    assert redact("", FAKE_ENV) == ""


# 5. Plain text without secrets is unchanged.
def test_plain_text_unchanged():
    text = "Agent finished. 3 tests passed."
    assert redact(text, FAKE_ENV) == text


# 6. Short env values (under 6 chars) are not masked, to avoid mangling normal words.
def test_short_env_value_not_masked():
    out = redact("the id is 42 here", {"TELEGRAM_CHAT_ID": "42"})
    assert out == "the id is 42 here"


# 7. Missing env values are ignored.
def test_missing_env_ignored():
    assert redact("nothing here", {}) == "nothing here"


# 8. Whitespace around env values is stripped before matching.
def test_env_value_whitespace_stripped():
    out = redact("token=abcdefXYZ", {"GROQ_API_KEY": "  abcdefXYZ  "})
    assert "abcdefXYZ" not in out


# 9. Anthropic key shape is masked without env.
def test_anthropic_key_shape_masked_without_env():
    out = redact("key sk-ant-api03-QWERTYUIOP123456 used", {})
    assert "sk-ant-" not in out


# 10. Gemini key shape is masked without env.
def test_gemini_key_shape_masked_without_env():
    out = redact("AIzaSyABCDEFGHIJKLMNOPQRSTU1234", {})
    assert "AIza" not in out


# 11. Groq key shape is masked without env.
def test_groq_key_shape_masked_without_env():
    out = redact("gsk_ABCDEFGHIJKLMNOPQRSTUV12", {})
    assert "gsk_" not in out


# 12. GitHub token shape is masked without env.
def test_github_token_shape_masked_without_env():
    out = redact("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ12", {})
    assert "ghp_" not in out


# 13. Telegram bot token shape is masked without env.
def test_telegram_token_shape_masked_without_env():
    out = redact("bot 123456789:AAFakeTelegramTokenValue_xyz ok", {})
    assert "AAFakeTelegramTokenValue" not in out


# 14. key= query parameters are masked.
def test_key_query_param_masked():
    out = redact("https://x.test/a?key=SUPERSECRETVALUE&alt=json", {})
    assert "SUPERSECRETVALUE" not in out
    assert "alt=json" in out


# 15. token= query parameters are masked.
def test_token_query_param_masked():
    out = redact("GET /x?token=abcdef123456 done", {})
    assert "abcdef123456" not in out


# 16. api_key= query parameters are masked.
def test_api_key_query_param_masked():
    out = redact("GET /x?api_key=zzzzzz99 done", {})
    assert "zzzzzz99" not in out


# 17. A secret that appears several times is masked everywhere.
def test_repeated_secret_masked_everywhere():
    value = FAKE_ENV["GROQ_API_KEY"]
    out = redact(f"{value} and {value}", FAKE_ENV)
    assert value not in out
    assert out.count("[REDACTED]") == 2


# 18. Overlapping env values are handled without crashing.
def test_overlapping_values_do_not_crash():
    out = redact("abcdefghij", {"GROQ_API_KEY": "abcdef", "GEMINI_API_KEY": "abcdefghij"})
    assert "abcdef" not in out


# 19. Non-string input is coerced to text.
def test_non_string_input_is_coerced():
    assert redact(12345, {}) == "12345"


# 20. The default env (os.environ) is used when env is None.
def test_default_env_used_when_none(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-live-value-1")
    assert "groq-live-value-1" not in redact("x groq-live-value-1 y")


# 21. Every token pattern compiles and is a regex object.
def test_token_patterns_are_compiled():
    assert TOKEN_PATTERNS and all(hasattr(p, "sub") for p in TOKEN_PATTERNS)


# 22. Redaction is idempotent.
def test_redaction_is_idempotent():
    once = redact("sk-ant-api03-QWERTYUIOP123456", {})
    assert redact(once, {}) == once


# 23. Text with a multi-line traceback keeps its line structure.
def test_multiline_structure_kept():
    text = "line1\nline2 " + FAKE_ENV["GROQ_API_KEY"]
    out = redact(text, FAKE_ENV)
    assert out.startswith("line1\nline2 ")


# 24. A Telegram URL that includes the bot token is fully masked.
def test_telegram_url_masked_by_env():
    url = f"https://api.telegram.org/bot{FAKE_ENV['TELEGRAM_BOT_TOKEN']}/getMe"
    out = redact(url, FAKE_ENV)
    assert FAKE_ENV["TELEGRAM_BOT_TOKEN"] not in out


# 25. Empty env values never match everything.
def test_empty_env_value_does_not_mask_text():
    assert redact("hello world", {"GROQ_API_KEY": ""}) == "hello world"
