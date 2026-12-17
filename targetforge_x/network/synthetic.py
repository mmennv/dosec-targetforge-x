"""Deterministic demo with a private namespace and no historical account references."""
from datetime import datetime, timedelta, timezone

from .evidence import capture, digest
from .models import Member, NetworkAccount, NetworkSnapshot, SyntheticPage


def demo_snapshot(day: int):
    if day not in (1, 2, 3):
        raise ValueError("Unknown demo snapshot")
    start = datetime(2026, 1, day, tzinfo=timezone.utc)
    snapshot = NetworkSnapshot(
        investigation_id="synthetic_lab", snapshot_id=f"demo-{day}", subject_id="A",
        scope=(("A", "followers"), ("A", "following"), ("B", "followers"), ("B", "following")),
        started_at=start, finished_at=start + timedelta(minutes=1),
    )
    cursor = digest("demo-continuation")
    extra = "F" if day == 2 else ""

    def page(owner, direction, members, index=1, stop="exhausted"):
        return SyntheticPage(
            investigation_id=snapshot.investigation_id, snapshot_id=snapshot.snapshot_id,
            owner=NetworkAccount(account_id=owner, username=f"demo_{owner}"),
            direction=direction, index=index, stop_reason=stop,
            retrieved_at=start + timedelta(seconds=index),
            cursor_in_sha256=cursor if index == 2 else None,
            cursor_out_sha256=cursor if stop in ("more", "limit") else None,
            members=tuple(Member(account_id=k, username=f"demo_{k}") for k in members),
        ).model_dump_json().encode()

    pages = [page("A", "followers", "BDH"), page("B", "followers", "AD"),
             page("B", "following", "AC" + extra)]
    if day == 3:
        pages.append(page("A", "following", "B", stop="limit"))
    else:
        # Overlapping pages plus independent list evidence for A -> B.
        pages.extend([page("A", "following", "B", stop="more"),
                      page("A", "following", "BCG" + extra, index=2)])
    return capture(snapshot, pages)
