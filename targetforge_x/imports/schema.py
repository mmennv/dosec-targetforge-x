"""Independent, bounded reader for the full x-cli v0.5.0 row format."""

import json
import re
from datetime import datetime, timezone
from ipaddress import ip_address
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

MAX_FILE = 5 * 1024 * 1024
MAX_ROWS = 1000
Number = Annotated[int, Field(ge=0, le=2**63 - 1)]
Handle = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_]{1,15}$")]


def numeric(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value) or int(value) >= 2**64:
        raise ValueError("Expected a positive numeric X ID as a string")
    return value


def timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)", value
    ):
        raise ValueError("Expected RFC3339 with timezone")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValueError("Invalid timestamp") from None


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result or key.lower() in {
            "cookie",
            "cookies",
            "authorization",
            "auth_token",
            "access_token",
            "ct0",
            "api_key",
            "password",
        }:
            raise ValueError("Duplicate field or credential field")
        result[key] = value
    return result


def _check(value, depth=0, field=""):
    if depth > 22:
        raise ValueError("JSON nesting limit exceeded")
    if isinstance(value, dict):
        for k, v in value.items():
            _check(v, depth + 1, k)
    elif isinstance(value, list):
        for v in value:
            _check(v, depth + 1, field)
    elif isinstance(value, str):
        if len(value) > 40000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value):
            raise ValueError("Invalid text")
        if field in {"url", "preview_image", "profile_image", "profile_banner", "sources", "website", "urls"}:
            u = urlsplit(value)
            try:
                ip_address(u.hostname or "")
            except ValueError:
                pass
            else:
                raise ValueError("Literal network addresses are not supported")
            if (
                len(value) > 8192
                or re.search(r"[\s\\]", value)
                or u.scheme not in {"https", "http"}
                or u.username is not None
                or not u.hostname
                or "." not in u.hostname
                or u.port not in (None, 80, 443)
                or re.search(r"(?i)[?&](token|auth_token|api_key|access_token)=", value)
            ):
                raise ValueError("Unsafe URL")
    elif isinstance(value, float):
        raise ValueError("Unexpected floating point value")


def parse(raw: bytes):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_FILE:
        raise ValueError("Empty or oversized file")
    try:
        text = raw.decode("utf-8-sig").strip()
        if text.startswith("["):
            rows = json.loads(text, object_pairs_hook=_pairs)
            fmt = "json"
        else:
            rows = [json.loads(line, object_pairs_hook=_pairs) for line in text.split("\n") if line.strip()]
            fmt = "jsonl"
        _check(rows)
    except (ValueError, RecursionError, OverflowError):
        raise ValueError("Invalid JSON/JSONL or unsafe fields") from None
    if not 1 <= len(rows) <= MAX_ROWS or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Expected 1–1000 object rows")
    error = None
    if fmt == "jsonl" and rows[-1].get("kind") == "error":
        failure = rows.pop()
        error = failure.get("code")
        if not rows or type(error) is not int or error <= 0 or not isinstance(failure.get("reason"), str):
            raise ValueError("No usable data or invalid failure trailer")
    return fmt, rows, error


