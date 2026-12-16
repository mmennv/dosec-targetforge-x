"""Provider contracts, capability declarations and registry."""

from .base import (
    AllProvidersFailed,
    NormalizedBundle,
    PostFetch,
    PostsFetch,
    ProfileFetch,
    Provenance,
    ProviderAccessBlocked,
    ProviderCollection,
    ProviderError,
    ProviderMalformedResponse,
    ProviderNotFound,
    ProviderNotSupported,
    ProviderRateLimited,
    ProviderUnavailable,
    ProviderUpstreamDown,
    RawResponse,
    XProvider,
)
from .blocked import BlockedXProvider
from .registry import build_default_router
from .routing import ProviderRouter
from .scweet_adapter import ScweetPayloadAdapter
from .scweet_compat import (
    ScweetMediaItem,
    ScweetMention,
    ScweetTweetMedia,
    ScweetTweetPage,
    ScweetTweetRecord,
    ScweetTweetUser,
    ScweetUserPage,
    ScweetUserRecord,
    parser_metadata,
)
from .scweet_provider import (
    ScweetCompatibleProvider,
    ScweetPayloadTransport,
    TransportAuthorisation,
)

__all__ = [
    "AllProvidersFailed",
    "BlockedXProvider",
    "NormalizedBundle",
    "PostFetch",
    "PostsFetch",
    "ProfileFetch",
    "Provenance",
    "ProviderAccessBlocked",
    "ProviderCollection",
    "ProviderError",
    "ProviderMalformedResponse",
    "ProviderNotFound",
    "ProviderNotSupported",
    "ProviderRateLimited",
    "ProviderRouter",
    "ProviderUnavailable",
    "ProviderUpstreamDown",
    "RawResponse",
    "ScweetCompatibleProvider",
    "ScweetMediaItem",
    "ScweetMention",
    "ScweetPayloadAdapter",
    "ScweetPayloadTransport",
    "ScweetTweetMedia",
    "ScweetTweetPage",
    "ScweetTweetRecord",
    "ScweetTweetUser",
    "ScweetUserPage",
    "ScweetUserRecord",
    "TransportAuthorisation",
    "XProvider",
    "build_default_router",
    "parser_metadata",
]
