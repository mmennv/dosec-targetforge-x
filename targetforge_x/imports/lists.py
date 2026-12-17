"""A full list file is one evidence unit. No upstream page boundaries are implied."""

from ..network.models import ListPage, Member, NetworkAccount
from .schema import numeric, read_rows


def list_pages(snapshot, responses):
    parsed = []
    for (owner, direction), raw in zip(snapshot.scope, responses, strict=True):
        _, users, error = read_rows(raw, direction)
        by_id = {}
        for user in users:
            if user.rest_id and by_id.setdefault(user.rest_id, user.id) != user.id:
                raise ValueError("Conflicting handles for the same list member")
        partial = error or any(u.missed or not u.rest_id for u in users)
        page = ListPage(
            investigation_id=snapshot.investigation_id,
            snapshot_id=snapshot.snapshot_id,
            owner=NetworkAccount(account_id=numeric(owner)),
            direction=direction,
            index=1,
            retrieved_at=snapshot.finished_at,
            stop_reason="error" if error else ("partial" if partial else "unknown"),
            members=tuple(Member(account_id=u.rest_id, username=u.username) for u in users),
        )
        parsed.append((page, raw))
    return parsed
