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
from .xfetch_provider import (
    XFetchProvider,
    account_from_xfetch_user,
    post_from_xfetch_tweet,
)
from .twscrape_provider import (
    TwscrapeApproval,
    TwscrapeProvider,
    load_approval_from_env,
    normalize_raw_json as normalize_twscrape_json,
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
    "TwscrapeApproval",
    "TwscrapeProvider",
    "XFetchProvider",
    "XProvider",
    "account_from_xfetch_user",
    "build_default_router",
    "load_approval_from_env",
    "normalize_twscrape_json",
    "parser_metadata",
    "post_from_xfetch_tweet",
]
