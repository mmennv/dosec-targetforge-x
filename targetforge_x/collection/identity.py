"""X public profile target normalization.

Adapted from Scweet v5.9.0 ``Scweet/user_identity.py`` (MIT License,
Copyright (c) 2020 Altimis Teams): the profile host allow-list, reserved path
set, ``x.com/i/user/<id>`` handling, handle pattern (1-15 characters) and
canonical ``https://x.com/<handle>`` URL shape. Only pure string/URL parsing is
used; no Scweet transport, cookie or authentication code is involved.
See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

_HANDLE_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_USER_ID_PATTERN = re.compile(r"^[0-9]+$")

_PROFILE_HOSTS = {
    "x.com",
    "www.x.com",
    "m.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "m.twitter.com",
    "mobile.twitter.com",
}


_RESERVED_PATHS = {
    "home",
    "explore",
    "search",
    "notifications",
    "messages",
    "compose",
    "settings",
    "i",
    "login",
    "signup",
    "tos",
    "privacy",
    "about",
    "help",
    "intent",
    "share",
    "hashtag",
}


def _as_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_profile_url(value: str) -> tuple[Optional[dict[str, str]], Optional[str]]:
    """Parse a public X/Twitter profile URL into a canonical target.

    Returns ``(target, None)`` on success or ``(None, reason)``. The target
    contains either ``username`` or ``user_id`` plus ``normalized_url``.
    """

    raw = _as_str(value)
    if not raw:
        return None, "missing_url"

    candidate = raw if "://" in raw else f"https://{raw}"
    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        return None, "invalid_url"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None, "invalid_url"
    if parsed.netloc.lower() != parsed.hostname or parsed.params or "//" in parsed.path:
        return None, "invalid_url"
    if parsed.scheme.casefold() not in {"http", "https"}:
        return None, "invalid_scheme"
    host = (parsed.hostname or "").lower()
    if host not in _PROFILE_HOSTS:
        return None, "unsupported_host"

    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts:
        return None, "missing_path"

    if len(path_parts) == 3 and path_parts[0].lower() == "i" and path_parts[1].lower() == "user":
        user_id = _as_str(path_parts[2])
        if _USER_ID_PATTERN.fullmatch(user_id):
            return {
                "raw_url": raw,
                "user_id": user_id,
                "normalized_url": f"https://x.com/i/user/{user_id}",
            }, None
        return None, "invalid_user_id"

    if len(path_parts) != 1:
        return None, "non_profile_path"

    handle = _as_str(path_parts[0]).removeprefix("@")
    if not handle:
        return None, "missing_handle"
    if handle.lower() in _RESERVED_PATHS:
        return None, "reserved_path"
    if not _HANDLE_PATTERN.fullmatch(handle):
        return None, "invalid_handle"

    return {
        "raw_url": raw,
        "username": handle,
        "normalized_url": f"https://x.com/{handle}",
    }, None


def normalize_target_username(value: str) -> str:
    """Validate a handle (with optional ``@``) or extract it from a profile URL."""

    raw = _as_str(value)
    if not raw:
        raise ValueError("Username is required.")

    looks_like_url = (
        "://" in raw
        or "/" in raw
        or raw.split("/", 1)[0].casefold() in _PROFILE_HOSTS
    )
    if looks_like_url:
        parsed, reason = parse_profile_url(raw)
        if not parsed:
            raise ValueError(f"Invalid profile URL ({reason or 'invalid'}).")
        username = parsed.get("username")
        if not username:
            raise ValueError(
                "X user-ID URLs are not accepted as usernames; supply the public handle."
            )
        return username

    handle = raw.removeprefix("@")
    if handle.casefold() in _RESERVED_PATHS or not _HANDLE_PATTERN.fullmatch(handle):
        raise ValueError(
            "Username must be 1-15 letters, digits or underscores (a leading @ is accepted)."
        )
    return handle


def normalize_target_url(target_url: Optional[str], username: Optional[str] = None) -> Optional[str]:
    """Validate and canonicalize an optional profile URL.

    When both a handle and URL are supplied they must refer to the same public
    profile. User-ID URLs are kept in canonical form but cannot be cross-checked
    against a handle without extra API data, so they are accepted only in isolation.
    """

    if target_url is None:
        return None
    raw = _as_str(target_url)
    if not raw:
        return None
    parsed, reason = parse_profile_url(raw)
    if not parsed:
        raise ValueError(f"Invalid profile URL ({reason or 'invalid'}).")
    url_username = parsed.get("username")
    if username and not url_username:
        raise ValueError("Cannot cross-check a user ID against a handle.")
    if username and url_username and url_username.casefold() != username.casefold():
        raise ValueError(
            "target_url does not match target_username "
            f"({url_username!r} != {username!r})."
        )
    return parsed["normalized_url"]
