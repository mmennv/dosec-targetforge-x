"""One-shot preflight. No user-controlled policy overrides or provider discovery."""

import hashlib
import json

from pydantic import AwareDatetime, Field

from ..models import utc_now
from ..providers.xfetch_provider import DEFAULT_BASE_URL, XFetchProvider
from .evidence import digest
from .models import Direction, Key, NetworkBudget, NetworkModel
from .storage import NetworkStore
from .xfetch import endpoint, valid_id


class Review(NetworkModel):
    """A trusted, scoped decision. A key or analyst approval cannot supply this."""

    reference: Key | None = None
    scope_sha256: str | None = None
    expires_at: AwareDatetime | None = None
    public_target_confirmed: bool = False
    provider_permission: bool = False
    platform_permission: bool = False
    retention_permission: bool = False
    no_auto_topups: bool = False
    limit_guaranteed: bool = False
    maximum_charge: int | None = Field(default=None, ge=1)


def reviewed_policy(scope_sha256: str) -> Review:
    # The public documents do not grant this project a scoped authorization.
    # Future approvals require a reviewed server-side source. There is no runtime switch.
    return Review()


class Proposal(NetworkModel):
    iid: Key
    username: str
    subject: str | None
    profile_id: str | None
    profile_hash: str | None
    direction: Direction
    limit: int = Field(ge=1, le=25)
    url: str | None
    provider_ready: bool
    review: Review
    budget: NetworkBudget
    blockers: tuple[str, ...]

    @property
    def fingerprint(self):
        return digest(self.model_dump(mode="json"))


def _target(app, iid):
    report = app.report(iid)
    inv = report["investigation"]
    name = inv["target_username"]
    account = report.get("primary_account") or {}
    subject = account.get("account_id")
    provider = XFetchProvider.provider_id
    source = account.get("source_response") or {}
    if (
        inv["investigation_id"] != iid
        or not iid.startswith("inv_")
        or report["evidence_integrity"]["status"] != "VERIFIED"
        or inv["provider"] != provider
        or account.get("provider") != provider
        or account.get("protected") is not False
        or not valid_id(subject)
        or (account.get("username") or "").lower() != name.lower()
        or source.get("provider") != provider
        or source.get("page_index") != 0
        or not source.get("evidence_id")
    ):
        return name, None, None, None
    eid = source["evidence_id"]
    record = app.repository.get_evidence(iid, eid)
    if (
        not record
        or record.http_status != 200
        or source.get("sha256") != record.content_sha256
        or not any(
            c.evidence_id == eid and c.valid and c.normalized_valid and c.metadata_valid
            for c in app.verify_evidence(iid)
        )
    ):
        return name, None, None, None
    try:
        raw = app.evidence.resolve_path(record).read_bytes()
        user = json.loads(raw)["data"]["user"]
        if (
            hashlib.sha256(raw).hexdigest() != record.content_sha256
            or user["id"] != subject
            or user["username"].lower() != name.lower()
            or user["protected"] is not False
        ):
            return name, None, None, None
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return name, None, None, None
    return name, subject, eid, record.content_sha256


def preflight(app, iid, direction, limit):
    if type(limit) is not int or not 1 <= limit <= 25 or direction not in ("followers", "following"):
        raise ValueError("Select exactly one direction and 1–25 IDs")
    name, subject, eid, profile_hash = _target(app, iid)
    url = endpoint(subject, direction, limit) if subject else None
    provider = next((p for p in app.router.providers() if isinstance(p, XFetchProvider)), None)
    ready = bool(provider and provider._active() and provider._base_url == DEFAULT_BASE_URL)
    scope = digest([iid, name, subject, eid, profile_hash, url, direction, limit])
    review = reviewed_policy(scope)
    budget = NetworkBudget(
        max_attempts=1, max_members=limit, credit_limit=2, maximum_possible_charge=review.maximum_charge
    )
    reasons = []
    if not ready:
        reasons.append("Missing xfetch credential or nonstandard provider origin")
    if not subject:
        reasons.append("Verified numeric ID and public xfetch profile required")
    if (
        not review.reference
        or review.scope_sha256 != scope
        or not review.expires_at
        or review.expires_at <= utc_now()
    ):
        reasons.append("No current review for this exact account, evidence and request")
    checks = (
        (review.public_target_confirmed, "Current public status unverified"),
        (review.provider_permission, "Provider permission for this use unverified"),
        (review.platform_permission, "X platform authorization unverified"),
        (review.retention_permission, "Evidence retention unverified"),
        (review.limit_guaranteed, "Returned ID limit not guaranteed"),
        (review.no_auto_topups, "Automatic top-up status unverified"),
    )
    reasons.extend(reason for ok, reason in checks if ok is not True)
    # A nonempty IDs block costs two credits at the reviewed public rate.
    if review.maximum_charge == 1:
        reasons.append("Charge bound conflicts with the published rate")
    reasons.extend(budget.limit_blockers())
    if subject and NetworkStore(app.repository).attempt(subject, direction):
        reasons.append("This account and direction already have a reserved or completed attempt")
    return Proposal(
        iid=iid,
        username=name,
        subject=subject,
        profile_id=eid,
        profile_hash=profile_hash,
        direction=direction,
        limit=limit,
        url=url,
        provider_ready=ready,
        review=review,
        budget=budget,
        blockers=tuple(reasons),
    )
