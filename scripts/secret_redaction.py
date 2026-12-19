"""Small credential redaction helpers for safe user-facing errors."""
from __future__ import annotations

import re
import urllib.parse


NAMED_SECRET_PATTERN = re.compile(
    r"(?i)((?:serviceKey|SEOUL_BUS_API_KEY)\s*[=:]\s*)[^\s&<>\"']+"
)


def secret_variants(secret: object) -> set[str]:
    """Return common raw and URL-encoded representations of one secret."""
    if not isinstance(secret, str) or not secret:
        return set()
    variants = {secret}
    frontier = {secret}
    for _ in range(2):
        expanded = set()
        for value in frontier:
            expanded.update({
                urllib.parse.unquote(value),
                urllib.parse.unquote_plus(value),
                urllib.parse.quote(value, safe=""),
                urllib.parse.quote_plus(value, safe=""),
            })
        expanded.discard("")
        frontier = expanded - variants
        variants.update(expanded)
    return variants


def redact_credentials(message: object, *secrets: object) -> str:
    """Redact known secrets and named query/config credential values."""
    text = str(message)
    variants = set()
    for secret in secrets:
        variants.update(secret_variants(secret))
    for value in sorted(variants, key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    return NAMED_SECRET_PATTERN.sub(r"\1[redacted]", text)