class Row(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Meta(Row):
    id: str
    uri: str | None = None
    url: str | None = None
    tier: int | None = Field(default=None, ge=0, le=2)
    surfaces: list[str] = []
    sources: list[str] = []
    via: dict[str, str] = {}
    missed: list[str] = []
    created_at: str | None = None
    metrics: dict[str, Number] = {}
    entities: dict[str, list[str]] = {}

    _time = field_validator("created_at")(timestamp)

    @model_validator(mode="after")
    def identity(self):
        if self.uri is not None and self.uri != f"x://{self.kind}/{self.id}":
            raise ValueError("Invalid record URI")
        if self.url:
            u = urlsplit(self.url)
            if self.kind == "tweet" and not re.fullmatch(
                r"/(?:[A-Za-z0-9_]{1,15}|i/web)/status/[0-9]+/?", u.path
            ):
                raise ValueError("Expected a post URL")
            if self.kind == "user" and not re.fullmatch(r"/[A-Za-z0-9_]{1,15}/?", u.path):
                raise ValueError("Expected a public profile URL")
            if (
                u.scheme != "https"
                or u.hostname not in {"x.com", "twitter.com", "www.x.com", "www.twitter.com"}
                or u.path.rstrip("/").split("/")[-1].lower() != self.id.lower()
            ):
                raise ValueError("Record URL mismatch")
        return self


class User(Meta):
    kind: Literal["user"]
    username: Handle
    rest_id: str | None = None
    name: str = Field(default="", max_length=256)
    role: Literal["follower", "following"] | None = None
    description: str | None = None
    location: str | None = None
    website: str | None = None
    verified: bool | None = None
    verified_type: str | None = None
    protected: bool | None = None
    profile_image: str | None = None
    profile_banner: str | None = None
    pinned_tweet: str | None = None

    @model_validator(mode="after")
    def handle(self):
        if self.id != self.username.lower() or self.protected:
            raise ValueError("Expected a public account with matching handle")
        for key in (self.rest_id, self.pinned_tweet):
            if key is not None:
                numeric(key)
        return self


class Variant(Row):
    bitrate: Number
    content_type: str
    url: str


class Media(Row):
    type: Literal["photo", "video", "animated_gif"]
    key: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,96}$")
    url: str | None = None
    preview_image: str | None = None
    width: Number | None = None
    height: Number | None = None
    duration_ms: Number | None = None
    alt_text: str | None = None
    variants: list[Variant] = []
    view_count: Number | None = None


class Tweet(Meta):
    kind: Literal["tweet"]
    text: str
    author: User | None = None
    quoted: "Tweet | None" = None
    retweeted: "Tweet | None" = None
    media: list[Media] = Field(default_factory=list, max_length=8)
    sample: bool | None = None
    is_retweet: bool | None = None
    is_quote: bool | None = None
    is_reply: bool | None = None
    reply_to: str | None = None
    reply_to_user: str | None = None
    conversation_id: str | None = None
    lang: str | None = None
    source: str | None = None
    possibly_sensitive: bool | None = None
    reply_settings: str | None = None
    edits: list[str] = []
    poll: dict | None = None
    place: dict | None = None

    @model_validator(mode="after")
    def ids(self):
        numeric(self.id)
        for key in (self.reply_to, self.conversation_id, *self.edits):
            if key is not None:
                numeric(key)
        if self.reply_to == self.id or (self.author and self.author.role):
            raise ValueError("Invalid reply or author")
        if (self.retweeted and self.is_retweet is False) or (self.quoted and self.is_quote is False):
            raise ValueError("Conflicting post flags")
        return self


def read_rows(raw, kind):
    fmt, rows, error = parse(raw)
    model = {"timeline": Tweet, "profile": User, "followers": User, "following": User, "media": Media}[kind]
    try:
        records = [model.model_validate(row) for row in rows]
    except ValidationError as exc:
        field = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
        raise ValueError(f"Unsupported {kind} record ({field[:80] or 'identity or fields'})") from None
    if model == User:
        role = {"followers": "follower", "following": "following"}.get(kind)
        if any(r.role != role for r in records):
            raise ValueError("Role mismatch or missing role")
    return fmt, records, error


def provisional_profile(raw):
    """A single Tier 0 web identity claim, isolated from numeric subjects."""
    from ..collection.identity import normalize_target_username

    fmt, records, failure = read_rows(raw, "profile")
    if len(records) != 1 or failure:
        raise ValueError("Expected one profile without an error trailer")
    profile = records[0]
    handle = normalize_target_username(profile.username).lower()
    source = "https://x.com/" + handle
    if (
        profile.rest_id is not None
        or not profile.name.strip()
        or profile.tier != 0
        or profile.surfaces != ["s8"]
        or len(profile.sources) != 1
        or profile.sources[0].lower() != source
        or (profile.url or "").lower() != source
        or any(v != "s8" for v in profile.via.values())
    ):
        raise ValueError("Expected matching Tier 0 profile URL, handle and s8 source without rest_id")
    return fmt, profile
