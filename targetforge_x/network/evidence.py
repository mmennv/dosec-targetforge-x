"""Network v1: raw page bytes -> scoped, replay-verifiable observations."""
import hashlib
import json
from collections import defaultdict
from itertools import groupby
from typing import Iterable

from .models import (
    CoverageSummary, FollowObservation, ListPage, NetworkAccount, NetworkBundle,
    NetworkEvidenceReference, NetworkPage, NetworkPageTrace, NetworkSnapshot, SyntheticPage,
)


def digest(value) -> str:
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def _page_key(page):
    return page.owner.account_id, page.direction, page.index


def _coverage(chain: list[ListPage]) -> CoverageSummary:
    previous = None
    seen = set()
    members = set()
    totals = set()
    unresolved = returned = 0
    for index, page in enumerate(chain, start=1):
        if page.index != index or page.cursor_in_sha256 != previous:
            raise ValueError("Missing page or broken cursor chain")
        if (page.stop_reason == "more") != (index < len(chain)):
            raise ValueError("Missing continuation or page after terminal response")
        if index > 1 and page.retrieved_at < chain[index - 2].retrieved_at:
            raise ValueError("Out-of-order retrieval")
        previous = page.cursor_out_sha256
        if previous:
            if previous in seen or page.stop_reason == "exhausted":
                raise ValueError("Cursor cycle or false exhaustion")
            seen.add(previous)
        elif page.stop_reason == "more":
            raise ValueError("Missing continuation cursor")
        if page.reported_total is not None:
            totals.add(page.reported_total)
        for member in page.members:
            returned += 1
            if member.account_id:
                members.add(member.account_id)
            else:
                unresolved += 1
    last = chain[-1]
    status = "unknown" if last.stop_reason == "unknown" else "partial"
    if last.stop_reason == "exhausted" and not unresolved and (not totals or totals == {len(members)}):
        status = "complete"
    return CoverageSummary(
        owner_id=last.owner.account_id, direction=last.direction, pages=len(chain),
        returned=returned, unresolved=unresolved, distinct_members=len(members),
        reported_total=next(iter(totals)) if len(totals) == 1 else None,
        status=status, stop_reason=last.stop_reason,
    )


def capture(snapshot: NetworkSnapshot, responses: Iterable[bytes]) -> NetworkBundle:
    """Normalize explicitly scoped lists. An anonymous member never becomes a node."""
    snapshot = NetworkSnapshot.model_validate_json(snapshot.model_dump_json())
    if snapshot.provider == "xfetch-api-v1":
        from .xfetch import replay_page
        parsed = [replay_page(snapshot, responses)]
    elif snapshot.provider == "x-cli-import":
        from ..imports.lists import list_pages
        parsed = list_pages(snapshot, responses)
    else:
        parsed = [(SyntheticPage.model_validate_json(raw), raw) for raw in responses]
    parsed.sort(key=lambda pair: _page_key(pair[0]))
    chains = groupby((p for p, _ in parsed), key=lambda p: _page_key(p)[:2])
    streams = {key: list(chain) for key, chain in chains}
    if set(streams) != set(snapshot.scope):
        raise ValueError("Missing or unexpected list in snapshot")
    coverage = tuple(_coverage(chain) for chain in streams.values())
    pages, observations = [], []
    handles = defaultdict(set)
    for page, raw in parsed:
        if (page.investigation_id, page.snapshot_id) != (snapshot.investigation_id, snapshot.snapshot_id):
            raise ValueError("Cross-investigation or cross-snapshot page")
        if not snapshot.started_at <= page.retrieved_at <= snapshot.finished_at:
            raise ValueError("Retrieval outside snapshot")
        if page.provider_observed_at and not snapshot.started_at <= page.provider_observed_at <= page.retrieved_at:
            raise ValueError("Observation outside snapshot")
        owner = page.owner.account_id
        account_rows = {owner: page.owner}
        trace = NetworkPageTrace.model_validate(page.model_dump(exclude={"members"}))
        identity = [snapshot.version, snapshot.investigation_id, snapshot.snapshot_id, *_page_key(page)]
        ref = "net_" + digest(identity)
        edges = {}
        for member in page.members:
            key = member.account_id
            if not key:
                continue
            if key == owner:
                raise ValueError("Self-follow")
            if member.followed_at and member.followed_at > (page.provider_observed_at or page.retrieved_at):
                raise ValueError("Follow date after observation")
            src, dst = (key, owner) if page.direction == "followers" else (owner, key)
            account = NetworkAccount(account_id=key, username=member.username)
            edge = FollowObservation(
                investigation_id=snapshot.investigation_id, snapshot_id=snapshot.snapshot_id,
                follower_id=src, followed_id=dst, evidence_id=ref, retrieved_at=page.retrieved_at,
                observed_at=page.provider_observed_at, followed_at=member.followed_at,
            )
            if key in edges and (edges[key] != edge or account_rows[key] != account):
                raise ValueError("Conflicting duplicate member")
            account_rows[key], edges[key] = account, edge
        for key, account in account_rows.items():
            handles[key].add(account.username)
        normalized = digest({
            "accounts": [account_rows[k].model_dump(mode="json") for k in sorted(account_rows)],
            "observations": [edges[k].model_dump(mode="json") for k in sorted(edges)],
        })
        content = digest(raw)
        metadata = digest([snapshot.model_dump(mode="json"), trace.model_dump(mode="json"),
                           ref, content, normalized])
        evidence = NetworkEvidenceReference(
            evidence_id=ref, content_sha256=content, normalized_sha256=normalized, metadata_sha256=metadata,
        )
        pages.append(NetworkPage(trace=trace, raw=raw, evidence=evidence))
        observations.extend(edges[k] for k in sorted(edges))
    # Conflicting handles stay on their respective raw pages. Never merge IDs by handle.
    accounts = []
    for key, names in sorted(handles.items()):
        names.discard(None)
        accounts.append(NetworkAccount(account_id=key, username=next(iter(names)) if len(names) == 1 else None))
    return NetworkBundle(snapshot=snapshot, pages=tuple(pages), accounts=tuple(accounts),
                         observations=tuple(observations), coverage=coverage)


def verify(bundle: NetworkBundle) -> NetworkBundle:
    """Fail closed on any drift, including missing rows, altered scope or extra edges."""
    replay = capture(bundle.snapshot, (page.raw for page in bundle.pages))
    if replay != bundle:
        raise ValueError("Network evidence failed SHA-256 or normalized replay verification")
    return replay
