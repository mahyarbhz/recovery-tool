"""Tests for URL parsing, strict origin matching, and related-origin separation."""

from __future__ import annotations

import pytest

from app.core.exceptions import InvalidUrlError
from app.core.url_parser import (
    DEFAULT_TARGET_URL,
    default_backup_filename,
    is_related_origin,
    parse_chromium_storage_key,
    parse_firefox_lsng_dirname,
    parse_origin,
)


def test_default_url_origin_and_filename():
    parsed = parse_origin(DEFAULT_TARGET_URL)
    assert parsed.origin == "https://clerk.mahyarbhz.blog"
    assert parsed.effective_port == 443
    assert parsed.to_firefox_lsng_dirname() == "https+++clerk.mahyarbhz.blog"
    assert parsed.to_firefox_legacy_scope() == "golb.zhbrayham.krelc.:https:443"
    assert default_backup_filename(parsed) == "website-backup-clerk-mahyarbhz-blog.json"


def test_normalizes_paths_case_and_default_ports():
    assert parse_origin("HTTPS://CLERK.MAHYARBHZ.BLOG/app/login?a=1#frag").origin == "https://clerk.mahyarbhz.blog"
    assert parse_origin("https://clerk.mahyarbhz.blog:443").origin == "https://clerk.mahyarbhz.blog"
    assert parse_origin("http://clerk.mahyarbhz.blog:80/").origin == "http://clerk.mahyarbhz.blog"


def test_distinguishes_protocols_subdomains_and_ports():
    base = parse_origin("https://clerk.mahyarbhz.blog").origin
    http_ver = parse_origin("http://clerk.mahyarbhz.blog").origin
    www_ver = parse_origin("https://www.clerk.mahyarbhz.blog").origin
    apex_ver = parse_origin("https://mahyarbhz.blog").origin
    port_ver = parse_origin("https://clerk.mahyarbhz.blog:8443").origin

    origins = {base, http_ver, www_ver, apex_ver, port_ver}
    assert len(origins) == 5


def test_related_origin_classification():
    target = parse_origin("https://clerk.mahyarbhz.blog")
    assert not is_related_origin("https://clerk.mahyarbhz.blog", target)
    assert is_related_origin("https://clerk.mahyarbhz.blog/^0https://other.example", target)
    assert is_related_origin("http://clerk.mahyarbhz.blog", target)
    assert is_related_origin("https://www.clerk.mahyarbhz.blog", target)
    assert is_related_origin("https://mahyarbhz.blog", target)
    assert is_related_origin("https://clerk.mahyarbhz.blog:8443", target)
    assert not is_related_origin("https://unrelated.example.com", target)


def test_chromium_and_firefox_key_helpers():
    assert parse_chromium_storage_key("https://clerk.mahyarbhz.blog") == ("https://clerk.mahyarbhz.blog", False)
    assert parse_chromium_storage_key("https://clerk.mahyarbhz.blog/^0https://foo.bar") == (
        "https://clerk.mahyarbhz.blog",
        True,
    )
    assert parse_firefox_lsng_dirname("https+++clerk.mahyarbhz.blog") == ("https://clerk.mahyarbhz.blog", False)
    assert parse_firefox_lsng_dirname("https+++clerk.mahyarbhz.blog+8443") == (
        "https://clerk.mahyarbhz.blog:8443",
        False,
    )
    assert parse_firefox_lsng_dirname("https+++clerk.mahyarbhz.blog^partitionKey=(https,other.com)") == (
        "https://clerk.mahyarbhz.blog",
        True,
    )


@pytest.mark.parametrize(
    "bad_url",
    ["", "   ", "clerk.mahyarbhz.blog", "ftp://clerk.mahyarbhz.blog", "https://", "https://bad:99999"],
)
def test_invalid_urls_raise_invalid_url_error(bad_url: str):
    with pytest.raises(InvalidUrlError):
        parse_origin(bad_url)
