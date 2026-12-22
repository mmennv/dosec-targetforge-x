"""Historical receipt validation only. Never execute a companion."""
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from ..collection.identity import normalize_target_username
from .schema import numeric, provisional_profile, read_rows

VERSION = "0.5.0-guard2"
PARTIAL_NOTE = "s8: partial profile: metadata only, structured profile unavailable"


class Scope(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)
    handle: str = Field(pattern=r"^[a-z0-9_]{1,15}$")
    subject: str
    operation: Literal["profile", "timeline", "media"]
    limit: int = Field(ge=1, le=10)

    @model_validator(mode="after")
    def check(self):
        numeric(self.subject)
        normalize_target_username(self.handle)
        if self.operation == "profile" and self.limit != 1:
            raise ValueError("A profile is one row")
        return self

class Review(Scope):
    reference: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    expires_at: AwareDatetime
    binary_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    public_verified: bool
    platform_authorized: bool
    retention_authorized: bool


class Receipt(BaseModel):
    model_config = Scope.model_config
    version: Literal["0.5.0-guard1", "0.5.0-guard2"]
    review: Review
    started_at: AwareDatetime
    finished_at: AwareDatetime

    def validate_output(self, subject, files, imported_at):
        review = self.review
        if (
            not self.started_at <= self.finished_at <= datetime.fromisoformat(imported_at)
            or self.started_at >= review.expires_at
            or (subject is not None and subject != review.subject)
            or not all((review.public_verified, review.platform_authorized, review.retention_authorized))
            or len(files) != 1
        ):
            raise ValueError("Companion receipt scope mismatch")
        kind = "profile" if review.operation == "profile" else "timeline"
        f = files[0]
        if f.kind != kind or f.name != review.operation + ".jsonl":
            raise ValueError("Companion output mismatch")
        if subject is None:
            if kind != "profile" or self.version != VERSION:
                raise ValueError("Only guarded profile metadata can be provisional")
            _, partial = provisional_profile(f.raw)
            if (
                partial.id != review.handle
                or partial.missed != [PARTIAL_NOTE]
                or partial.sources != ["https://x.com/" + review.handle]
            ):
                raise ValueError("Unconfirmed provisional profile origin")
            return partial.sources[0]
        _, rows, error = read_rows(f.raw, kind)
        if error or len(rows) > review.limit:
            raise ValueError("Incomplete or excessive companion output")
        source = "https://x.com/" + review.handle

        def verify_origin(row):
            if (
                row.tier != 0
                or row.surfaces != ["s8"]
                or row.sources != [source]
                or row.missed
                or any(v != "s8" for v in row.via.values())
            ):
                raise ValueError("Unexpected companion source")
            if row.kind == "tweet":
                for child in (row.author, row.quoted, row.retweeted):
                    if child:
                        verify_origin(child)

        for row in rows:
            verify_origin(row)
            actor = row if kind == "profile" else row.author
            if not actor or actor.id != review.handle or actor.rest_id != subject:
                raise ValueError("Missing or conflicting account identity")
            if review.operation == "media" and not row.media:
                raise ValueError("Missing embedded media")
        return source
