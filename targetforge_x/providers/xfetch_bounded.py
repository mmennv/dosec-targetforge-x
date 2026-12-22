"""One-page xfetch timelines, explicit search compatibility and reviewed audience reads.

Refuse timeline collection before any lookup unless upstream billing is bounded.
"""

import json
from dataclasses import dataclass
from itertools import zip_longest

from ..collection.normalizer import USERNAME_RE
from ..models import utc_now
from ..network import pilot
from ..network.evidence import digest
from ..network.xfetch import valid_id
from .base import (
    DatasetPage,
    DatasetSummary,
    PostsFetch,
    ProviderCollection,
    ProviderError,
    ProviderAccessBlocked,
    ProviderMalformedResponse,
)
from .xfetch_provider import (
    XFetchProvider,
    TIMELINE_BUDGET,
    compatible_maximum,
    timeline_maximum,
    _compact_post,
    account_from_xfetch_user,
    post_from_xfetch_tweet,
)

NAMES = ("profile", "posts", "replies", "followers", "following", "mentions", "media")
CURSOR_STOPS = {"next_page", "empty_page_with_cursor"}


@dataclass
class Budget:
    provider: XFetchProvider
    requests: int
    credits: int
    stopped: str | None = None

    def read(self, path, ceiling, params=None):
        if self.stopped:
            raise ProviderError("Earlier request stopped collection", code=self.stopped)
        if self.requests <= 0 or self.credits < ceiling:
            code = (
                "credit_budget_exhausted"
                if self.credits < ceiling
                else "request_budget_exhausted"
            )
            raise ProviderError("Request exceeds remaining local budget", code=code)
        self.requests -= 1
        self.credits -= ceiling
        try:
            raw = self.provider._request(path, params=params)
        except ProviderError as exc:
            self.stopped = exc.code
            raise
        charge = raw.request_metadata.get("credits_charged")
        balance = raw.request_metadata.get("credits_remaining")
        if type(charge) is not int or charge < 0 or type(balance) is not int:
            self.stopped = "missing_credit_receipt"
        elif charge > ceiling:
            self.stopped = "unexpected_charge"
        else:
            self.credits = min(self.credits, balance)
        return raw


def _payload(raw, kind):
    try:
        body = json.loads(raw.body)
        data = body["data"]
        meta = body.get("meta", {})
        if raw.endpoint.startswith("/2/"):
            token = meta.get("next_token")
            if body.get("errors") or ("result_count" in meta and meta["result_count"] != len(data)):
                raise ValueError
        else:
            token = meta.get("pagination", {}).get("next_token")
        if (
            raw.http_status != 200
            or "error" in body
            or not isinstance(data, kind)
            or token is not None
            and (not isinstance(token, str) or not token)
        ):
            raise ValueError
        return data, token
    except (KeyError, ValueError, AttributeError, TypeError) as exc:
        error = ProviderMalformedResponse("Invalid xfetch response envelope")
        error.response = raw
        raise error from exc


def _page(budget, path, params, maximum, ceiling, name, pages):
    try:
        raw = budget.read(path, ceiling, params)
        rows, token = _payload(raw, list)
    except ProviderError as exc:
        if isinstance(exc, ProviderMalformedResponse):
            budget.stopped = exc.code
        raw = getattr(exc, "response", None)
        if raw is not None and raw.body:
            pages.append(DatasetPage(dataset=name, raw=raw, error_code=exc.code))
        raise
    raw.request_metadata["dataset"] = name
    page = DatasetPage(
        dataset=name, raw=raw, next_cursor=token, available_count=len(rows)
    )
    pages.append(page)
    if len(rows) > maximum:
        budget.stopped = page.error_code = "over_limit"
        raise ProviderMalformedResponse(
            "Oversized response withheld", code="over_limit"
        )
    return page, rows


