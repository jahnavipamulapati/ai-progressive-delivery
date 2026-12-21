import pytest

from incident_agent.scrub import scrub


@pytest.mark.parametrize("text, secret", [
    ("login failed password=hunter2 for user", "hunter2"),
    ('{"password": "hunter2", "user": "bob"}', "hunter2"),
    ("calling api with api_key: abc123def456", "abc123def456"),
    ("header Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi"),
    ("token=ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
    ("key AKIAABCDEFGHIJKLMNOP leaked", "AKIAABCDEFGHIJKLMNOP"),
    ("slack xoxb-1234567890-abcdefghij sent", "xoxb-1234567890-abcdefghij"),
    ("anthropic sk-ant-api03-AbCdEfGhIjKl", "sk-ant-api03-AbCdEfGhIjKl"),
    ("owner jahnavi.p@example.com failed", "jahnavi.p@example.com"),
])
def test_secrets_are_removed(text, secret):
    assert secret not in scrub(text)


@pytest.mark.parametrize("text", [
    "database error: connection refused: db:5433",
    "faults changed: {'error_rate': 1.0, 'latency_ms': 0}",
    "GET /api/items HTTP/1.1 500",
])
def test_ordinary_log_lines_are_untouched(text):
    assert scrub(text) == text


def test_scrub_is_idempotent():
    once = scrub("password=hunter2 and Bearer abc.def.ghi and bob@example.com")
    assert scrub(once) == once


def test_json_structure_survives():
    assert scrub('{"password": "hunter2", "user": "bob"}') == '{"password": "[REDACTED]", "user": "bob"}'
