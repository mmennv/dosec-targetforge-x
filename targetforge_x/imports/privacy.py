"""Redaction rules shared by offline imports and source previews."""

import re

PRIVATE = re.compile(
    r"password|passwd|cookie|authorization|secret|accesskey|apikey|privatekey|session|accountpool|"
    r"poolpath|accountsdb|proxy|token|credential|csrf|bearer|authheader|^auth$|^ct0$|^headers$|^pool$"
)
VIEWER = {
    "followedby",
    "followrequestsent",
    "livefollowing",
    "superfollowedby",
    "superfollowing",
    "muting",
    "blocking",
    "blockedby",
    "wantretweets",
}
SENSITIVE_TEXT = re.compile(
    r"(?i)(?:\bbearer\s+[a-z0-9._~+/-]{8,}|(?:auth_token|ct0|api[_-]?key|access_token|"
    r"sessionid|password|oauth_token|client_secret|cookie)\s*[:=]\s*\S+|"
    r"://[^/\s:@]+:[^/\s@]+@|(?:accounts|pool)\.sqlite)"
)


def member_text(value):
    if not isinstance(value, str) or SENSITIVE_TEXT.search(value):
        return None
    # Don't propagate contact strings, external references or other accounts.
    if re.search(r"[@＠]|(?:\d[\s.()+-]*){7,}|https?://|www\.", value, re.I):
        return None
    return value


def private_section(key):
    name = re.sub("[^a-z0-9]", "", key.lower())
    return bool(
        PRIVATE.search(name)
        or SENSITIVE_TEXT.search(key)
        or name in VIEWER
        or name
        in {"followers", "following", "verifiedfollowers", "members", "memberlist"}
    )


def clean(value, *, summary=False):
    """Hide credentials, viewer state and nested membership lists, including raw embeds."""
    if isinstance(value, list):
        return [clean(x, summary=summary) for x in value]
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            name = re.sub("[^a-z0-9]", "", key.lower())
            if private_section(key):
                if (
                    not summary
                    or isinstance(child, list)
                    or name not in {"followers", "following", "verifiedfollowers"}
                ):
                    continue
                if isinstance(child, dict):
                    child = {k: v for k, v in child.items() if k in SUMMARY_FIELDS}
            result[key] = clean(child, summary=summary)
        return result
    if isinstance(value, str) and SENSITIVE_TEXT.search(value):
        return "[withheld]"
    return value


SUMMARY_FIELDS = {
    "reported_profile_count",
    "collected_count",
    "stop_reason",
    "status",
    "count",
    "operation_name",
    "query_id",
    "endpoint_url",
    "pages_fetched",
    "items_parsed",
    "placeholder_authors_detected",
    "http_statuses",
    "rate_limit_first",
    "rate_limit_last",
    "rate_limits",
    "best_effort_incomplete",
    "raw_payload_sha256",
}
