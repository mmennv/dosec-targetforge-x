"""Bounded, sequential twscrape reads with durable per-operation checkpoints.

Each successful operation (profile, timeline/search, about, network sample or
referenced tweet lookup) is journaled together with its exact raw bytes before
the next network request is attempted. A resumed collection replays completed
operations offline from verified checkpoint bytes and never re-requests them.
Content sources default to one page. Optional subsequent pages require
an explicit, unambiguous bottom cursor and their own checkpoint.
"""
import json
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from ..models import CapabilityName as Cap
from .base import (PaginationPolicy, DatasetPage, DatasetSummary, PostsFetch, ProfileFetch,
                   ProviderAccessBlocked, ProviderCollection, ProviderError,
                   ProviderMalformedResponse, ProviderUpstreamDown)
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


def restore_profile(provider, username, raw):
    """Rebuild a verified profile from stored raw bytes without network I/O."""
    try:
        bundle = provider.normalize(raw)
    except Exception as exc:
        raise ProviderMalformedResponse("Stored profile response could not be normalized") from exc
    normalized = username.casefold().lstrip("@")
    matches = [
        account for account in bundle.accounts
        if account.account_id and (account.username or "").casefold() == normalized
    ]
    try:
        payload = json.loads(raw.body)
        root = (payload.get("data") or {}).get("user") or {}
        result = root.get("result") if isinstance(root, dict) else None
    except (ValueError, TypeError, AttributeError, UnicodeDecodeError):
        raise ProviderMalformedResponse("Stored profile response is malformed")
    if (
        len(matches) != 1
        or not isinstance(result, dict)
        or result.get("rest_id") != matches[0].account_id
    ):
        raise ProviderMalformedResponse("Profile identity mismatch")
    account = matches[0]
    if account.protected is not False:
        raise ProviderAccessBlocked("A confirmed public profile is required")
    return ProfileFetch(raw=raw, account=account, organizations=bundle.organizations)


def _decode_payload(raw):
    try:
        payload = json.loads(raw.body)
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise ProviderMalformedResponse("No response data") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ProviderMalformedResponse("No response data")
    return payload


