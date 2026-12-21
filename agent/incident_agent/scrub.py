"""Removes secrets from text before it leaves the agent (for example to an AI model).

This errs on the side of redacting too much. It is applied to log lines when
they are collected, and Day 9 adds a second pass over the whole report.
"""
import re

_RULES = [
    # password=abc, "token": "abc", api_key: abc, Authorization: Bearer abc
    (re.compile(
        r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization)"
        r"([\"']?\s*[=:]\s*[\"']?)(?:Bearer\s+)?[^\s\"',;}&]+"
    ), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),      # GitHub tokens
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"), "[REDACTED]"),         # Anthropic keys
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[REDACTED]"),      # Slack tokens
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED]"),                # AWS access key ids
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
]


def scrub(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
