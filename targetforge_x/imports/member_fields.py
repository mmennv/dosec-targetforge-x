"""Allowlisted read projections for reviewed local membership lists."""

import json
import re

from .privacy import SENSITIVE_TEXT
from .raw_memberships import _id, _parsed, reviewed_observations
from ..reporting.gallery import public_url

COUNTS = (
    "followersCount",
    "friendsCount",
    "statusesCount",
    "mediaCount",
    "favouritesCount",
    "listedCount",
)


def _text(value):
    if not isinstance(value, str) or SENSITIVE_TEXT.search(value):
        return None
    # Don't propagate contact strings, external references or other accounts.
    if re.search(r"[@＠]|(?:\d[\s.()+-]*){7,}|https?://|www\.", value, re.I):
        return None
    return value


def _dict(value):
    return value if isinstance(value, dict) else {}


def _first(obj, *keys):
    return next((obj[k] for k in keys if obj.get(k) is not None), None)


def _fields(uid, profile, parsed, raw):
    handle = _first(profile, "username", "screen_name")
    name = _text(_first(profile, "displayname", "display_name", "name"))
    if (
        profile.get("protected") is not False
        or not isinstance(handle, str)
        or not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", handle)
        or not (name or "").strip()
    ):
        return None
    url = parsed.get("url")
    if not isinstance(url, str) or not re.fullmatch(
        rf"https://(?:x|twitter)\.com/{re.escape(handle)}/?", url, re.I
    ):
        url = None
    row = {
        "id": uid,
        "id_str": uid,
        "username": handle,
        "displayname": name,
        "url": url,
        "protected": False,
        "rawDescription": _text(
            _first(profile, "rawDescription", "description", "bio")
        ),
        "location": _text(profile.get("location")),
        "created": _first(profile, "created", "created_at"),
        "profileImageUrl": public_url(
            _first(profile, "profileImageUrl", "profile_image_url_https")
        ),
        "profileBannerUrl": public_url(
            _first(profile, "profileBannerUrl", "profile_banner_url")
        ),
    }
    if not isinstance(row["created"], str) or not re.fullmatch(
        r"[\dT:.+Z-]+", row["created"]
    ):
        row["created"] = None
    if row["profileImageUrl"] and not row["profileImageUrl"].startswith(
        (
            "https://pbs.twimg.com/profile_images/",
            "https://abs.twimg.com/sticky/default_profile_images/",
        )
    ):
        row["profileImageUrl"] = None
    if row["profileBannerUrl"] and not row["profileBannerUrl"].startswith(
        "https://pbs.twimg.com/profile_banners/"
    ):
        row["profileBannerUrl"] = None
    for field in COUNTS:
        value = profile.get(field)
        if value is None:
            value = parsed.get(field)
        if field == "favouritesCount" and value is None:
            value = parsed.get("favoritesCount")
        row[field] = value if type(value) is int and value >= 0 else None
    for field in ("verified", "blue"):
        flag = profile.get(field)
        row[field] = flag if type(flag) is bool else None

    extra = _dict(parsed.get("raw_extra"))
    for key in ("profile_image_shape", "profile_description_language"):
        row[key] = _text(raw.get(key, extra.get(key)))
    row["blueType"] = _text(
        _dict(raw.get("verification")).get("verified_type", parsed.get("blueType"))
    )
    row["translator_type"] = _text(
        _dict(raw.get("profile_translation")).get("translator_type")
    )
    professional = _dict(raw.get("professional", extra.get("professional")))
    row["professional_type"] = _text(professional.get("professional_type"))
    categories = professional.get("category")
    if isinstance(categories, list):
        row["categories"] = [
            {
                "id": _id(c.get("id")),
                "name": _text(c.get("name")),
                "icon_name": _text(c.get("icon_name")),
            }
            for c in categories
            if isinstance(c, dict)
        ]
    pins = _dict(raw.get("pinned_items")).get("tweet_ids_str", parsed.get("pinnedIds"))
    if isinstance(pins, list):
        row["pinnedIds"] = list(dict.fromkeys(_id(p) for p in pins if _id(p)))
    return row


def member_rows(app, access, doc, *, expanded, names_only=False):
    """Use the immutable source already verified for this request. Never return raw children."""
    if names_only:
        if not expanded or access.get("projection") != "indexed_names":
            return None
    elif access.get("inspect") is not True or (
        expanded and access.get("inspect_indexed") is not True
    ):
        return None
    direction = access["scope"]["dataset"]
    sample, denied = _parsed(doc, direction)
    indexed = isinstance(doc.get("raw", {}).get(direction), list)
    rows = []
    if not indexed and not expanded:
        # Legacy object-shaped imports have only a parsed sample.
        for uid, (_, item) in sample.items():
            if uid not in denied and (result := _fields(uid, item, item, {})):
                rows.append(result)
        return rows
    observations = reviewed_observations(app, access, names_only=names_only)
    if observations is None:
        return None
    for (
        _,
        dataset,
        uid,
        _,
        pointer,
        anchor,
        section,
        timestamp,
        encoded,
    ) in observations:
        if uid in denied or (not expanded and uid not in sample):
            continue
        profile = json.loads(encoded)
        position, parsed = sample.get(uid, (None, {}))
        if parsed and _first(parsed, "username", "screen_name") != profile["username"]:
            parsed, position = {}, None
        if not expanded:
            if parsed and (result := _fields(uid, parsed, parsed, {})):
                rows.append(result)
            continue
        raw = doc
        for token in pointer.split("/")[1:]:
            raw = raw[int(token)] if isinstance(raw, list) else raw[token]
        if _id(raw.get("rest_id")) != uid or dataset != direction:
            return None
        result = _fields(uid, profile, parsed, raw)
        if result and names_only:
            rows.append({"name": result["displayname"], "username": result["username"]})
        elif result:
            result["provenance"] = {
                "dataset": dataset,
                "source_pointer": pointer,
                "source_evidence_id": anchor,
                "section_evidence_id": section,
                "collected_at": timestamp,
                "parsed_pointer": f"/data/{direction}/{position}"
                if position is not None
                else None,
            }
            rows.append(result)
    return rows
