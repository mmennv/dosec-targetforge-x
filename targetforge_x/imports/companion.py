"""Optional one-shot public-page companion. No binary discovery, sessions or provider fallback."""

import hashlib
import json
import os
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..collection.identity import normalize_target_username
from ..network.evidence import digest
from .schema import MAX_FILE, numeric, provisional_profile, read_rows

VERSION = "0.5.0-guard2"
PARTIAL_NOTE = "s8: partial profile: metadata only, structured profile unavailable"


class LookupFailure(ValueError):
    """A fixed diagnostic safe to display without reflecting child output."""


def _failure(code, raw):
    if code == 5:
        return LookupFailure("Companion failed. Rate limited. No retry.")
    if code == 4:
        return LookupFailure("Companion failed. Access restricted.")
    if code == 6:
        return LookupFailure("Companion failed. Upstream reported not found. Account status unverified.")
    if code == 8:
        return LookupFailure("Companion failed. Network or transport unavailable.")
    try:
        failure = json.loads(raw)
        if (
            failure.get("kind") == "error"
            and failure.get("code") == code
            and str(failure.get("reason")).startswith(
                ("public profile unavailable: HTTP 401 ", "public profile unavailable: HTTP 403 ")
            )
        ):
            return LookupFailure("Companion failed. Access restricted.")
    except (ValueError, RecursionError, AttributeError):
        pass
    return LookupFailure("Companion failed. Inconclusive response. No partial rows imported.")


TIMEOUT = 12
MAX_STDERR = 65536
MAX_BINARY = 40 << 20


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

    def arguments(self):
        command = ["user"] if self.operation == "profile" else ["timeline"]
        if self.operation == "media":
            command.append("--media")
        return [
            *command,
            self.handle,
            "--tier",
            "web",
            "--no-cache",
            "--retries",
            "0",
            "--timeout",
            "8s",
            "--limit",
            str(self.limit),
            "-o",
            "jsonl",
        ]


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


def _now():
    return datetime.now(timezone.utc)


def _binary():
    path = Path(os.environ.get("TARGETFORGE_XCLI_BIN", ""))
    if not path.is_absolute() or path.is_symlink() or not os.access(path, os.X_OK):
        raise ValueError("Set an absolute executable TARGETFORGE_XCLI_BIN on the server.")
    try:
        info = path.stat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o022
            or info.st_uid not in (0, os.getuid())
            or not 0 < info.st_size <= MAX_BINARY
        ):
            raise ValueError("Unsafe binary permissions, type or size.")
        with path.open("rb") as stream:
            data = stream.read(MAX_BINARY + 1)
    except OSError:
        raise ValueError("Companion unavailable.") from None
    if (
        len(data) != info.st_size
        or not data.startswith(bytes.fromhex("cffaedfe"))  # Single-architecture macOS Mach-O 64
        or ("TargetForge-x-cli/" + VERSION).encode() not in data
    ):
        raise ValueError("Expected the restricted x-cli build.")
    return data


def _prepare(store, scope):
    data = _binary()
    try:
        review = Review.model_validate_json(os.environ.get("TARGETFORGE_XCLI_REVIEW", ""))
    except ValidationError:
        raise ValueError("A scoped server authorization and binary SHA-256 are required.") from None
    if (
        not all((review.public_verified, review.platform_authorized, review.retention_authorized))
        or review.binary_sha256 != hashlib.sha256(data).hexdigest()
        or review.expires_at <= _now()
        or review.model_dump(include=set(Scope.model_fields)) != scope.model_dump()
    ):
        raise ValueError(
            "Authorization expired or does not cover this public account, operation, limit and build."
        )
    marker = Path(store.repo.db_path).parent / ".xcli-attempts" / digest(review.reference)
    if marker.exists():
        raise ValueError("This review has already been used. No automatic retries.")
    return review, data, marker


def preflight(store, scope):
    return _prepare(store, scope)[0]


def _run(data, scope):
    # Run exactly the checked bytes, isolated from home, config, cache, auth and proxy variables.
    with tempfile.TemporaryDirectory(prefix="tf-x-") as directory:
        binary = Path(directory) / "x"
        binary.write_bytes(data)
        binary.chmod(0o500)
        env = {
            "HOME": directory,
            "TMPDIR": directory,
            "XDG_CONFIG_HOME": directory,
            "XDG_CACHE_HOME": directory,
            "XDG_DATA_HOME": directory,
            "TF_PUBLIC_HANDLE": scope.handle,
        }
        deadline = time.monotonic() + TIMEOUT
        with subprocess.Popen(
            [str(binary), *scope.arguments()],
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            start_new_session=True,
        ) as proc:
            try:
                out = bytearray()
                remaining = {proc.stdout: MAX_FILE, proc.stderr: MAX_STDERR}
                with selectors.DefaultSelector() as selector:
                    for pipe in remaining:
                        selector.register(pipe, selectors.EVENT_READ)
                    while selector.get_map():
                        wait = deadline - time.monotonic()
                        if wait <= 0 or not (events := selector.select(wait)):
                            raise TimeoutError
                        for key, _ in events:
                            pipe = key.fileobj
                            chunk = os.read(key.fd, min(65536, remaining[pipe] + 1))
                            if not chunk:
                                selector.unregister(pipe)
                                continue
                            remaining[pipe] -= len(chunk)
                            if remaining[pipe] < 0:
                                raise ValueError("Companion output limit exceeded.")
                            if pipe is proc.stdout:
                                out.extend(chunk)
                code = proc.wait(timeout=max(0, deadline - time.monotonic()))
                if code:
                    raise _failure(code, out)
                return bytes(out)
            except (TimeoutError, subprocess.TimeoutExpired):
                raise ValueError("Companion timed out.") from None
            finally:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()


def collect(store, scope, *, approval):
    from .store import Upload, preview

    review, data, marker = _prepare(store, scope)
    if not isinstance(approval, str) or approval != digest(review.model_dump(mode="json")):
        raise ValueError("Explicit approval of the current proposal is required.")
    marker.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        marker.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        raise ValueError("Already attempted.") from None
    started = _now()
    if review.expires_at <= started:
        raise ValueError("Review expired.")
    raw = _run(data, scope)
    receipt = Receipt(version=VERSION, review=review, started_at=started, finished_at=_now())
    file = Upload(
        "profile" if scope.operation == "profile" else "timeline", scope.operation + ".jsonl", raw
    )
    subject = scope.subject
    if scope.operation == "profile":
        _, rows, _ = read_rows(raw, "profile")
        if len(rows) == 1 and rows[0].rest_id is None:
            # The pre-approved request ID is not evidence of the returned account ID.
            subject = None
    batch = preview(subject, [file], companion=receipt.model_dump(mode="json"))
    return store.load(*store.save(batch, permitted=True))
