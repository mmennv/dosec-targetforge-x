"""Content projection from file claims. No text-based ownership inference."""

import re
from io import BytesIO

from PIL import Image

from ..network.evidence import digest


def image_info(name, raw, slots):
    match = re.fullmatch(r"([1-9][0-9]{0,19})-([1-8])\.(jpe?g|png|webp)", name, re.I)
    if not match:
        raise ValueError("Expected a photo named POSTID-POSITION.jpg, .png or .webp")
    post_id, index, _ = match.groups()
    key = post_id, int(index)
    if key not in slots or slots[key]["type"] != "photo" or slots[key].get("file"):
        raise ValueError("No unique embedded photo at the supplied post and position")
    return dict(static_image(name, raw), post_id=post_id, position=key[1],
                link_basis="Operator-supplied download name and embedded media position")


def static_image(name, raw):
    ext = name.rsplit(".", 1)[-1].lower()
    if ext not in {"jpg", "jpeg", "png", "webp"}:
        raise ValueError("Expected a static JPEG, PNG or WebP")
    try:
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > 12_000_000 or getattr(img, "is_animated", False):
                raise ValueError("Oversized or animated image")
            if img.format != {"jpg": "JPEG", "jpeg": "JPEG"}.get(ext.lower(), ext.upper()):
                raise ValueError("Image extension mismatch")
            img.verify()
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
            img.load()
            if not 1 <= img.width <= 16384 or not 1 <= img.height <= 16384:
                raise ValueError("Unsupported image dimensions")
            return {
                "name": name,
                "mime": Image.MIME[img.format],
                "size": len(raw),
                "sha256": digest(raw),
                "width": img.width,
                "height": img.height,
            }
    except (OSError, SyntaxError, Image.DecompressionBombError, ValueError, EOFError, OverflowError):
        raise ValueError("Unsupported, mismatched, oversized or damaged image") from None


def preview_image(raw):
    # Generate a local preview without forwarding EXIF, original bytes or URLs.
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
        img.thumbnail((720, 480))
        out = BytesIO()
        img.convert("RGB").save(out, format="PNG")
        return out.getvalue()


def timeline(tweets, evidence_id):
    posts, media = {}, {}
    roots = set()
    visiting = set()

    def visit(t, depth):
        if depth > 4 or t.id in visiting:
            raise ValueError("Post nesting limit or reference cycle")
        row = t.model_dump(exclude_none=True, exclude={"retweeted", "quoted", "media"})
        row.update(
            post_id=t.id,
            published_at=t.created_at,
            evidence_id=evidence_id,
            reposted_post_id=t.retweeted.id if t.retweeted else None,
            quoted_post_id=t.quoted.id if t.quoted else None,
            is_retweet=bool(t.retweeted or t.is_retweet) if t.retweeted or t.is_retweet is not None else None,
            is_quote=bool(t.quoted or t.is_quote) if t.quoted or t.is_quote is not None else None,
        )
        row["media"] = [m.model_dump(exclude_none=True) for m in t.media]
        if posts.setdefault(t.id, row) != row:
            raise ValueError("Conflicting duplicate post")
        if len(posts) > 1500:
            raise ValueError("Too many referenced posts")
        for index, item in enumerate(row["media"], 1):
            media[t.id, index] = dict(item, post_id=t.id, position=index, evidence_id=evidence_id)
        visiting.add(t.id)
        for child in (t.retweeted, t.quoted):
            if child:
                visit(child, depth + 1)
        visiting.remove(t.id)

    for tweet in tweets:
        roots.add(tweet.id)
        visit(tweet, 0)
    for post in posts.values():
        post["timeline_entry"] = post["id"] in roots
        post["timeline_actor"] = post.get("author") if post["timeline_entry"] else None
        original = posts.get(post["reposted_post_id"])
        post["original_author"] = original.get("author") if original else None
    return list(posts.values()), media


def content_graph(posts, media):
    nodes, edges = {}, []

    def node(key, label, kind, data, evidence):
        nodes.setdefault(
            key,
            {
                "id": key,
                "label": label,
                "type": kind,
                "collected": True,
                "properties": data,
                "evidence_ids": evidence,
                "source_urls": [],
            },
        )

    def edge(src, dst, kind, evidence):
        edges.append(
            {
                "id": digest([src, dst, kind, evidence]),
                "source": src,
                "target": dst,
                "type": kind,
                "label": kind.upper(),
                "verification_status": "IMPORTED_CLAIM",
                "category": "observed_interaction",
                "evidence_ids": evidence,
                "source_urls": [],
            }
        )

    for row in posts:
        post = "post:" + row["id"]
        refs = [row["evidence_id"]]
        node(post, row["id"], "post", row, refs)
        actor = row.get("author")
        if actor and actor.get("rest_id"):
            account = "account:" + actor["rest_id"]
            node(account, "@" + actor["username"], "account", actor, refs)
            edge(account, post, "authored", refs)
        for field, kind in (("reposted_post_id", "reposts"), ("quoted_post_id", "quotes")):
            if row[field]:
                edge(post, "post:" + row[field], kind, refs)
    for item in media:
        if not item.get("post_id"):
            continue
        parent = "post:" + item["post_id"]
        slot = f"{parent}:media:{item['position']}"
        refs = [item["evidence_id"]]
        if item.get("file"):
            refs.append(item["file"]["evidence_id"])
        node(slot, item["type"], "media", item, refs)
        edge(parent, slot, "has_media", refs)
    return {
        "nodes": list(nodes.values()),
        "edges": edges,
        "metadata": {
            "edge_verification": "Imported file claims",
            "node_count": len(nodes),
            "edge_count": len(edges),
        },
    }


def freshness(posts):
    dates = [p.get("published_at") for p in posts if p["timeline_entry"]]
    dated = [d for d in dates if d]
    order = "unknown"
    if len(dated) == len(dates) and len(dated) > 1:
        order = (
            "descending"
            if dated == sorted(dated, reverse=True)
            else ("ascending" if dated == sorted(dated) else "mixed")
        )
    return {
        "timeline_entries": len(dates),
        "unknown_dates": len(dates) - len(dated),
        "newest_publication": max(dated, default=None),
        "oldest_publication": min(dated, default=None),
        "file_order": order,
        "ranked_sample": any(p.get("sample") for p in posts if p["timeline_entry"]),
    }
