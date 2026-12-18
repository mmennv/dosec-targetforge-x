"""Snapshot-local projections. No implicit reverse edges or cross-snapshot unions."""
from collections import defaultdict
from itertools import combinations

import networkx as nx

from .evidence import digest, verify
from .models import NetworkBundle


def _lists(bundle):
    members = {key: set() for key in bundle.snapshot.scope}
    pages = {p.evidence.evidence_id: p.trace for p in bundle.pages}
    for edge in bundle.observations:
        trace = pages[edge.evidence_id]
        member = edge.follower_id if trace.direction == "followers" else edge.followed_id
        members[trace.owner.account_id, trace.direction].add(member)
    return members


def _pairs(bundle):
    return {(o.follower_id, o.followed_id) for o in bundle.observations}


def _complete(bundle):
    if any(c.status != "complete" for c in bundle.coverage):
        return False
    # Different list streams may disagree even if both reached their last page.
    lists = _lists(bundle)
    for src, dst in _pairs(bundle):
        if (src, "following") in lists and dst not in lists[src, "following"]:
            return False
        if (dst, "followers") in lists and src not in lists[dst, "followers"]:
            return False
    return True


def analyze(bundle: NetworkBundle) -> dict:
    bundle = verify(bundle)
    if bundle.snapshot.pilot and bundle.snapshot.pilot.outcome != "accepted":
        raise ValueError("Response quarantined. No network projection is available.")
    graph = nx.DiGraph()
    graph.add_nodes_from(a.account_id for a in bundle.accounts)
    graph.add_edges_from(_pairs(bundle))
    lists = _lists(bundle)
    shared = {}
    for direction in ("followers", "following"):
        owners = sorted(owner for owner, kind in lists if kind == direction)
        shared[direction] = [
            {"left": a, "right": b, "members": sorted(lists[a, direction] & lists[b, direction])}
            for a, b in combinations(owners, 2)
        ]
    subject = bundle.snapshot.subject_id
    return {
        "complete_for_scope": _complete(bundle),
        "degrees": [{"account_id": k, "in_degree": graph.in_degree(k), "out_degree": graph.out_degree(k)}
                    for k in sorted(graph)],
        "incoming": sorted(graph.predecessors(subject)),
        "outgoing": sorted(graph.successors(subject)),
        "mutual": sorted((a, b) for a, b in graph.edges if a < b and graph.has_edge(b, a)),
        "shared": shared,
        "weak_components": sorted(sorted(c) for c in nx.weakly_connected_components(graph)),
        "strong_components": sorted(sorted(c) for c in nx.strongly_connected_components(graph)),
    }


def compare(before: NetworkBundle, after: NetworkBundle) -> dict:
    before, after = verify(before), verify(after)
    a, b = before.snapshot, after.snapshot
    if (a.investigation_id != b.investigation_id or a.subject_id != b.subject_id
            or a.provider != b.provider or a.version != b.version or set(a.scope) != set(b.scope)
            or a.snapshot_id == b.snapshot_id or a.finished_at >= b.started_at):
        raise ValueError("Comparison requires the same scope and separate chronological snapshots")
    if not _complete(before) or not _complete(after):
        raise ValueError("Comparison unavailable for incomplete, unknown or inconsistent coverage")
    old, new = _pairs(before), _pairs(after)
    return {"newly_observed": sorted(new - old), "no_longer_observed": sorted(old - new),
            "retained": len(old & new), "observed_edge_delta": len(new) - len(old)}


def build_follow_graph(bundle: NetworkBundle, mode: str = "all") -> dict:
    bundle = verify(bundle)
    if bundle.snapshot.pilot and bundle.snapshot.pilot.outcome != "accepted":
        raise ValueError("Response quarantined. No network projection is available.")
    snapshot = bundle.snapshot
    subject = snapshot.subject_id
    pairs = _pairs(bundle)
    filters = {
        "all": lambda a, b: True,
        "incoming": lambda a, b: b == subject,
        "outgoing": lambda a, b: a == subject,
        "mutual": lambda a, b: (b, a) in pairs,
    }
    if mode not in filters:
        raise ValueError("Unknown follow filter")

    def node_id(key):
        return f"account:{snapshot.provider}:{key}"

    supports = defaultdict(list)
    refs = defaultdict(set)
    for page in bundle.pages:
        refs[page.trace.owner.account_id].add(page.evidence.evidence_id)
    for row in bundle.observations:
        pair = row.follower_id, row.followed_id
        for key in pair:
            refs[key].add(row.evidence_id)
        if filters[mode](*pair):
            supports[pair].append(row)

    visible = {key for pair in supports for key in pair}
    if mode != "mutual":
        visible.add(subject)
    nodes, edges = [], []
    for account in bundle.accounts:
        key = account.account_id
        if mode != "all" and key not in visible:
            continue
        nodes.append({
            "id": node_id(key), "label": "@" + account.username if account.username else key,
            "type": "account", "collected": True, "placeholder": False,
            "evidence_ids": sorted(refs[key]), "source_urls": [],
            "properties": {**account.model_dump(), "provider": snapshot.provider},
        })
    for (src, dst), records in sorted(supports.items()):
        first = min(records, key=lambda row: row.retrieved_at)
        edges.append({
            "id": "follow:" + digest([snapshot.investigation_id, snapshot.snapshot_id, src, dst]),
            "source": node_id(src), "target": node_id(dst), "type": "follows", "label": "FOLLOWS",
            "category": "observed_interaction", "verification_status": (
                "IMPORTED_CLAIM" if snapshot.provider == "x-cli-import" else "OBSERVED"
            ),
            "evidence_ids": sorted({r.evidence_id for r in records}), "source_urls": [],
            "retrieved_at": first.retrieved_at.isoformat(),
            "observed_at": first.observed_at.isoformat() if first.observed_at else None,
            "properties": {"observations": [r.model_dump(mode="json") for r in records]},
        })
    return {
        "nodes": nodes, "edges": edges,
        "metadata": {"investigation_id": snapshot.investigation_id, "snapshot_id": snapshot.snapshot_id,
                     "mode": mode, "provider": snapshot.provider, "edge_verification": (
                         {"x-cli-import": "Imported file claims", "xfetch-api-v1": "xfetch IDs · observed page only"}
                         .get(snapshot.provider, "synthetic-network-v1")
                     ),
                     "node_count": len(nodes), "edge_count": len(edges), "complete_for_scope": _complete(bundle)},
    }
