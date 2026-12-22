"""Bounded, sequential twscrape reads. No files, cached results or provider fallback."""
import json
import time
from collections import defaultdict

from ..models import CapabilityName as Cap
from .base import (DatasetPage, DatasetSummary, PostsFetch, ProviderAccessBlocked,
                   ProviderCollection, ProviderError, ProviderMalformedResponse)
from .twscrape_provider import _index_raw_objects, _account_from_raw_user

NETWORK = ("followers", "following", "verified_followers")
DATASETS = ("profile", "about", "posts", "replies", "own_tweets", "context_tweets",
            "mentions", "media", *NETWORK, "referenced_tweets", "unavailable_references")
MAX_OPERATIONS = 18
MAX_REFERENCES = 8


def members(payload, raw, target, name, maximum):
    """Only explicit list entries count. Exclude embedded users and recommendations."""
    found = {}

    def visit(obj):
        if isinstance(obj, list):
            for child in obj:
                visit(child)
        elif isinstance(obj, dict):
            entry = obj.get("entryId", "")
            if entry:
                if not entry.startswith("user-"):
                    return
                item = obj.get("content", {}).get("itemContent", {})
                node = item.get("user_results", {}).get("result", {})
                if node.get("__typename") != "User" or item.get("promotedMetadata"):
                    return
                user = _account_from_raw_user(node, provider="twscrape", collected_at=raw.fetched_at)
                uid = user.account_id
                if not uid or uid == target or not user.username or entry != "user-" + uid:
                    return
                src, dst = (target, uid) if name == "following" else (uid, target)
                found[uid] = dict(id=uid, username=user.username, name=user.display_name,
                                  direction=name, source_id=src, target_id=dst, captures=[raw.capture_id])
                return
            for child in obj.values():
                visit(child)

    visit(payload)
    return list(found.values())[:maximum], len(found)


def post_row(post):
    return dict(id=post.post_id, post_id=post.post_id, author_id=post.author_account_id,
                author_username=post.author_username, text=post.text,
                created_at=post.created_at.isoformat() if post.created_at else None,
                conversation_id=post.conversation_id, in_reply_to_post_id=post.in_reply_to_post_id,
                quoted_post_id=post.quoted_post_id, reposted_post_id=post.reposted_post_id)