def _summary(name, limit, items, issue=None, *, mode=None):
    if len(items) > limit:
        issue = issue or "sample_limit"
        if name in ("mentions", "replies"):
            # Avoid dropping all received records on an active outgoing sample.
            out = [i for i in items if i["direction"] in ("authored", "outgoing")]
            inbound = [i for i in items if i["direction"] in ("received", "incoming")]
            items = [row for pair in zip_longest(out, inbound) for row in pair if row]
    returned = len(items)
    items = items[:limit]
    if issue == "rate_limited":
        status = "rate_limited"
    elif issue and items:
        status = "partial"
    elif issue in {
        "review_required",
        "unsupported_media",
        "credit_budget_exhausted",
        "request_budget_exhausted",
        "missing_credit_receipt",
        "unexpected_charge",
        "access_blocked",
        "not_attempted",
    }:
        status = "unavailable"
    elif issue in CURSOR_STOPS or issue in {"unresolved", "incomplete_page", "sample_limit"}:
        status = "partial"
    elif issue:
        status = "failed"
    else:
        status = "completed" if items else "empty"
    return DatasetSummary(
        dataset=name,
        requested_limit=limit,
        status=status,
        collected_count=len(items),
        returned_count=returned,
        items=items,
        error_code=None if name in {"posts", "replies", "mentions", "media"} and issue in CURSOR_STOPS else issue,
        mode=mode,
        stop_reason=issue or "exhausted",
    )


def _approved(profile, direction, limit, path, maximum):
    # Independent server review for each operation, including any ID enrichment.
    scope = digest(["bounded-xfetch-v1", profile.sha256, direction, limit, path])
    review = pilot.reviewed_policy(scope)
    return (
        review.reference
        and review.scope_sha256 == scope
        and review.expires_at
        and review.expires_at > utc_now()
        and review.public_target_confirmed
        and review.provider_permission
        and review.platform_permission
        and review.retention_permission
        and review.no_auto_topups
        and review.limit_guaranteed
        and review.maximum_charge == maximum
    )


def _members(budget, profile, subject, direction, limit, pages):
    path = f"/users/{subject}/{direction}"
    members = {}
    issue = None
    try:
        if not _approved(profile, direction, limit, path + "?mode=ids", 2):
            raise ProviderAccessBlocked(
                "Audience review required", code="review_required"
            )
        page, rows = _page(
            budget, path, {"mode": "ids", "limit": limit}, limit, 2, direction, pages
        )
        if page.next_cursor:
            issue = "next_page"
        for row in rows:
            uid = row.get("id") if isinstance(row, dict) else None
            if not valid_id(uid) or uid == subject or set(row) != {"id"}:
                issue = "incomplete_page"
                continue
            src, dst = (uid, subject) if direction == "followers" else (subject, uid)
            members[uid] = dict(
                id=uid,
                username=None,
                source_id=src,
                target_id=dst,
                captures=[page.raw.capture_id],
            )
        page.raw.entity_refs = [f"account:x:{uid}" for uid in members]
        if members:
            ids = ",".join(members)
            cost = len(members) + 1
            if not _approved(profile, direction, limit, "/users?ids=" + ids, cost):
                raise ProviderAccessBlocked(
                    "Name review required", code="review_required"
                )
            lookup, users = _page(
                budget,
                "/users",
                {"ids": ids},
                len(members),
                cost,
                direction + "_lookup",
                pages,
            )
            seen = set()
            for user in users:
                uid = user.get("id") if isinstance(user, dict) else None
                if not valid_id(uid) or uid not in members or uid in seen:
                    issue = "incomplete_page"
                    continue
                seen.add(uid)
                handle = user.get("username")
                if (
                    user.get("status") not in (None, "active")
                    or not isinstance(handle, str)
                    or not USERNAME_RE.fullmatch(handle)
                ):
                    continue
                members[uid]["username"] = handle
                members[uid]["captures"].append(lookup.raw.capture_id)
                lookup.raw.entity_refs.append(f"account:x:{uid}")
            if any(not item["username"] for item in members.values()):
                issue = "unresolved"
    except ProviderError as exc:
        issue = exc.code
    return _summary(
        direction, limit, list(members.values()), issue, mode="ids + user lookup"
    )


