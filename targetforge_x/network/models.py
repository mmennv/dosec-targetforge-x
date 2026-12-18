"""Immutable contracts for the separate follow network."""
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_serializer, model_validator

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Direction = Literal["followers", "following"]
Status = Literal["complete", "partial", "unknown"]


class NetworkModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class PilotReceipt(NetworkModel):
    source_url: str
    profile_evidence_id: Key
    profile_content_sha256: Digest
    consent_sha256: Digest
    review_id: Key
    limit: int = Field(ge=1, le=25)
    max_charge: int = Field(ge=1, le=2)
    http_status: int = Field(ge=100, le=599)
    request_id: str | None = None
    charged: int | None = Field(default=None, ge=0)
    remaining: int | None = None
    outcome: Literal["accepted", "http_error", "invalid_response", "over_limit", "over_budget"]


class NetworkSnapshot(NetworkModel):
    investigation_id: Key
    snapshot_id: Key
    subject_id: Key
    provider: Literal["synthetic-v1", "x-cli-import", "xfetch-api-v1"] = "synthetic-v1"
    version: Literal["network-v1", "x-cli-network-v1", "xfetch-ids-v1"] = "network-v1"
    scope: tuple[tuple[Key, Direction], ...] = Field(min_length=1)
    started_at: AwareDatetime
    finished_at: AwareDatetime
    pilot: PilotReceipt | None = None

    @model_serializer(mode="wrap")
    def serialize_snapshot(self, handler):
        # Legacy network manifests and x-cli report hashes must remain byte compatible.
        result = handler(self)
        if self.pilot is None:
            result.pop("pilot", None)
        return result

    @model_validator(mode="after")
    def check_scope(self):
        if (self.pilot is not None) != (self.provider == "xfetch-api-v1"):
            raise ValueError("Pilot receipt and provider mismatch")
        if self.provider == "xfetch-api-v1":
            if (self.version != "xfetch-ids-v1" or len(self.scope) != 1
                    or not self.investigation_id.startswith("inv_")):
                raise ValueError("Invalid pilot scope")
        elif self.provider == "x-cli-import":
            if self.version != "x-cli-network-v1" or self.investigation_id != "import_" + self.subject_id:
                raise ValueError("Invalid local import scope")
            if self.scope != tuple(sorted(self.scope)) or len(self.scope) > 4:
                raise ValueError("Invalid import order or size")
        elif self.version != "network-v1" or not self.investigation_id.startswith("synthetic_"):
            raise ValueError("Synthetic follow pages require a separate synthetic investigation")
        if self.finished_at < self.started_at or len(set(self.scope)) != len(self.scope):
            raise ValueError("Invalid snapshot window or duplicate list scope")
        if self.subject_id not in {owner for owner, _ in self.scope}:
            raise ValueError("Subject outside scope")
        return self


class NetworkAccount(NetworkModel):
    account_id: Key
    username: Key | None = None


class Member(NetworkModel):
    account_id: Key | None = None
    username: Key | None = None
    followed_at: AwareDatetime | None = None


class NetworkPageTrace(NetworkModel):
    investigation_id: Key
    snapshot_id: Key
    owner: NetworkAccount
    direction: Direction
    index: int = Field(ge=1)
    retrieved_at: AwareDatetime
    provider_observed_at: AwareDatetime | None = None
    cursor_in_sha256: Digest | None = None
    cursor_out_sha256: Digest | None = None
    reported_total: int | None = Field(default=None, ge=0)
    stop_reason: Literal["more", "exhausted", "limit", "error", "partial", "unknown"]


class ListPage(NetworkPageTrace):
    members: tuple[Member, ...]


class SyntheticPage(ListPage):
    """Internal demonstration input only."""


class CoverageSummary(NetworkModel):
    owner_id: Key
    direction: Direction
    pages: int
    returned: int
    unresolved: int
    distinct_members: int
    reported_total: int | None
    stop_reason: str
    status: Status


class NetworkEvidenceReference(NetworkModel):
    evidence_id: Key
    content_sha256: Digest
    metadata_sha256: Digest
    normalized_sha256: Digest


class NetworkPage(NetworkModel):
    trace: NetworkPageTrace
    raw: bytes
    evidence: NetworkEvidenceReference


class FollowObservation(NetworkModel):
    investigation_id: Key
    snapshot_id: Key
    follower_id: Key
    followed_id: Key
    evidence_id: Key
    retrieved_at: AwareDatetime
    observed_at: AwareDatetime | None = None
    followed_at: AwareDatetime | None = None
    verification_status: Literal["OBSERVED"] = "OBSERVED"


class NetworkBundle(NetworkModel):
    snapshot: NetworkSnapshot
    pages: tuple[NetworkPage, ...]
    accounts: tuple[NetworkAccount, ...]
    observations: tuple[FollowObservation, ...]
    coverage: tuple[CoverageSummary, ...]


class NetworkBudget(NetworkModel):
    """Physical and logical counters, independent of authorization."""
    logical_operations: int = Field(default=0, ge=0)
    http_attempts: int = Field(default=0, ge=0)
    pages: int = Field(default=0, ge=0)
    members: int = Field(default=0, ge=0)
    max_operations: int = Field(default=1, ge=1)
    max_attempts: int = Field(default=2, ge=1)
    max_pages: int = Field(default=1, ge=1)
    max_members: int = Field(default=25, ge=1)
    credit_limit: int = Field(default=0, ge=0)
    maximum_possible_charge: int | None = Field(default=None, ge=0)
    recorded_credits: int | None = Field(default=None, ge=0)

    @classmethod
    def for_response(cls, bundle: NetworkBundle):
        receipt = bundle.snapshot.pilot
        if not receipt or len(bundle.pages) != 1:
            raise ValueError("Expected a single recorded pilot response")
        return cls(logical_operations=1, http_attempts=1, pages=1, max_attempts=1,
                   members=bundle.coverage[0].returned, max_members=receipt.limit,
                   credit_limit=2, maximum_possible_charge=receipt.max_charge,
                   recorded_credits=receipt.charged)

    def blockers(self, *, authorized: bool = False, consent: bool = False) -> tuple[str, ...]:
        reasons = ["Live Follow Collection: DISABLED — not supported / not authorized"]
        if authorized is not True or consent is not True:
            reasons.append("Explicit consent and provider authorization required")
        return (*reasons, *self.limit_blockers())

    def limit_blockers(self) -> tuple[str, ...]:
        reasons = []
        if self.maximum_possible_charge is None:
            reasons.append("Unbounded cost")
        elif self.maximum_possible_charge > self.credit_limit:
            reasons.append("Credit limit exceeded")
        if (self.logical_operations >= self.max_operations or self.http_attempts >= self.max_attempts
                or self.pages >= self.max_pages or self.members >= self.max_members):
            reasons.append("Operation, attempt, page or member limit reached")
        return tuple(reasons)