def collect(provider, username, limit, max_requests):
    """Each source gets at most one yielded page. Related records never become target posts."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid post limit")
    if max_requests is not None and (type(max_requests) is not int or max_requests < 1):
        raise ValueError("Invalid request budget")
    remaining = min(max_requests or MAX_OPERATIONS, MAX_OPERATIONS)
    deadline = time.monotonic() + 120
    profile = provider.get_profile(username)
    remaining -= 1
    account = profile.account
    target = account.account_id
    if not target or account.protected is not False:
        raise ProviderAccessBlocked("A verified public profile is required")
    approval = provider._approval
    caps = approval.capabilities
    n = min(10, limit)
    posts, pages, extras = {}, [], []
    groups = defaultdict(dict)
    issues, returned = {}, {}
    owners, references = {}, {}
    stop = "rate_limited" if profile.raw.request_metadata.get("x-rate-limit-remaining") == "0" else None
    source = f"https://x.com/{username}"

    def add(name, key, row, raw):
        entry = groups[name].setdefault(key, {**row, "captures": []})
        if raw.capture_id not in entry["captures"]:
            entry["captures"].append(raw.capture_id)

    add("profile", target, dict(id=target, username=account.username, name=account.display_name,
                                biography=account.bio, metrics=account.metrics), profile.raw)

    def read(name, method, arg, cap=n):
        nonlocal remaining, stop
        if provider._cancel.is_set():
            stop = "cancelled"
        if not remaining or time.monotonic() >= deadline:
            stop = stop or "request_budget_exhausted"
        if stop:
            issues[name] = stop
            return None
        remaining -= 1
        try:
            url = f"https://x.com/i/web/status/{arg}" if method == "tweet_details_raw" else source
            raw = provider._fetch_page(method, arg, cap, url)
            if raw.request_metadata.get("x-rate-limit-remaining") == "0":
                stop = "rate_limited"
            payload = json.loads(raw.body)
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
                raise ProviderMalformedResponse("No response data")
            if payload.get("errors"):
                issues[name] = "incomplete_page"
            return raw, payload
        except ProviderError as exc:
            issues[name] = exc.code
            if exc.code not in {"not_found", "malformed_response"}:
                stop = exc.code
        except (ValueError, TypeError, KeyError, AttributeError):
            issues[name] = "malformed_response"
        return None

    def observe(post, raw, origin):
        pid, author = post.post_id, post.author_account_id
        if not author or owners.setdefault(pid, author) != author or (
            pid in posts and posts[pid].created_at and post.created_at and posts[pid].created_at != post.created_at
        ):
            issues[origin] = "unconfirmed_author"
            return
        own = author == target
        if post.author_username and (post.author_username.casefold() == username.casefold()) != own:
            issues[origin] = "unconfirmed_author"
            return
        row = post_row(post)
        row["source"] = origin
        if own:
            if pid not in posts and len(posts) >= limit:
                issues[origin] = "sample_limit"
                return
            posts.setdefault(pid, post)
            add("own_tweets", pid, row, raw)
            if not post.in_reply_to_post_id:
                add("posts", pid, row, raw)
        elif origin in {"posts", "replies"}:
            add("context_tweets", pid, row, raw)
        for ref in post.references:
            if ref.post_id and (origin in {"posts", "replies", "from_target"} or
                                ref.author_account_id == target or
                                any(m.user_id == target for m in post.mentions)):
                references.setdefault(ref.post_id, []).append(pid)
            if ref.kind == "reply" and (own or ref.author_account_id == target):
                add("replies", pid, dict(row, direction="authored" if own else "received",
                                         in_reply_to_user_id=ref.author_account_id), raw)
        if not post.is_retweet:
            for mention in post.mentions:
                handle = mention.username
                if not handle:
                    continue
                if not own and not (mention.user_id == target or (
                        not mention.user_id and handle.casefold() == username.casefold())):
                    continue
                add("mentions", (pid, handle.casefold()),
                    dict(row, direction="outgoing" if own else "incoming",
                         mentioned_username=handle, mentioned_id=mention.user_id), raw)
        if own and Cap.MEDIA in caps:
            for media in post.media:
                add("media", (pid, media.media_key),
                    dict(post_id=pid, media_key=media.media_key, type=media.media_type,
                         url=media.url, width=media.width, height=media.height), raw)

    operations = [
        ("posts", Cap.POSTS, "user_tweets_raw", int(target)),
        ("replies", Cap.REPLIES, "user_tweets_and_replies_raw", int(target)),
        ("mentions", Cap.SEARCH, "search_raw", f"@{username}"),
        ("received", Cap.SEARCH, "search_raw", f"to:{username}"),
        ("from_target", Cap.SEARCH, "search_raw", f"from:{username}"),
    ]
    for name, permission, method, arg in operations:
        if permission not in caps:
            issues[name] = "review_required"
            continue
        response = read(name, method, arg)
        if not response:
            continue
        raw, payload = response
        try:
            batch = provider.normalize(raw).posts
        except (ValueError, TypeError, KeyError, AttributeError, ProviderError):
            issues[name] = "malformed_response"
            extras.append(DatasetPage(dataset="search", raw=raw, partial=True))
            continue
        selected = []
        for post in batch[:n]:
            if name in ("mentions", "received") and post.author_account_id == target:
                continue
            if name == "from_target" and post.author_account_id != target:
                issues[name] = "unconfirmed_author"
                continue
            observe(post, raw, name)
            if posts.get(post.post_id) is post:
                selected.append(post)
        if len(batch) > n:
            issues.setdefault(name, "sample_limit")
        returned[name] = len(batch)
        raw.entity_refs = [f"post:x:{p.post_id}" for p in batch[:n]]
        if name in ("posts", "replies", "from_target"):
            pages.append(PostsFetch(dataset=name, raw=raw, posts=selected,
                                    available_count=len(batch), partial=name in issues))
        else:
            extras.append(DatasetPage(dataset=name, raw=raw, available_count=len(batch),
                                      partial=name in issues))

    if not approval.about:
        issues["about"] = "review_required"
    elif response := read("about", "user_about_raw", username):
        raw, payload = response
        try:
            nodes, _, _ = _index_raw_objects(payload)
            node = nodes.get(target, {})
            info = node.get("about_profile")
            handle = (node.get("core") or {}).get("screen_name","")
        except (ValueError, TypeError, KeyError, AttributeError):
            info, handle = None, None
        if isinstance(info, dict) and isinstance(handle, str) and handle.casefold() == username.casefold():
            details = {k: info.get(k) for k in ("account_based_in", "location_accurate", "source", "username_changes")}
            add("about", target, dict(id=target, **details), raw)
            raw.entity_refs = [f"account:x:{target}"]
        else:
            issues["about"] = "identity_unconfirmed"
        extras.append(DatasetPage(dataset="about", raw=raw, available_count=len(groups["about"])))

    for name in NETWORK:
        if name not in approval.network or approval.network_target != username.casefold():
            issues[name] = "review_required"
            continue
        cap = min(n, approval.network_limit)
        response = read(name, name + "_raw", int(target), cap)
        if not response:
            continue
        raw, payload = response
        try:
            rows, count = members(payload, raw, target, name, cap)
        except (ValueError, TypeError, AttributeError, KeyError):
            issues[name] = "malformed_response"
            rows, count = [], 0
        returned[name] = count
        if count > cap:
            issues[name] = "sample_limit"
        for row in rows:
            groups[name][row["id"]] = row
        extras.append(DatasetPage(dataset=name, raw=raw, items=rows, available_count=count))

    # Only directly referenced, missing IDs. No recursive expansion.
    references = {key: links for key, links in references.items() if key not in owners}
    name = "referenced_tweets"
    if Cap.POST_LOOKUP not in caps:
        issues[name] = "review_required"
    else:
        if len(references) > MAX_REFERENCES:
            issues[name] = "sample_limit"
        for pid in list(references)[:MAX_REFERENCES]:
            response = read(name, "tweet_details_raw", int(pid))
            if not response:
                continue
            raw, _ = response
            try:
                detail = next((p for p in provider.normalize(raw).posts if p.post_id == pid), None)
            except (ValueError, KeyError, TypeError, AttributeError, ProviderError):
                detail = None
            if detail and detail.author_account_id:
                add(name, pid, dict(post_row(detail), referenced_by=list(dict.fromkeys(references[pid]))), raw)
                raw.entity_refs = [f"post:x:{pid}"]
            else:
                issues[name] = "unavailable_reference"
                add("unavailable_references", pid, {"id":pid, "referenced_by":references[pid]}, raw)
            extras.append(DatasetPage(dataset=name, raw=raw, available_count=int(detail is not None)))

    if Cap.MEDIA not in caps:
        issues["media"] = "review_required"
    datasets = []
    for name in DATASETS:
        rows = list(groups[name].values())
        issue = issues.get(name)
        if name in {"own_tweets","context_tweets","media","mentions","replies"}:
            affected = [issues[k] for k, *_ in operations if k in issues]
            issue = issue or stop or next((i for i in affected if i != "sample_limit"), None)
            if affected:
                issue = issue or "sample_limit"
        if name == "unavailable_references" and not rows:
            issue = issues.get("referenced_tweets")
        size = (1 if name in ("profile","about") else min(n,approval.network_limit or n) if name in NETWORK
                else MAX_REFERENCES if "reference" in name else limit if name in ("posts","own_tweets") else 3*n)
        if len(rows) > size:
            issue = issue or "sample_limit"
        rows = rows[:size]
        status = "completed" if rows else "empty"
        if issue:
            status = "partial" if rows else "rate_limited" if issue=="rate_limited" else (
                "unavailable" if issue in ("review_required","cancelled","request_budget_exhausted",
                                           "access_blocked","not_found") else "partial" if issue=="sample_limit" else "failed"
            )
        datasets.append(DatasetSummary(dataset=name, requested_limit=size, items=rows,
                        status=status, collected_count=len(rows), returned_count=max(len(rows),returned.get(name,0)),
                        mode="one page per operation", stop_reason=issue or "sample_only",
                        error_code=None if issue=="sample_limit" else issue))
    for page in extras:
        page.stop_reason = issues.get(page.dataset, "sample_only")
    return ProviderCollection(provider=provider.provider_id, account=account, profile_raw=profile.raw,
                posts=list(posts.values()), pages=pages, dataset_pages=extras, datasets=datasets,
                partial=bool(stop or issues), error_code=stop, stop_reason=stop or "sample_only",
                limitations=["One bounded sample per operation. Dataset memberships overlap.",
                             "Only target-authored posts enter the content graph. Follow observations do not prove affiliation."])
