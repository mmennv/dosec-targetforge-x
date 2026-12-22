"""Latest bounded run only. Never combine audience observations across runs."""

from collections import Counter


def sample_graph(datasets, records):
    sources = {r.evidence_id: r for r in records}
    groups = {d["dataset"]: d["items"] for d in datasets}
    if not groups.get("profile"):
        return None
    profile = groups["profile"][0]
    target = profile["id"]
    nodes = {}
    edges = {}

    def node(uid, handle, refs):
        key = f"account:x:{uid}" if uid else f"handle:x:{handle.lower()}"
        entry = nodes.setdefault(
            key,
            dict(
                id=key,
                type="account",
                label=f"@{handle}" if handle else uid,
                observed=True,
                collected=bool(uid),
                placeholder=not uid,
                evidence_ids=[],
                source_urls=[],
                properties={"account_id": uid},
            ),
        )
        for ref in refs:
            if ref not in entry["evidence_ids"]:
                entry["evidence_ids"].append(ref)
                entry["source_urls"].append(sources[ref].source_url)
        return key

    def add(item, kind, src, dst):
        refs = [*item["evidence_ids"], *profile["evidence_ids"]]
        key = f"sample:{kind}:{src}:{dst}:{item.get('post_id', '')}"
        if key in edges:
            edge = edges[key]
            for ref in refs:
                if ref not in edge["evidence_ids"]:
                    edge["evidence_ids"].append(ref)
                    edge["source_urls"].append(sources[ref].source_url)
            edge["properties"]["directions"].append(item.get("direction"))
            return
        edges[key] = dict(
                id=key,
                type=kind,
                source=src,
                target=dst,
                label=kind,
                category="observed",
                verification_status="OBSERVED",
                evidence_ids=refs,
                source_urls=[sources[ref].source_url for ref in refs],
                retrieved_at=sources[refs[0]].retrieved_at.isoformat(),
                properties={
                    "post_id": item.get("post_id"),
                    "direction": item.get("direction"),
                    "directions": [item.get("direction")],
                },
            )

    subject = node(target, profile["username"], profile["evidence_ids"])
    for direction in ("followers", "following", "verified_followers"):
        for item in groups.get(direction, []):
            member = node(item["id"], item["username"], item["evidence_ids"])
            a, b = (member, subject) if direction != "following" else (subject, member)
            add(item, "follows", a, b)
    for item in groups.get("mentions", []):
        refs = item["evidence_ids"]
        if item["direction"] == "incoming":
            add(item, "mentions", node(item["author_id"], None, refs), subject)
        else:
            # A handle in an entity is not an independently resolved numeric ID.
            add(item, "mentions", subject, node(None, item["mentioned_username"], refs))
    for item in groups.get("replies", []):
        uid = item["in_reply_to_user_id"]
        if not uid:
            continue
        refs = item["evidence_ids"]
        if item["direction"] == "received":
            add(item, "replies_to", node(item["author_id"], None, refs), subject)
        else:
            add(item, "replies_to", subject, node(uid, None, refs))
    return dict(
        nodes=list(nodes.values()),
        edges=list(edges.values()),
        metadata=dict(
            graph_kind="recent_sample",
            node_count=len(nodes),
            edge_count=len(edges),
            node_counts={"account": len(nodes)},
            edge_counts=dict(Counter(e["type"] for e in edges.values())),
            every_edge_has_evidence=True,
            edge_verification="OBSERVED",
            coverage_note="Latest run only. Partial coverage. Handle-only mentions are unresolved. "
            "Replies require an explicit recipient ID. These observations do not prove affiliation.",
        ),
    )