def _reset_from_raw(raw):
    value = (raw.request_metadata or {}).get("x-rate-limit-reset")
    if isinstance(value, str) and value.strip().isdigit():
        try:
            return datetime.fromtimestamp(int(value.strip()), tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _reset_from_provider(provider):
    method = getattr(provider, "_pool_status", None)
    if not callable(method):
        return None
    try:
        status = method()
    except Exception:
        return None
    if not isinstance(status, dict):
        return None
    value = status.get("next_unlock_at")
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def _cursor_hashes(page):
    """Only persist fingerprints of cursors actually returned by a source."""
    if page is None:
        return None, None
    request_cursor = getattr(page, "request_cursor", None)
    token = getattr(page, "request_cursor", None) if getattr(page, "error_code", None) == "cursor_stalled" else getattr(page, "next_cursor", None)
    from ..evidence.hashing import cursor_hash
    return cursor_hash(request_cursor), cursor_hash(token)


def _bottom_cursor(payload):
    """Ignore embedded records, conflicting cursors and anything except an explicit bottom cursor."""
    found = set()
    def walk(obj):
        if isinstance(obj, list):
            for child in obj:
                walk(child)
        elif isinstance(obj, dict):
            if obj.get("__typename") in ("Tweet", "TweetWithVisibilityResults"):
                return
            if obj.get("cursorType") == "Bottom":
                value = obj.get("value")
                if isinstance(value, str) and 0 < len(value) <= 4096:
                    found.add(value)
                return
            for child in obj.values():
                walk(child)
    walk(payload.get("data"))
    return next(iter(found)) if len(found) == 1 else None


def collect(provider, username, limit, max_requests, checkpoint=None, policy=None):
    """Bounded sampling. Only content sources support opt-in extra pages."""
    if policy is not None and not isinstance(policy, PaginationPolicy):
        raise ValueError("Invalid pagination policy")
    configured = policy is not None
    policy = policy or PaginationPolicy()
    if set(policy.per_dataset_limits) - set(DATASETS) - {"received", "from_target"}:
        raise ValueError("Invalid pagination policy dataset")
    if not policy.safe_cursors_only or not policy.incremental_checkpoints or not policy.deferral_on_429 or policy.max_retries:
        raise ValueError("Unsafe pagination policy or automatic retries requested")
    caps_by_name = policy.per_dataset_limits
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid post limit")
    if max_requests is not None and (type(max_requests) is not int or max_requests < 1):
        raise ValueError("Invalid request budget")
    budget = min(max_requests or MAX_OPERATIONS, policy.max_requests or MAX_OPERATIONS, MAX_OPERATIONS)
    journal = checkpoint
    remaining = budget - (journal.state.requests_used if journal is not None else 0)
    remaining = max(0, remaining)
    deadline = time.monotonic() + min(120, policy.max_runtime_seconds or 120)
    pages_used = sum(op.status == "completed" for op in journal.operations) if journal else 0
    distinct = set()

    def reset_time():
        reset = _reset_from_provider(provider)
        if not reset and configured:
            reset = (datetime.now(timezone.utc) + timedelta(seconds=policy.deferral_seconds)).isoformat()
        return reset
    provider._require_open("collect_username")
    approval = provider._approval
    caps = approval.capabilities
    source = f"https://x.com/{username}"

    stored_profile = journal.get_operation("profile") if journal is not None else None
    fresh_profile = stored_profile is None
    if stored_profile is not None:
        if stored_profile.status != "completed":
            raise ProviderMalformedResponse("Stored profile checkpoint is incomplete")
        raw_profile = journal.load_raw("profile")
        profile = restore_profile(provider, username, raw_profile)
    else:
        if journal is not None and remaining <= 0:
            journal.record_stop(
                "request_budget_exhausted",
                error_code="request_budget_exhausted",
                progress={
                    "issues": {"profile": "request_budget_exhausted"},
                    "dataset_counts": {},
                    "returned_counts": {},
                    "stop_reason": "request_budget_exhausted",
                    "rate_limit_reset": None,
                },
            )
            raise ProviderUpstreamDown(
                "Request budget exhausted before profile", code="request_budget_exhausted"
            )
        if journal is not None:
            journal.reserve_request("profile")
        remaining -= 1
        try:
            profile = provider.get_profile(username)
            pages_used += 1
        except ProviderError as exc:
            if journal is not None:
                reset = reset_time() if exc.code == "rate_limited" else None
                journal.record_stop(
                    exc.code,
                    error_code=exc.code,
                    rate_limit_reset=reset,
                    progress={
                        "issues": {"profile": exc.code},
                        "dataset_counts": {},
                        "returned_counts": {},
                        "stop_reason": exc.code,
                        "rate_limit_reset": reset,
                    },
                )
            raise
    account = profile.account
    target = account.account_id
    if not target or account.protected is not False:
        raise ProviderAccessBlocked("A verified public profile is required")

    n = min(10, limit)
    posts, pages, extras = {}, [], []
    groups = defaultdict(dict)
    issues, returned = {}, {}
    owners, references = {}, {}
    stop = (
        "rate_limited"
        if fresh_profile and profile.raw.request_metadata.get("x-rate-limit-remaining") == "0"
        else None
    )
    reset_at = _reset_from_raw(profile.raw) if stop == "rate_limited" else None

    def progress():
        return {
            "issues": dict(issues),
            "dataset_counts": {name: len(rows) for name, rows in groups.items()},
            "returned_counts": dict(returned),
            "stop_reason": stop,
            "rate_limit_reset": reset_at,
        }

    def retain(kind, key):
        identity = (kind, key)
        if identity not in distinct and policy.overall_item_limit and len(distinct) >= policy.overall_item_limit:
            issues[kind] = "item_limit"
            return False
        distinct.add(identity)
        return True

    def add(name, key, row, raw):
        if key not in groups[name] and len(groups[name]) >= caps_by_name.get(name, 10000):
            issues[name] = "sample_limit"
            return
        entry = groups[name].setdefault(key, {**row, "captures": []})
        if raw.capture_id not in entry["captures"]:
            entry["captures"].append(raw.capture_id)

    add("profile", target, dict(id=target, username=account.username, name=account.display_name,
                                biography=account.bio, metrics=account.metrics), profile.raw)
    if journal is not None and fresh_profile:
        journal.record_operation(
            "profile",
            dataset="profile",
            raw=profile.raw,
            progress=progress(),
            target_account_id=target,
            item_count=1,
            returned_count=1,
        )
    elif journal is not None and stored_profile is not None:
        if journal.state.target_account_id and journal.state.target_account_id != target:
            raise ProviderMalformedResponse("Checkpoint target identity mismatch")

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
        if not retain("posts", pid):
            issues[origin] = "item_limit"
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

    def read(name, method, arg, cap=n, key=None, cursor=None):
        nonlocal remaining, stop, reset_at, pages_used
        key = key or f"operation:{name}"
        if provider._cancel.is_set():
            stop = "cancelled"
        if not remaining:
            stop = stop or "request_budget_exhausted"
        elif pages_used >= policy.max_pages:
            stop = stop or "page_limit"
        elif policy.overall_item_limit and len(distinct) >= policy.overall_item_limit:
            stop = stop or "item_limit"
        elif time.monotonic() >= deadline:
            stop = stop or "runtime_exceeded"
        if stop:
            issues[name] = stop
            if journal is not None:
                journal.record_stop(
                    stop,
                    error_code=stop,
                    rate_limit_reset=reset_at,
                    progress=progress(),
                )
            return None
        if journal is not None:
            journal.reserve_request(key)
        remaining -= 1
        try:
            url = f"https://x.com/i/web/status/{arg}" if method == "tweet_details_raw" else source
            raw = provider._fetch_page(method, arg, cap, url, **({"cursor": cursor} if cursor else {}))
            pages_used += 1
            if raw.request_metadata.get("x-rate-limit-remaining") == "0":
                stop = "rate_limited"
                reset_at = _reset_from_raw(raw) or reset_time()
            payload = _decode_payload(raw)
            if payload.get("errors"):
                issues[name] = "incomplete_page"
            return raw, payload
        except ProviderError as exc:
            issues[name] = exc.code
            if exc.code not in {"not_found", "malformed_response"}:
                stop = exc.code
                if exc.code == "rate_limited":
                    reset_at = reset_time()
                if journal is not None:
                    journal.record_stop(
                        stop,
                        error_code=exc.code,
                        rate_limit_reset=reset_at,
                        progress=progress(),
                    )
            elif journal is not None:
                journal.record_operation(
                    key,
                    status="terminal",
                    dataset=name,
                    error_code=exc.code,
                    progress=progress(),
                )
            return None
        except (ValueError, TypeError, KeyError, AttributeError):
            issues[name] = "malformed_response"
            if journal is not None:
                journal.record_operation(
                    key,
                    status="terminal",
                    dataset=name,
                    error_code="malformed_response",
                    progress=progress(),
                )
            return None

    def process_operation(name, response, cap, seen_ids):
        raw, payload = response
        if payload.get("errors"):
            issues[name] = "incomplete_page"
        try:
            batch = provider.normalize(raw).posts
        except (ValueError, TypeError, KeyError, AttributeError, ProviderError):
            issues[name] = "malformed_response"
            extras.append(DatasetPage(dataset="search", raw=raw, partial=True))
            return
        selected = []
        for post in batch[:cap]:
            seen_ids.add(post.post_id)
            if name in ("mentions", "received") and post.author_account_id == target:
                continue
            if name == "from_target" and post.author_account_id != target:
                issues[name] = "unconfirmed_author"
                continue
            observe(post, raw, name)
            if posts.get(post.post_id) is post:
                selected.append(post)
        if len(batch) > cap:
            issues.setdefault(name, "sample_limit")
        returned[name] = returned.get(name, 0) + len(batch)
        raw.entity_refs = [f"post:x:{p.post_id}" for p in batch[:cap]]
        if name in ("posts", "replies", "from_target"):
            page = PostsFetch(dataset=name, raw=raw, posts=selected,
                              available_count=len(batch), partial=name in issues)
            pages.append(page)
        else:
            page = DatasetPage(dataset=name, raw=raw, available_count=len(batch), partial=name in issues)
            extras.append(page)
        return page

    def replay_completed(key):
        raw = journal.load_raw(key)
        return raw, _decode_payload(raw)

    operations = [
        ("posts", Cap.POSTS, "user_tweets_raw", int(target)),
        ("replies", Cap.REPLIES, "user_tweets_and_replies_raw", int(target)),
        ("mentions", Cap.SEARCH, "search_raw", f"@{username}"),
        ("received", Cap.SEARCH, "search_raw", f"to:{username}"),
        ("from_target", Cap.SEARCH, "search_raw", f"from:{username}"),
    ]
    for name, permission, method, arg in operations:
        key = f"operation:{name}"
        if permission not in caps:
            issues[name] = "review_required"
            if journal is not None and journal.get_operation(key) is None:
                journal.record_operation(
                    key, status="skipped", dataset=name, error_code="review_required",
                    progress=progress(),
                )
            continue
        seen_tokens, seen_ids = set(), set()
        cursor = None
        maximum = min(limit, caps_by_name.get(name, limit))
        for number in range(policy.pages_per_source):
            cap = min(n, maximum - len(seen_ids))
            if cap <= 0:
                break
            page_key = key if not number else f"{key}:{number + 1}"
            stored = journal.get_operation(page_key) if journal is not None else None
            if stored and stored.status != "completed":
                issues[name] = stored.error_code or "malformed_response"
                break
            response = replay_completed(page_key) if stored else read(
                name, method, arg, cap, key=page_key, cursor=cursor
            )
            if not response:
                break
            raw, payload = response
            page = process_operation(name, response, cap, seen_ids)
            token = _bottom_cursor(payload) if page and policy.pages_per_source > 1 else None
            if token and token in seen_tokens:
                issues[name] = "cursor_cycle"
                token = None
            if page is not None:
                page.request_cursor, page.next_cursor = cursor, token
            if journal is not None and not stored:
                cursor_in, cursor_out = _cursor_hashes(page)
                journal.record_operation(
                    page_key, status="completed", dataset=name, raw=raw,
                    error_code=issues.get(name), progress=progress(),
                    item_count=len(groups.get(name, {})), returned_count=returned.get(name),
                    cursor_in_sha256=cursor_in, cursor_out_sha256=cursor_out,
                )
            if not token or issues.get(name) or not page.available_count:
                break
            if len(seen_ids) >= maximum or number + 1 == policy.pages_per_source:
                issues[name] = "sample_limit"
                break
            seen_tokens.add(token)
            cursor = token

    about_key = "about"
    if not approval.about:
        issues["about"] = "review_required"
        if journal is not None and journal.get_operation(about_key) is None:
            journal.record_operation(
                about_key, status="skipped", dataset="about", error_code="review_required",
                progress=progress(),
            )
    else:
        stored = journal.get_operation(about_key) if journal is not None else None
        if stored is not None:
            if stored.status == "completed":
                response = replay_completed(about_key)
            elif stored.status == "terminal":
                response = None
                issues["about"] = stored.error_code or "malformed_response"
            else:
                response = None
                issues["about"] = stored.error_code or "review_required"
        else:
            response = read("about", "user_about_raw", username, key=about_key)
        if response:
            raw, payload = response
            try:
                nodes, _, _ = _index_raw_objects(payload)
                node = nodes.get(target, {})
                info = node.get("about_profile")
                handle = (node.get("core") or {}).get("screen_name", "")
            except (ValueError, TypeError, KeyError, AttributeError):
                info, handle = None, None
            if isinstance(info, dict) and isinstance(handle, str) and handle.casefold() == username.casefold():
                details = {k: info.get(k) for k in ("account_based_in", "location_accurate", "source", "username_changes")}
                add("about", target, dict(id=target, **details), raw)
                raw.entity_refs = [f"account:x:{target}"]
            else:
                issues["about"] = "identity_unconfirmed"
            extras.append(DatasetPage(dataset="about", raw=raw, available_count=len(groups["about"])))
            if journal is not None and stored is None:
                page = extras[-1]
                cursor_in, cursor_out = _cursor_hashes(page)
                journal.record_operation(
                    about_key,
                    status="completed",
                    dataset="about",
                    raw=raw,
                    error_code="identity_unconfirmed" if issues.get("about") == "identity_unconfirmed" else None,
                    progress=progress(),
                    item_count=len(groups.get("about", {})),
                    cursor_in_sha256=cursor_in,
                    cursor_out_sha256=cursor_out,
                )

    for name in NETWORK:
        key = name
        if name not in approval.network or approval.network_target != username.casefold():
            issues[name] = "review_required"
            if journal is not None and journal.get_operation(key) is None:
                journal.record_operation(
                    key, status="skipped", dataset=name, error_code="review_required",
                    progress=progress(),
                )
            continue
        cap = min(n, approval.network_limit, caps_by_name.get(name, n))
        stored = journal.get_operation(key) if journal is not None else None
        if stored is not None:
            if stored.status == "completed":
                response = replay_completed(key)
            elif stored.status == "terminal":
                response = None
                issues[name] = stored.error_code or "malformed_response"
            else:
                response = None
                issues[name] = stored.error_code or "review_required"
        else:
            response = read(name, name + "_raw", int(target), cap, key=key)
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
            if retain("account", row["id"]):
                groups[name][row["id"]] = row
        extras.append(DatasetPage(dataset=name, raw=raw, items=rows, available_count=count))
        if journal is not None and stored is None:
            page = extras[-1]
            cursor_in, cursor_out = _cursor_hashes(page)
            journal.record_operation(
                key,
                status="completed",
                dataset=name,
                raw=raw,
                error_code="malformed_response" if issues.get(name) == "malformed_response" else None,
                progress=progress(),
                item_count=len(rows),
                returned_count=count,
                cursor_in_sha256=cursor_in,
                cursor_out_sha256=cursor_out,
            )

    # Only directly referenced, missing IDs. No recursive expansion.
    references = {key: links for key, links in references.items() if key not in owners}
    name = "referenced_tweets"
    if Cap.POST_LOOKUP not in caps:
        issues[name] = "review_required"
        if journal is not None and journal.get_operation("referenced_tweets") is None:
            journal.record_operation(
                "referenced_tweets", status="skipped", dataset=name,
                error_code="review_required", progress=progress(),
            )
    else:
        if len(references) > MAX_REFERENCES:
            issues[name] = "sample_limit"
        for pid in list(references)[:min(MAX_REFERENCES, caps_by_name.get(name, MAX_REFERENCES))]:
            key = f"reference:{pid}"
            stored = journal.get_operation(key) if journal is not None else None
            if stored is not None:
                if stored.status == "completed":
                    raw = journal.load_raw(key)
                    _decode_payload(raw)
                    response = (raw, None)
                elif stored.status == "terminal":
                    response = None
                    issues[name] = stored.error_code or "malformed_response"
                else:
                    response = None
                    issues[name] = stored.error_code or "review_required"
            else:
                response = read(name, "tweet_details_raw", int(pid), key=key)
            if not response:
                continue
            raw, _ = response
            try:
                detail = next((p for p in provider.normalize(raw).posts if p.post_id == pid), None)
            except (ValueError, KeyError, TypeError, AttributeError, ProviderError):
                detail = None
            if detail and detail.author_account_id and retain("posts", pid):
                add(name, pid, dict(post_row(detail), referenced_by=list(dict.fromkeys(references[pid]))), raw)
                raw.entity_refs = [f"post:x:{pid}"]
            else:
                issues[name] = "unavailable_reference"
                add("unavailable_references", pid, {"id": pid, "referenced_by": references[pid]}, raw)
            extras.append(DatasetPage(dataset=name, raw=raw, available_count=int(detail is not None)))
            if journal is not None and stored is None:
                page = extras[-1]
                cursor_in, cursor_out = _cursor_hashes(page)
                journal.record_operation(
                    key,
                    status="completed",
                    dataset=name,
                    raw=raw,
                    error_code="unavailable_reference" if not detail else None,
                    progress=progress(),
                    item_count=1 if detail else 0,
                    returned_count=int(detail is not None),
                    cursor_in_sha256=cursor_in,
                    cursor_out_sha256=cursor_out,
                )

    if Cap.MEDIA not in caps:
        issues["media"] = "review_required"
    datasets = []
    for name in DATASETS:
        rows = list(groups[name].values())
        issue = issues.get(name)
        if name in {"own_tweets", "context_tweets", "media", "mentions", "replies"}:
            affected = [issues[k] for k, *_ in operations if k in issues]
            issue = issue or stop or next((i for i in affected if i != "sample_limit"), None)
            if affected:
                issue = issue or "sample_limit"
        if name == "unavailable_references" and not rows:
            issue = issues.get("referenced_tweets")
        size = (1 if name in ("profile", "about") else min(n, approval.network_limit or n) if name in NETWORK
                else MAX_REFERENCES if "reference" in name else limit if configured else n)
        size = min(size, caps_by_name.get(name, size))
        if len(rows) > size:
            issue = issue or "sample_limit"
        rows = rows[:size]
        status = "completed" if rows else "empty"
        if issue:
            status = "partial" if rows else "rate_limited" if issue == "rate_limited" else (
                "unavailable" if issue in ("review_required", "cancelled", "request_budget_exhausted", "runtime_exceeded", "page_limit", "item_limit",
                                           "access_blocked", "not_found") else "partial" if issue == "sample_limit" else "failed"
            )
        datasets.append(DatasetSummary(dataset=name, requested_limit=size, items=rows,
                        status=status, collected_count=len(rows), returned_count=max(len(rows), returned.get(name, 0)),
                        mode="bounded pages" if policy.pages_per_source > 1 else "one page per operation", stop_reason=issue or "sample_only",
                        error_code=None if issue == "sample_limit" else issue))
    for page in extras:
        page.stop_reason = issues.get(page.dataset, "sample_only")
    if journal is not None:
        journal.update_progress({
            "issues": dict(issues),
            "dataset_counts": {item.dataset: item.collected_count for item in datasets},
            "returned_counts": {item.dataset: item.returned_count for item in datasets},
            "stop_reason": stop,
            "rate_limit_reset": reset_at,
        })
    return ProviderCollection(provider=provider.provider_id, account=account, profile_raw=profile.raw,
                posts=list(posts.values()), pages=pages, dataset_pages=extras, datasets=datasets,
                partial=bool(stop or issues), error_code=stop, stop_reason=stop or "sample_only",
                limitations=["One bounded sample per operation. Dataset memberships overlap.",
                             "Only target-authored posts enter the content graph. Follow observations do not prove affiliation."])
