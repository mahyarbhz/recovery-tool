"""Security, sensitive-data exclusion, masking, and privacy utilities.

CRITICAL INVARIANT:
Recovered localStorage keys/values MUST NEVER be written to diagnostic logs.
"""

from __future__ import annotations

import re
from typing import Iterable

PRIVACY_NOTICE = (
    "Privacy Notice: Your browser's localStorage may contain personal information, "
    "session identifiers, or authentication tokens. All scanning and export happen "
    "100% offline on your computer. Sensitive entries are masked and excluded by "
    "default; review the preview carefully and keep your exported JSON file safe."
)

# Token/credential patterns matched against key segments (case-insensitive).
DEFAULT_SENSITIVE_KEY_PATTERNS: tuple[str, ...] = (
    r"(?:^|[_\-.\s])password(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])passwd(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])pwd(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])secret(?:s)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])token(?:s)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])jwt(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])bearer(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])session(?:_?id)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])sid(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])csrf(?:_?token)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])xsrf(?:_?token)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])api_?key(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])private_?key(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])client_?secret(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])credential(?:s)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])oauth(?:_?[a-z0-9]+)?(?:$|[_\-.\s])",
    r"(?:^|[_\-.\s])auth(?:entication|_?token|_?session|_?key|_?state)?(?:$|[_\-.\s])",
    r"^__clerk_",
)

# Value-shape patterns (e.g., JWTs, Bearer tokens, PEM private keys).
_JWT_RE = re.compile(r"^eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")
_BEARER_RE = re.compile(r"^Bearer\s+[A-Za-z0-9\-._~+/]+=*$", re.IGNORECASE)
_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")


class SensitivityPolicy:
    """Configurable classifier identifying sensitive localStorage keys and values."""

    def __init__(
        self,
        key_patterns: Iterable[str] = DEFAULT_SENSITIVE_KEY_PATTERNS,
        extra_excluded_keys: Iterable[str] = (),
        inspect_values: bool = True,
    ) -> None:
        self._compiled_patterns = [re.compile(p, re.IGNORECASE) for p in key_patterns]
        self._exact_excluded_keys = {k.lower() for k in extra_excluded_keys}
        self._inspect_values = inspect_values

    def classify(self, key: str, value: str) -> tuple[bool, str | None]:
        """Return (is_sensitive, reason) without exposing any actual key/value content."""
        if key.lower() in self._exact_excluded_keys:
            return True, "Excluded by user configuration"

        # Normalize camelCase boundaries so e.g. 'accessToken' or 'sessionId' matches cleanly.
        camel_split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
        for pattern in self._compiled_patterns:
            if pattern.search(key) or pattern.search(camel_split):
                return True, f"Key matched sensitive pattern ({pattern.pattern})"

        if self._inspect_values and value:
            stripped = value.strip()
            if _JWT_RE.match(stripped):
                return True, "Value appears to be a JSON Web Token (JWT)"
            if _BEARER_RE.match(stripped):
                return True, "Value appears to be a Bearer credential"
            if _PEM_RE.search(stripped):
                return True, "Value appears to contain a private key"

        return False, None


def mask_value(value: str, *, reveal: bool = False, max_preview_chars: int = 160) -> str:
    """Return a masked or truncated preview string suitable for display."""
    if reveal:
        if len(value) > max_preview_chars:
            return f"{value[:max_preview_chars]}... (+{len(value) - max_preview_chars} chars)"
        return value
    if not value:
        return "[masked: empty string]"
    return f"•••••••• ({len(value)} chars)"
