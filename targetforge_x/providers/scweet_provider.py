"""Provider boundary for the Scweet-compatible adapter.

The class in this module never bundles a transport. Without an explicitly
injected transport whose authorisation is attested as ``permitted=True``,
``verified=True`` and ``zero_cost=True``, it advertises every capability as
unavailable and raises ``ProviderAccessBlocked`` for every fetch. Pure offline
mapping methods (``normalize`` and ``provenance``) operate only on a
``RawResponse`` supplied by the caller and perform no network access.

It is deliberately NOT registered by ``build_default_router``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Iterable, Optional, Protocol

from ..models import (
    CapabilityName,
    InteractionType,
    ProviderCapabilityReport,
    ProviderHealth,
    ProviderStatus,
    utc_now,
)
from .base import (
    NormalizedBundle,
    PostFetch,
    PostsFetch,
    ProfileFetch,
    ProviderAccessBlocked,
    ProviderNotSupported,
    ProviderMalformedResponse,
    Provenance,
    RawResponse,
    XProvider,
    capability,
)
from .scweet_adapter import ScweetPayloadAdapter
from .scweet_compat import parser_metadata


@dataclass(frozen=True)
class TransportAuthorisation:
    """Explicit attestation supplied by an authorised transport owner."""

    permitted: bool = False
    verified: bool = False
    zero_cost: bool = False
    basis: str = "No authorised, verified, zero-cost X data transport is configured."


class ScweetPayloadTransport(Protocol):
    """Minimal future transport contract (no implementation is bundled)."""

    def authorisation(self) -> TransportAuthorisation: ...

    def capability_names(self) -> Iterable[CapabilityName]: ...

    def fetch_profile(self, username: str) -> RawResponse: ...

    def fetch_posts(
        self, username: str, limit: int = 10, cursor: Optional[str] = None
    ) -> tuple[RawResponse, Optional[str]]: ...


_ALL_INTERACTIONS = [
    InteractionType.AUTHORED,
    InteractionType.MENTIONS,
    InteractionType.REPLIES_TO,
    InteractionType.QUOTES,
    InteractionType.REPOSTS,
    InteractionType.LINKS_TO,
    InteractionType.HAS_MEDIA,
    InteractionType.DECLARED_ORGANIZATION,
    InteractionType.VERIFIED_AFFILIATION,
]

_CAPABILITY_REASON_KEYS = {
    CapabilityName.PROFILE: "Public profile payload parsing (pure offline adapter).",
    CapabilityName.POSTS: "Public timeline payload parsing (pure offline adapter).",
    CapabilityName.POST_LOOKUP: "Single-post payload parsing (pure offline adapter).",
    CapabilityName.INTERACTIONS: "Interaction derivation from parsed posts only when evidence exists.",
    CapabilityName.MEDIA: "Media metadata extracted from parsed payload entities.",
    CapabilityName.PUBLIC_METRICS: "Public metrics extracted only where returned by the source.",
    CapabilityName.REPLIES: "Conversation payload parsing (pure offline adapter).",
    CapabilityName.SEARCH: "Search timeline payload parsing (pure offline adapter).",
}


class ScweetCompatibleProvider(XProvider):
    """Scweet-compatible parsing adapter gated behind an attested transport."""

    provider_id: ClassVar[str] = "scweet-compatible-adapter"
    display_name: ClassVar[str] = "Scweet-compatible parser adapter (live transport not configured/verified)"

    def __init__(
        self,
        *,
        transport: Optional[ScweetPayloadTransport] = None,
        adapter: Optional[ScweetPayloadAdapter] = None,
    ) -> None:
        self.transport = transport
        self.adapter = adapter or ScweetPayloadAdapter()

    # ------------------------------------------------------------------
    # Authorisation / capability gating
    # ------------------------------------------------------------------
    def _authorisation(self) -> TransportAuthorisation:
        if self.transport is None:
            return TransportAuthorisation()
        try:
            auth = self.transport.authorisation()
        except Exception as exc:  # defensive: never treat a broken attestation as permission
            return TransportAuthorisation(
                basis=f"Transport authorisation check failed: {type(exc).__name__}"
            )
        if not isinstance(auth, TransportAuthorisation):
            return TransportAuthorisation(basis="Transport returned an invalid authorisation record.")
        return auth

    def _blocked_reason(self) -> str:
        auth = self._authorisation()
        if self.transport is None:
            return (
                "No permitted live transport is configured for the Scweet-compatible adapter. "
                + auth.basis
            )
        if not auth.permitted:
            return f"Transport is not attested as permitted. {auth.basis}".strip()
        if not auth.verified:
            return f"Transport is not attested as verified. {auth.basis}".strip()
        if not auth.zero_cost:
            return f"Transport is not attested as zero-cost. {auth.basis}".strip()
        return auth.basis

    def _active(self) -> bool:
        auth = self._authorisation()
        return bool(
            self.transport is not None
            and auth.permitted is True
            and auth.verified is True
            and auth.zero_cost is True
            and isinstance(auth.basis, str) and bool(auth.basis.strip())
            and auth.basis != TransportAuthorisation().basis
        )

    def _declared_capabilities(self) -> set[CapabilityName]:
        if not self._active() or self.transport is None:
            return set()
        try:
            declared = {CapabilityName(name) for name in self.transport.capability_names()}
            # Parsing a shape alone cannot serve a live operation.
            declared -= {CapabilityName.SEARCH, CapabilityName.REPLIES}
            for name, method in ((CapabilityName.PROFILE, "fetch_profile"),
                                 (CapabilityName.POSTS, "fetch_posts"),
                                 (CapabilityName.POST_LOOKUP, "fetch_post")):
                if not callable(getattr(self.transport, method, None)):
                    declared.discard(name)
            return declared
        except Exception:
            return set()

    def _require_active(self, operation: str) -> None:
        if not self._active():
            raise ProviderAccessBlocked(f"{operation} blocked: {self._blocked_reason()}")

    def _require_capability(self, name: CapabilityName, operation: str) -> None:
        self._require_active(operation)
        if name not in self._declared_capabilities():
            raise ProviderNotSupported(
                f"{operation} is not declared by the configured transport for capability {name.value}."
            )

    # ------------------------------------------------------------------
    # Capability matrix and health
    # ------------------------------------------------------------------
    def capabilities(self) -> ProviderCapabilityReport:
        active = self._active()
        declared = self._declared_capabilities()
        reason = self._blocked_reason()
        caps = [
            capability(
                name,
                supported=bool(active and name in declared),
                permitted=bool(active and name in declared),
                documented=True,
                zero_cost=bool(active and name in declared),
                reason=(
                    f"{_CAPABILITY_REASON_KEYS[name]} Attested transport declares this capability."
                    if active and name in declared
                    else f"{_CAPABILITY_REASON_KEYS[name]} BLOCKED: {reason}"
                ),
            )
            for name in CapabilityName
        ]
        if active and declared == set(CapabilityName):
            status = ProviderStatus.AVAILABLE
        elif active and declared:
            status = ProviderStatus.PARTIAL
        else:
            status = ProviderStatus.BLOCKED
        return ProviderCapabilityReport(
            provider_id=self.provider_id,
            display_name=self.display_name,
            status=status,
            source_kind="approved_transport + scweet_compat_adapter" if active else "none",
            capabilities=caps,
            notes=[
                "Scweet-adapted code is limited to pure response-shape parsing; no Scweet HTTP, cookie, session, proxy or GraphQL transport exists in this package.",
                (
                    "Transport attested permitted/verified/zero-cost with declared capabilities: "
                    + ", ".join(sorted(item.value for item in declared))
                    if active and declared
                    else "No live collection is advertised: an injected transport must attest permitted=True, verified=True and zero_cost=True."
                ),
                "This provider is not registered by build_default_router; the built-in provider remains x-live-blocked.",
            ],
            limitations=[
                reason,
                "Only explicitly returned fields are mapped; absent counts/booleans remain None and are listed in missing_fields.",
            ],
            checked_at=utc_now(),
        )

    def health(self) -> ProviderHealth:
        declared = self._declared_capabilities()
        if declared:
            return ProviderHealth(
                provider_id=self.provider_id,
                status=(
                    ProviderStatus.AVAILABLE
                    if declared == set(CapabilityName)
                    else ProviderStatus.PARTIAL
                ),
                checked_at=utc_now(),
                detail=(
                    f"Attested transport active with adapter {self.adapter.parser_name} "
                    f"{self.adapter.parser_version}; declared capabilities: "
                    f"{', '.join(sorted(item.value for item in declared)) or 'none'}."
                ),
            )
        return ProviderHealth(
            provider_id=self.provider_id,
            status=ProviderStatus.BLOCKED,
            checked_at=utc_now(),
            detail="LIVE USERNAME COLLECTION: BLOCKED — no attested permitted/verified/zero-cost transport configured.",
            blocked_reason=self._blocked_reason(),
        )

    # ------------------------------------------------------------------
    # Fetch methods (gated; require an external attested transport)
    # ------------------------------------------------------------------
    def get_profile(self, username: str) -> ProfileFetch:
        self._require_capability(CapabilityName.PROFILE, "get_profile")
        assert self.transport is not None
        raw = self.transport.fetch_profile(username)
        record, account = self.adapter.normalize_profile(
            raw, provider=self.provider_id, fallback_username=username
        )
        if not record.username or record.username.casefold() != username.casefold():
            raise ProviderMalformedResponse("Missing or mismatched source handle")
        raw.request_metadata["parser"] = self.adapter.parser_metadata()
        return ProfileFetch(raw=raw, account=account, organizations=[])

    def get_posts(self, username: str, limit: int = 10, cursor: Optional[str] = None) -> PostsFetch:
        self._require_capability(CapabilityName.POSTS, "get_posts")
        assert self.transport is not None
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        result = self.transport.fetch_posts(username, limit=limit, cursor=cursor)
        if isinstance(result, tuple) and len(result) == 2:
            raw, next_cursor = result
        else:
            raw, next_cursor = result, None
        page = self.adapter.parse_post_page(raw, kind="profile_timeline")
        records = page.records[:limit]
        posts = [
            self.adapter.post_from_tweet(
                record, provider=self.provider_id, collected_at=raw.fetched_at
            )
            for record in records
        ]
        continuation = next_cursor or page.cursor
        if continuation and not isinstance(continuation, str):
            raise ProviderMalformedResponse("Invalid continuation cursor")
        stalled = bool(cursor and cursor == continuation)
        raw.request_metadata["parser"] = self.adapter.parser_metadata()
        return PostsFetch(
            raw=raw, posts=posts, next_cursor=None if stalled else continuation,
            partial=stalled or bool(continuation and len(posts) < limit),
        )

    def get_post(self, post_id: str) -> PostFetch:
        self._require_capability(CapabilityName.POST_LOOKUP, "get_post")
        assert self.transport is not None
        fetcher = getattr(self.transport, "fetch_post", None)
        if not callable(fetcher):
            raise ProviderNotSupported("Configured transport does not implement fetch_post.")
        raw = fetcher(post_id)
        page = self.adapter.parse_post_page(raw, kind="lookup")
        for record in page.records:
            if record.tweet_id == str(post_id):
                return PostFetch(
                    raw=raw,
                    post=self.adapter.post_from_tweet(
                        record, provider=self.provider_id, collected_at=raw.fetched_at
                    ),
                )
        raise ProviderNotSupported(f"Post {post_id} was not present in the lookup payload.")

    def get_supported_interactions(self, post_id: str) -> list[InteractionType]:
        self._require_capability(CapabilityName.INTERACTIONS, "get_supported_interactions")
        return list(_ALL_INTERACTIONS)

    # ------------------------------------------------------------------
    # Pure offline mapping methods (no network, work on caller-supplied raw)
    # ------------------------------------------------------------------
    def normalize(self, raw: RawResponse) -> NormalizedBundle:
        return self.adapter.normalize_bundle(raw, provider=self.provider_id)

    def provenance(self, raw: RawResponse) -> Provenance:
        meta = parser_metadata()
        auth = self._authorisation()
        return self.adapter.provenance(
            raw,
            provider=self.provider_id,
            notes=[
                f"Parser: {meta['name']} (adapted from {meta['adapted_from']}).",
                "Offline provenance only; adapter performs no network access.",
                f"Transport attestation at call time: permitted={auth.permitted}, "
                f"verified={auth.verified}, zero_cost={auth.zero_cost}.",
            ],
        )