def _search(budget, account, query, limit, authored, pages, items, seen):
    name = "posts" if authored else "mentions"
    params = {"query": query, "limit": limit, "sort_order": "recency"}
    try:
        page, rows = _page(
            budget, "/search/recent", params, limit, limit + 1, name, pages
        )
    except ProviderError as exc:
        return [], exc.code
    page.raw.request_metadata["search_query"] = query
    return _tweet_rows(page, rows, account, limit, authored, items, seen)


def _timeline(budget, account, route, limit, pages, items):
    # /tweets/replies is itself a mixed timeline. A second /tweets read
    # would duplicate ordinary posts and incur a separate charge.
    if not valid_id(account.account_id) or account.protected is not False:
        raise ProviderAccessBlocked("Verified public target required")
    compatible = budget.provider.content_source == "compatible"
    maximum = compatible_maximum(limit) if compatible else timeline_maximum(route)
    path = f"/users/{account.account_id}/{route}"
    params = None
    if compatible:
        path = f"/2/users/{account.account_id}/tweets"
        params = {"max_results": maximum}
    try:
        page, rows = _page(
            budget, path, params,
            maximum, 1 + maximum, "posts", pages,
        )
    except ProviderError as exc:
        return [], exc.code
    return _tweet_rows(page, rows, account, limit, True, items, {}, timeline=True)


def _tweet_rows(page, rows, account, limit, authored, items, seen, *, timeline=False):
    raw = page.raw
    # A continuation token says nothing about the contents of a later page.
    issue = None
    if page.next_cursor:
        issue = "next_page" if rows else "empty_page_with_cursor"
        page.stop_reason = "requested_limit" if len(rows) == limit else issue
    posts = []
    keys = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or not valid_id(row.get("id"))
            or not valid_id(row.get("author_id"))
        ):
            issue = "incomplete_page"
            continue
        if authored and row["author_id"] != account.account_id:
            issue = "incomplete_page"
            continue
        if not authored and row["author_id"] == account.account_id:
            continue
        try:
            post = post_from_xfetch_tweet(
                row,
                provider=account.provider,
                collected_at=raw.fetched_at,
                account=account,
            )
        except (TypeError, ValueError, AttributeError):
            issue = "incomplete_page"
            continue
        if not post.created_at or post.text is None:
            issue = "incomplete_page"
        pid = post.post_id
        if pid in seen:
            if post.author_account_id != seen[pid]:
                issue = "incomplete_page"
            continue
        if timeline and len(posts) >= limit:
            page.stop_reason = "requested_limit"
            issue = issue or "sample_limit"
            break
        seen[pid] = post.author_account_id
        reply_user = row.get("in_reply_to_user_id")
        reply_user = reply_user if valid_id(reply_user) else None
        reply = not post.is_retweet and bool(post.in_reply_to_post_id or reply_user)
        source = {"captures": [raw.capture_id]}
        record = dict(_compact_post(post), **source)
        if authored:
            posts.append(post)
            # Canonical posts keep the full selected timeline for evidence,
            # media and content graphs. The dataset buckets are disjoint.
            if not timeline or not reply:
                items["posts"].append(record)
            for media in post.media:
                items["media"].append(
                    dict(
                        post_id=pid,
                        media_key=media.media_key,
                        type=media.media_type,
                        url=media.url,
                        preview_url=media.preview_url,
                        width=media.width,
                        height=media.height,
                        **source,
                    )
                )
        elif post.is_retweet:
            continue
        if reply and (authored or reply_user == account.account_id):
            items["replies"].append(
                dict(
                    record,
                    direction="authored" if authored else "received",
                    in_reply_to_user_id=reply_user,
                    is_reply=True,
                )
            )
        if not post.is_retweet:
            for mention in post.mentions:
                handle = mention.username
                if not authored and handle.lower() != account.username.lower():
                    continue
                key = (pid, handle.lower())
                if key in keys:
                    continue
                keys.add(key)
                items["mentions"].append(
                    dict(
                        post_id=pid,
                        author_id=post.author_account_id,
                        author_username=post.author_username,
                        mentioned_username=handle,
                        direction="outgoing" if authored else "incoming",
                        text=post.text,
                        created_at=record["created_at"],
                        **source,
                    )
                )
        raw.entity_refs.append(f"post:x:{pid}")
    if authored and page.stop_reason == "requested_limit" and len(posts) < limit:
        page.stop_reason = "incomplete_page"
    return posts, issue


