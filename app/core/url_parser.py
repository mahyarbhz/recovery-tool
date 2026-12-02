"""URL parsing, strict browser origin normalization, and related-origin matching."""

from __future__ import annotations

import dataclasses
import re
import urllib.parse

from app.core.exceptions import InvalidUrlError

DEFAULT_TARGET_URL = "https://clerk.mahyarbhz.blog"
_DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}


@dataclasses.dataclass(frozen=True)
class ParsedOrigin:
    """Normalized browser origin representation (scheme + host + optional non-default port)."""

    scheme: str
    host: str
    port: int | None

    @property
    def origin(self) -> str:
        if self.port is not None:
            return f"{self.scheme}://{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}"

    @property
    def effective_port(self) -> int:
        if self.port is not None:
            return self.port
        return _DEFAULT_PORTS[self.scheme]

    def to_firefox_lsng_dirname(self) -> str:
        """Return Firefox storage/default directory name for first-party origin."""
        if self.port is not None:
            return f"{self.scheme}+++{self.host}+{self.port}"
        return f"{self.scheme}+++{self.host}"

    def to_firefox_legacy_scope(self) -> str:
        """Return Firefox legacy webappsstore2 scope column value."""
        return f"{self.host[::-1]}.:{self.scheme}:{self.effective_port}"


def parse_origin(url_or_origin: str) -> ParsedOrigin:
    """Parse a user-supplied URL or origin string into a normalized ParsedOrigin.

    Does not perform any DNS lookup or network request.
    """
    raw = url_or_origin.strip()
    if not raw:
        raise InvalidUrlError("Website URL cannot be empty.")

    if "://" not in raw:
        raise InvalidUrlError(
            f"Website URL must include a protocol such as https:// or http:// (got {raw!r})."
        )

    try:
        split = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise InvalidUrlError(f"Invalid URL syntax: {exc}") from exc

    scheme = split.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise InvalidUrlError(
            f"Unsupported protocol {scheme!r}. Only 'https' and 'http' website origins are supported."
        )

    if not split.hostname:
        raise InvalidUrlError(f"Website URL does not contain a valid hostname: {raw!r}")

    try:
        host = split.hostname.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise InvalidUrlError(f"Invalid domain name in URL {raw!r}: {exc}") from exc

    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    try:
        port = split.port
    except ValueError as exc:
        raise InvalidUrlError(f"Invalid port in URL {raw!r}: {exc}") from exc

    if port is not None and not (1 <= port <= 65535):
        raise InvalidUrlError(f"Port number out of range (1-65535): {port}")

    if port is not None and _DEFAULT_PORTS[scheme] == port:
        port = None

    return ParsedOrigin(scheme=scheme, host=host, port=port)


def parse_chromium_storage_key(storage_key: str) -> tuple[str, bool]:
    """Split a Chromium storage_key into (base_origin, is_partitioned).

    First-party storage_key: 'https://clerk.mahyarbhz.blog' -> ('https://clerk.mahyarbhz.blog', False)
    Third-party partitioned: 'https://clerk.mahyarbhz.blog/^0https://other.com' -> ('https://clerk.mahyarbhz.blog', True)
    """
    if "/^" in storage_key:
        base, _rest = storage_key.split("/^", 1)
        return base, True
    return storage_key, False


def parse_firefox_lsng_dirname(dirname: str) -> tuple[str, bool] | None:
    """Parse a Firefox storage/default/<dirname> into (origin, is_partitioned) if HTTP(S)."""
    base_part, sep, _rest = dirname.partition("^")
    is_partitioned = bool(sep)

    if "+++" not in base_part:
        return None
    scheme, host_port = base_part.split("+++", 1)
    scheme = scheme.lower()
    if scheme not in _DEFAULT_PORTS or not host_port:
        return None

    # Port separator is '+' (not '+++'), e.g. clerk.mahyarbhz.blog+8443
    if "+" in host_port:
        host, port_str = host_port.rsplit("+", 1)
        if not port_str.isdigit():
            return None
        port = int(port_str)
        if _DEFAULT_PORTS[scheme] == port:
            return f"{scheme}://{host}", is_partitioned
        return f"{scheme}://{host}:{port}", is_partitioned

    return f"{scheme}://{host_port}", is_partitioned


def _registrable_suffix(host: str) -> str:
    """Return a conservative base-domain key for related-origin grouping (last 2 labels)."""
    clean = host.strip("[]").rstrip(".")
    parts = clean.split(".")
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return clean


def is_related_origin(candidate_storage_key: str, target: ParsedOrigin) -> bool:
    """Return True if candidate_storage_key is distinct from target.origin but closely related.

    Related means:
    - Partitioned third-party context for the same origin (e.g. 'https://clerk.mahyarbhz.blog/^0...')
    - Same host with different scheme (http vs https) or different port (:8443)
    - Parent domain or subdomain sharing the same base domain (e.g. mahyarbhz.blog, www.clerk.mahyarbhz.blog)
    """
    base_origin, is_partitioned = parse_chromium_storage_key(candidate_storage_key)
    if base_origin == target.origin:
        return is_partitioned

    try:
        cand = parse_origin(base_origin)
    except InvalidUrlError:
        return False

    if cand.host == target.host:
        return True

    target_base = _registrable_suffix(target.host)
    cand_base = _registrable_suffix(cand.host)
    if target_base == cand_base and (
        cand.host.endswith("." + target.host)
        or target.host.endswith("." + cand.host)
        or cand.host == target_base
        or target.host == cand_base
        or cand_base == target_base
    ):
        return True

    return False


def default_backup_filename(parsed: ParsedOrigin) -> str:
    """Build default backup filename, e.g. 'website-backup-clerk-mahyarbhz-blog.json'."""
    host_slug = re.sub(r"[^a-z0-9]+", "-", parsed.host.lower()).strip("-")
    if parsed.port is not None:
        return f"website-backup-{host_slug}-{parsed.port}.json"
    return f"website-backup-{host_slug}.json"
