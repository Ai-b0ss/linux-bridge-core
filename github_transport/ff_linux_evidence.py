"""Bounded, zero-dependency secret redaction for Linux GitHub transport."""
from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEYS = (
    "token", "secret", "cookie", "password", "authorization",
    "credential", "api_key", "private_key", "x_ff3_key",
)

_PATTERNS = [
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{20,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}", re.I),
    re.compile(r"(X-FF3-Key\s*[:=]\s*)[A-Za-z0-9._~+/=-]{16,}", re.I),
]


def scrub_text(text: str) -> str:
    out = text
    for pat in _PATTERNS:
        out = pat.sub(
            lambda m: (m.group(1) if m.lastindex and m.group(1).endswith((" ", ":", "=")) else "") + "<redacted>",
            out,
        )
    return out


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(k): "<redacted>"
            if any(x in str(k).lower().replace("-", "_") for x in _SENSITIVE_KEYS)
            else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [redact(v) for v in value]
    return scrub_text(value) if isinstance(value, str) else value