def collect(provider, username, limit, requested, max_requests, credit_budget):
    if max_requests is not None and (type(max_requests) is not int or max_requests < 1):
        raise ValueError("Expected a positive request budget")
    if credit_budget is not None and (
        type(credit_budget) is not int or credit_budget < 0
    ):
        raise ValueError("Expected a nonnegative credit budget")
    if (
        not USERNAME_RE.fullmatch(username)
        or type(limit) is not int
        or not 1 <= limit <= 10
    ):
        raise ValueError("Bounded xfetch requires a username and limit from 1 to 10")
    if set(requested) - set(NAMES) - {"search"} or any(
        type(n) is not int or n < 1 or n > 10 for n in requested.values()
    ):
        raise ValueError("Invalid bounded dataset limits")
    if requested.get("profile", 1) != 1 or requested.get("posts", limit) > limit:
        raise ValueError("The profile and post limits do not match this scope")
    if "search" in requested:
        requested = dict(requested)
        count = requested.pop("search")
        requested.setdefault("mentions", count)
        requested.setdefault("media", count)
    n = min(limit, requested.get("posts", limit))
    compatible = provider.content_source == "compatible"
    use_timeline = provider.content_source != "recent_search"
    ceiling = TIMELINE_BUDGET if use_timeline else 49
    budget = Budget(
        provider,
        min(7, max_requests if max_requests is not None else 7),
        min(ceiling, credit_budget or ceiling),
    )
    route = "tweets/replies" if "replies" in requested else "tweets"
    if use_timeline:
        # Reserve the flat profile lookup too. A failed preflight spends nothing.
        if compatible:
            compatible_maximum(n, budget.credits - 1)
            budget.requests = min(2, budget.requests)
        else:
            timeline_maximum(route, budget.credits - 1)
        if budget.requests < 2:
            raise ProviderAccessBlocked("Profile plus timeline requires two requests.")
    raw = budget.read(f"/users/by-username/{username}", 1)
    user, _ = _payload(raw, dict)
    if (
        not valid_id(user.get("id"))
        or not isinstance(user.get("username"), str)
        or user["username"].lower() != username.lower()
    ):
        raise ProviderMalformedResponse(
            "Profile identity mismatch or missing numeric ID"
        )
    if user.get("protected") is not False:
        raise ProviderAccessBlocked("Public profile status required")
    account = account_from_xfetch_user(
        user, provider=provider.provider_id, collected_at=raw.fetched_at
    )
    profile = dict(
        id=account.account_id,
        username=account.username,
        name=account.display_name,
        biography=account.bio,
        metrics=account.metrics,
        captures=[raw.capture_id],
    )
    complete_profile = (
        account.display_name
        and isinstance(user.get("description"), str)
        and {"followers_count", "following_count"} <= account.metrics.keys()
    )
    summaries = {
        "profile": _summary(
            "profile", 1, [profile], None if complete_profile else "incomplete_page"
        )
    }
    pages = []
    outbound = []
    items = {key: [] for key in NAMES}
    seen = {}
    if use_timeline:
        posts, outgoing_error = _timeline(budget, account, route, n, outbound, items)
    else:
        posts, outgoing_error = _search(
            budget, account, f"from:{username}", n, True, outbound, items, seen
        )
    # Keep nested objects in the canonical posts within the same sample cap.
    # Raw evidence stays byte-for-byte, including any additional attachments.
    remaining = requested.get("media", limit)
    for post in posts:
        post.media = post.media[:remaining]
        remaining -= len(post.media)
    timeline = [
        PostsFetch(
            raw=p.raw,
            posts=posts,
            available_count=p.available_count,
            next_cursor=p.next_cursor,
            error_code=p.error_code,
            partial=bool(outgoing_error),
        )
        for p in outbound
    ]
    incoming_error = budget.stopped
    if not use_timeline and {"replies", "mentions"} & requested.keys() and not budget.stopped:
        inbound = max(requested.get(k, 0) for k in ("mentions", "replies"))
        _, incoming_error = _search(
            budget, account, f"@{username}", inbound, False, pages, items, seen
        )
    # A cursor on one query must not mask a failure on the other.
    search_error = next(
        (reason for reason in (incoming_error, outgoing_error)
         if reason and reason not in CURSOR_STOPS),
        None,
    )
    for name in ("posts", "replies", "mentions", "media"):
        if name not in requested:
            continue
        if compatible and name == "media":
            summaries[name] = _summary(name, requested[name], [], "unsupported_media", mode="/2")
            continue
        issue = outgoing_error
        if name in ("mentions", "replies"):
            issue = search_error or incoming_error or outgoing_error
        if name == "posts" and outbound:
            outbound[0].raw.request_metadata["limit"] = n
        mode = "recent search sample"
        if use_timeline:
            mode = {"replies": "authored only", "mentions": "outgoing only"}.get(
                name, "user timeline sample"
            )
        if compatible and name == "replies":
            mode = "explicit references on sampled posts only"
        summaries[name] = _summary(name, requested[name], items[name], issue, mode=mode)
    if "mentions" in summaries:
        # Preserve raw bytes while limiting canonical, directed mentions to the selected rows.
        selected = {
            (i["post_id"], i["mentioned_username"].lower())
            for i in summaries["mentions"].items
            if i["direction"] == "outgoing"
        }
        for post in posts:
            if not post.is_retweet:
                post.mentions = [
                    m
                    for m in post.mentions
                    if (post.post_id, m.username.lower()) in selected
                ]
    if "posts" in summaries and outbound:
        summaries["posts"].returned_count = outbound[0].available_count or 0
    for name in ("followers", "following"):
        if name in requested:
            summaries[name] = (
                _summary(name, requested[name], [], "not_attempted")
                if budget.stopped
                else _members(
                    budget, raw, account.account_id, name, requested[name], pages
                )
            )
    limitations = [
        (
            "One user timeline page. Authored replies and outgoing mentions only. "
            "Received replies and incoming mentions were not requested. Coverage is not exhaustive."
            if use_timeline else
            "One recent sample per query. No historical search, retries or pagination. "
            "Received replies require an explicit target user ID. Missing results do not prove absence."
        ),
        "Media metadata describes attachments observed on posts, not original ownership.",
    ]
    if compatible:
        limitations.append("xfetch /2 omits media. No dedicated reply timeline was queried.")
    if any(d.error_code == "review_required" for d in summaries.values()):
        limitations.append(
            "Audience ID and username reads require scoped approval. Profile counts are not lists."
        )
    if budget.stopped:
        limitations.append(f"Further requests stopped: {budget.stopped}.")
    datasets = [summaries[k] for k in NAMES if k in summaries]
    partial = bool(budget.stopped) or any(
        s.status not in {"completed", "empty"} for s in datasets
    )
    return ProviderCollection(
        provider=provider.provider_id,
        account=account,
        profile_raw=raw,
        posts=posts,
        pages=timeline,
        dataset_pages=pages,
        datasets=datasets,
        dataset_limits=requested,
        partial=partial,
        error_code=budget.stopped or search_error,
        stop_reason=(
            outbound[0].stop_reason
            if outbound and outbound[0].stop_reason
            else "page_error" if outgoing_error else "exhausted"
        ),
        limitations=limitations,
    )
