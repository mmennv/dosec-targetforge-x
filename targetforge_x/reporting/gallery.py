"""Derive gallery records from verified post evidence. Never resolve remote URLs."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from email.utils import parsedate_to_datetime
import hashlib
import re
from urllib.parse import parse_qsl, urlsplit

from ..imports.privacy import clean, private_section
from ..imports.twscrape_import import POST_SECTIONS

IMAGE_DIRS = {
    "media",
    "profile_images",
    "profile_banners",
    "card_img",
    "ext_tw_video_thumb",
    "amplify_video_thumb",
    "tweet_video_thumb",
}
VIDEO_DIRS = {"ext_tw_video", "amplify_video", "tweet_video"}
KINDS = {
    "photos": "photo",
    "videos": "video",
    "animated": "animated_gif",
    "gifs": "animated_gif",
}
RAW_SECTIONS = {
    "tweets",
    "replies_authored",
    "search",
    "referenced_tweets",
    "profile",
    "about",
}
URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.I)


def public_url(value, *, video=False):
    """Permit only retained HTTPS CDN locations and known non-authentication parameters."""
    if (
        not isinstance(value, str)
        or not value.startswith("https://")
        or len(value) > 2048
    ):
        return None
    try:
        u = urlsplit(value)
        if (
            u.fragment
            or not re.fullmatch(r"/[A-Za-z0-9._/-]+", u.path)
            or any(p in {".", "..", ""} for p in u.path.split("/")[1:])
            or not value.isascii()
            or "%" in u.query
            or re.search(r"[\s\\\x00-\x1f]", value)
        ):
            return None
        group = u.path.split("/")[1]
        params = parse_qsl(u.query, keep_blank_values=True, strict_parsing=True)
        if len(params) != len(dict(params)) or any(
            k not in ({"tag", "container"} if video else {"format", "name"})
            or not re.fullmatch(r"[\w-]{1,48}", v)
            for k, v in params
        ):
            return None
        if video:
            ok = (
                u.netloc == "video.twimg.com"
                and group in VIDEO_DIRS
                and u.path.lower().endswith(".mp4")
            )
        else:
            ok = (u.netloc == "pbs.twimg.com" and group in IMAGE_DIRS) or (
                u.netloc == "abs.twimg.com"
                and u.path.startswith("/sticky/default_profile_images/")
            )
        return value if ok else None
    except ValueError:
        return None


def filtered(value):
    """Keep original media properties without embedded user documents or signed locations."""
    if isinstance(value, dict):
        return {
            k: filtered(v)
            for k, v in value.items()
            if k
            not in {
                "source_user_results",
                "user_results",
                "user",
                "author",
                "source_response",
            }
            and k.casefold()
            not in {"signature", "sig", "signed_url", "policy", "key-pair-id"}
            and not private_section(k)
            and "://" not in k
        }
    if isinstance(value, list):
        return [filtered(v) for v in value]
    if isinstance(value, str):
        if "://" in value and not URL_PATTERN.search(value):
            return "[withheld URL]"

        def replace(m):
            url = m.group()
            if public_url(url) or public_url(url, video=True):
                return url
            if re.fullmatch(r"https://(?:x\.com|twitter\.com|t\.co)/[\w/-]+", url):
                return url
            return "[withheld URL]"

        return URL_PATTERN.sub(replace, value)
    return value


def media_properties(row, kind):
    """Parse available metadata without requiring an original or inventing a preview."""
    kind = {"gif": "animated_gif", "animated": "animated_gif", "image": "photo"}.get(
        kind, kind
    )
    if kind not in {"photo", "video", "animated_gif", "avatar", "banner", "card"}:
        kind = "unknown"
    movie = kind in {"video", "animated_gif"}
    info = row.get("video_info") or {}
    if not isinstance(info, dict):
        info = {}
    url = row.get("media_url_https") or row.get("mediaUrl") or row.get("url")
    preview = (
        row.get("preview_url")
        or row.get("thumbUrl")
        or row.get("previewUrl")
        or row.get("thumbnail_url")
    )
    variants = row.get("variants") or info.get("variants") or []
    original = public_url(url) or (public_url(url, video=True) if movie else None)
    playback = []
    if movie:
        for v in [
            url,
            row.get("videoUrl"),
            *(variants if isinstance(variants, list) else []),
        ]:
            if isinstance(v, dict):
                if (
                    v.get("content_type", v.get("contentType", "video/mp4"))
                    != "video/mp4"
                ):
                    continue
                v = v.get("url")
            src = public_url(v, video=True)
            if src and src not in playback:
                playback.append(src)
    thumb = public_url(preview) or (public_url(url) if movie else None)
    image = thumb or public_url(original)
    if (
        movie
        and original
        and original == thumb
        and not original.lower().endswith(".gif")
    ):
        original = next(iter(playback), None)
    if movie and not original and playback:
        original = playback[0]
    availability = row.get("ext_media_availability")
    blocked = isinstance(availability, dict) and availability.get("status") not in (
        None,
        "Available",
    )
    return {
        "kind": kind,
        "original_url": original,
        "thumbnail_url": thumb,
        "preview": image,
        "playback": playback,
        "blocked": blocked,
        "withheld": bool(
            (url and not original and not public_url(url))
            or (preview and not public_url(preview))
        ),
    }


def published(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
    except ValueError:
        try:
            return parsedate_to_datetime(value).isoformat()
        except (TypeError, ValueError, OverflowError):
            return None


def account_reference(obj):
    core = obj.get("core")
    core = core if isinstance(core, dict) else {}
    uid = obj.get("rest_id") or obj.get("id_str") or obj.get("id")
    handle = obj.get("username") or obj.get("screen_name") or core.get("screen_name")
    return {
        "account_id": str(uid)
        if uid and re.fullmatch("[0-9]{1,32}", str(uid))
        else None,
        "username": handle
        if isinstance(handle, str) and re.fullmatch("[A-Za-z0-9_]{1,15}", handle)
        else None,
    }


def build_gallery(report, doc, source):
    source_id = source["evidence_id"] if source else None
    posts = {p["post_id"]: p for p in report["posts"]}
    iid = report["investigation"]["investigation_id"]
    evidence = {
        e["evidence_id"]: e
        for e in report["evidence"]
        if e.get("investigation_id", iid) == iid
    }
    # An operation name alone does not establish that its body contains this subtree.
    # Missing or ambiguous matches fall back to the original import artifact.
    candidates = {}
    for eid, e in evidence.items():
        meta = e["request_metadata"]
        if (
            not meta.get("restricted")
            and e.get("current_verification", {}).get("section_matches") is True
        ):
            candidates.setdefault(meta.get("section"), []).append(eid)
    sections = {
        key: matches[0] for key, matches in candidates.items() if len(matches) == 1
    }
    items = {}
    urls = {}

    def add(
        row,
        kind,
        location,
        eid,
        pid=None,
        date=None,
        stored=False,
        text=None,
        *,
        pointer=None,
        account=None,
        context=None,
    ):
        if (
            not isinstance(row, dict)
            or not eid
            or eid not in evidence
            or not isinstance(kind, str)
        ):
            return
        if evidence[eid]["request_metadata"].get("restricted") and (
            stored or eid != source_id
        ):
            return
        props = media_properties(row, kind)
        kind = props["kind"]
        key = row.get("id_str") or row.get("id") or row.get("media_key")
        mid = (
            str(key)
            if isinstance(key, (int, str)) and not isinstance(key, bool)
            else None
        )
        if mid and not re.fullmatch(r"[A-Za-z0-9_:-]{1,128}", mid):
            mid = None
        identity_url = (
            props["original_url"]
            or next(iter(props["playback"]), None)
            or props["thumbnail_url"]
        )
        fallback = hashlib.sha256((identity_url or location).encode()).hexdigest()[:24]
        identity = kind + ":" + (mid or fallback)
        if not mid and identity_url:
            identity = urls.get((kind, identity_url), identity)
        if identity_url:
            urls[(kind, identity_url)] = identity
        item = items.setdefault(
            identity,
            dict(
                key=identity,
                media_id=mid,
                **props,
                stored=False,
                posts=[],
                evidence_ids=[],
                observations=[],
                metadata=[],
            ),
        )
        item["stored"] |= stored
        item["blocked"] |= props["blocked"]
        item["withheld"] |= props["withheld"]
        for field in ("original_url", "thumbnail_url", "preview"):
            item[field] = item[field] or props[field]
        for src in props["playback"]:
            if src not in item["playback"]:
                item["playback"].append(src)
        if eid not in item["evidence_ids"]:
            item["evidence_ids"].append(eid)
        post = posts.get(pid)
        if pid and not any(p["id"] == pid for p in item["posts"]):
            item["posts"].append(
                {
                    "id": pid,
                    "stored": post is not None,
                    "created_at": post.get("created_at") if post else published(date),
                    "author": clean(post.get("author_username")) if post else None,
                    "text": filtered(clean(post.get("text") if post else text)),
                }
            )
        metadata = filtered(clean(row))
        if metadata not in item["metadata"]:
            item["metadata"].append(metadata)
        item["observations"].append(
            {
                "path": location,
                "source_pointer": pointer,
                "relationship": (
                    "normalized_post_reference"
                    if stored
                    else "import_field"
                    if eid == source_id
                    else "response_field"
                ),
                "evidence_id": eid,
                "post_id": pid,
                "context_post_id": context,
                **(account or {}),
                "metadata_index": item["metadata"].index(metadata),
            }
        )

    for n, row in enumerate(report["media"]):
        pid = row["post_id"]
        if (
            pid in posts
            and row["evidence_id"] == posts[pid]["evidence_id"]
            and row["evidence_id"] in evidence
        ):
            add(
                row,
                row["media_type"],
                f"normalized.media[{n}]",
                row["evidence_id"],
                pid,
                stored=True,
            )

    def visit(obj, path, eid, pointer, parent="", pid=None, date=None, text=None):
        if isinstance(obj, list):
            for i, x in enumerate(obj):
                visit(
                    x,
                    f"{path}[{i}]",
                    eid,
                    f"{pointer}/{i}",
                    parent,
                    pid,
                    date,
                    text=text,
                )
            return
        if not isinstance(obj, dict):
            return
        if obj.get("protected") is True or (
            isinstance(obj.get("privacy"), dict) and obj["privacy"].get("protected")
        ):
            return
        legacy = obj.get("legacy")
        if isinstance(legacy, dict) and legacy.get("protected"):
            return
        tweet = isinstance(legacy, dict) and (
            "full_text" in legacy or "conversation_id_str" in legacy
        )
        if tweet:
            pid = str(legacy.get("id_str") or obj.get("rest_id") or "") or None
            date = legacy.get("created_at")
            text = legacy.get("full_text")
        elif obj.get("__typename") == "Tweet":
            # Do not inherit an enclosing post ID across an incomplete nested result.
            pid = str(obj.get("rest_id") or "") or None
            date = None
            text = None
        if "rawContent" in obj and "media" in obj:
            pid = str(obj.get("id_str") or obj.get("id") or "") or None
            date = obj.get("date")
            text = obj.get("rawContent")
        if pid and not re.fullmatch(r"[0-9]{1,32}", pid):
            pid = None
        if not isinstance(text, str):
            text = None
        if parent in KINDS and ".media." in path:
            add(obj, KINDS[parent], path, eid, pid, date, text=text, pointer=pointer)
        if parent == "media" and (
            "media_url_https" in obj or "type" in obj and "id_str" in obj
        ):
            add(
                obj,
                obj.get("type", "unknown"),
                path,
                eid,
                pid,
                date,
                text=text,
                pointer=pointer,
            )
        if parent == "image_value" and obj.get("url"):
            add(obj, "card", path, eid, pid, date, text=text, pointer=pointer)
        for key, kind in (
            ("profileImageUrl", "avatar"),
            ("profileBannerUrl", "banner"),
            ("profile_image_url_https", "avatar"),
            ("profile_banner_url", "banner"),
        ):
            if obj.get(key):
                add(
                    {"url": obj[key]},
                    kind,
                    path + "." + key,
                    eid,
                    pointer=pointer + "/" + key,
                    account=account_reference(obj),
                    context=pid,
                )
        for kind in ("avatar", "banner"):
            image = obj.get(kind)
            if (
                isinstance(image, dict)
                and image.get("image_url")
                and not image.get("protected")
            ):
                add(
                    {"url": image["image_url"]},
                    kind,
                    path + "." + kind + ".image_url",
                    eid,
                    pointer=pointer + "/" + kind + "/image_url",
                    account=account_reference(obj),
                    context=pid,
                )
        if (
            parent in KINDS
            or parent == "image_value"
            or (parent == "media" and "type" in obj)
        ):
            return
        for key, v in obj.items():
            if (
                not private_section(key)
                and key not in {"source_user_results", "source_response"}
                and re.fullmatch(r"[\w@.-]+", key)
            ):
                visit(
                    v,
                    path + "." + key,
                    eid,
                    pointer + "/" + key,
                    key,
                    pid,
                    date,
                    text=text,
                )

    if doc and source:
        for section in (*POST_SECTIONS, "profile", "about"):
            visit(
                doc["data"].get(section),
                "data." + section,
                source["evidence_id"],
                "/data/" + section,
            )
        for section in sorted(RAW_SECTIONS):
            visit(
                (doc.get("raw") or {}).get(section),
                "raw." + section,
                sections.get(section, source["evidence_id"]),
                "/raw/" + section,
            )
    for item in items.values():
        if item.pop("blocked"):
            item.update(
                original_url=None,
                preview=None,
                thumbnail_url=None,
                playback=[],
                metadata=[],
                status="restricted",
            )
            for observation in item["observations"]:
                observation.pop("metadata_index", None)
        elif item["preview"] or item["playback"]:
            item["status"] = "unchecked"
        else:
            item["status"] = "withheld" if item["withheld"] else "metadata_only"
    used = {eid for item in items.values() for eid in item["evidence_ids"]}
    return {
        "investigation_id": iid,
        "source_evidence_id": source_id,
        "evidence": {
            eid: {
                k: e.get(k)
                for k in (
                    "endpoint",
                    "provider",
                    "retrieved_at",
                    "http_status",
                    "content_sha256",
                    "representation",
                    "current_verification",
                )
            }
            for eid, e in evidence.items()
            if eid in used
        },
        "source_sha256": source["sha256"] if source else None,
        "integrity": report["evidence_integrity"]["status"],
        "counts": dict(Counter(x["kind"] for x in items.values())),
        "relationships": sum(
            e["type"] == "has_media" for e in report["graph"]["edges"]
        ),
        "items": list(items.values()),
    }
