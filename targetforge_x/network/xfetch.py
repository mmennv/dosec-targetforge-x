"""Replay the documented xfetch /v1 IDs envelope. No credentials or network access."""

import json
import re
from dataclasses import dataclass

from .evidence import capture, digest
from .models import ListPage, Member, NetworkAccount, NetworkSnapshot, PilotReceipt


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch("[1-9][0-9]{0,19}", value)) and int(value) < 2**64


def endpoint(subject, direction, limit):
    if (
        not valid_id(subject)
        or direction not in ("followers", "following")
        or type(limit) is not int
        or not 1 <= limit <= 25
    ):
        raise ValueError("Expected one numeric account, one direction and 1–25 IDs")
    return f"https://api.xfetch.io/v1/users/{subject}/{direction}?mode=ids&limit={limit}"


@dataclass(frozen=True)
class Decoded:
    outcome: str
    request_id: str | None = None
    charged: int | None = None
    remaining: int | None = None
    ids: tuple[str, ...] = ()
    cursor_hash: str | None = None

    def metadata(self):
        return {key: getattr(self, key) for key in ("outcome", "request_id", "charged", "remaining")}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return obj


def decode(raw, status, subject, limit, maximum):
    invalid = Decoded("invalid_response")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(body, dict):
            return invalid
        meta = body["meta" if status == 200 else "error"]
        rid = meta["request_id"]
        if not isinstance(rid, str) or not rid.isprintable() or not 0 < len(rid.strip()) <= 256:
            return invalid
        if status != 200:
            # An error envelope does not attest to a numeric charge or balance.
            return Decoded("http_error", rid)
        invalid = Decoded("invalid_response", rid)
        credits = meta["credits"]
        charge, balance = credits["charged"], credits["remaining"]
        if type(charge) is not int or charge < 0 or type(balance) is not int:
            return invalid
        invalid = Decoded("invalid_response", rid, charge, balance)
        if charge > maximum:
            return Decoded("over_budget", rid, charge, balance)
        rows = body["data"]
        if not isinstance(rows, list) or "error" in body:
            return invalid
        if len(rows) > limit:
            return Decoded("over_limit", rid, charge, balance)
        pagination = meta.get("pagination", {})
        if not isinstance(pagination, dict):
            return invalid
        token_hash = None
        if "next_token" in pagination:
            token = pagination["next_token"]
            if not isinstance(token, str) or not token:
                return invalid
            token_hash = digest(token.encode())
        for row in rows:
            if (
                not isinstance(row, dict)
                or set(row) != {"id"}
                or not valid_id(row["id"])
                or row["id"] == subject
            ):
                return invalid
        return Decoded("accepted", rid, charge, balance, tuple(row["id"] for row in rows), token_hash)
    except (ValueError, KeyError, TypeError, RecursionError):
        return invalid


def _snapshot_id(iid, account, direction, start, finish, receipt, raw):
    return "pilot_" + digest(
        [
            iid,
            account,
            direction,
            start.isoformat(),
            finish.isoformat(),
            receipt.model_dump(mode="json"),
            digest(raw),
        ]
    )


def response_bundle(plan, started, finished, status, raw):
    info = decode(raw, status, plan.subject, plan.limit, plan.budget.maximum_possible_charge)
    receipt = PilotReceipt(
        source_url=plan.url,
        profile_evidence_id=plan.profile_id,
        profile_content_sha256=plan.profile_hash,
        consent_sha256=plan.fingerprint,
        review_id=plan.review.reference,
        limit=plan.limit,
        max_charge=plan.budget.maximum_possible_charge,
        http_status=status,
        **info.metadata(),
    )
    sid = _snapshot_id(plan.iid, plan.subject, plan.direction, started, finished, receipt, raw)
    snapshot = NetworkSnapshot(
        investigation_id=plan.iid,
        snapshot_id=sid,
        subject_id=plan.subject,
        provider="xfetch-api-v1",
        version="xfetch-ids-v1",
        pilot=receipt,
        scope=((plan.subject, plan.direction),),
        started_at=started,
        finished_at=finished,
    )
    return capture(snapshot, [raw])


def replay_page(snapshot, responses):
    (raw,) = responses
    receipt = snapshot.pilot
    subject, direction = snapshot.scope[0]
    iid = snapshot.investigation_id
    sid = _snapshot_id(iid, subject, direction, snapshot.started_at, snapshot.finished_at, receipt, raw)
    if snapshot.snapshot_id != sid or receipt.source_url != endpoint(subject, direction, receipt.limit):
        raise ValueError("Pilot response scope or bytes changed")
    info = decode(raw, receipt.http_status, subject, receipt.limit, receipt.max_charge)
    if any(getattr(receipt, k) != v for k, v in info.metadata().items()):
        raise ValueError("Pilot response metadata changed")
    reason = "error" if info.outcome != "accepted" else ("limit" if info.cursor_hash else "unknown")
    return ListPage(
        investigation_id=iid,
        snapshot_id=sid,
        owner=NetworkAccount(account_id=subject),
        direction=direction,
        index=1,
        retrieved_at=snapshot.finished_at,
        stop_reason=reason,
        cursor_out_sha256=info.cursor_hash,
        members=tuple(Member(account_id=k) for k in info.ids),
    ), raw
