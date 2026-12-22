"""Default provider registry."""

from __future__ import annotations

import os
from collections.abc import Iterable

from .blocked import BlockedXProvider
from .base import XProvider
from .routing import ProviderRouter


def build_default_router(extra_providers: Iterable[XProvider] = ()) -> ProviderRouter:
    """Create the registry with the built-in blocked and gated providers.

    ``extra_providers`` exists for an explicitly authorised future provider (or
    isolated tests). The xfetch provider is auto-registered only when
    ``XFETCH_API_KEY`` is present in the environment; without it no paid
    option is registered. A key never enables automatic paid fallback. The twscrape adapter is always
    registered but stays permission-gated: without an explicit operator
    approval and ``TARGETFORGE_TWSCRAPE_ENABLED=1`` it reports BLOCKED and is
    never selectable (see ``twscrape_provider.py`` and
    ``docs/phase20-twscrape.md``).
    """

    from .twscrape_provider import TwscrapeProvider, load_approval_from_env

    providers: list[XProvider] = [
        BlockedXProvider(),
        TwscrapeProvider(load_approval_from_env()),
        *extra_providers,
    ]
    if os.environ.get("XFETCH_API_KEY", "").strip():
        from .xfetch_provider import XFetchProvider

        providers.append(XFetchProvider())
    return ProviderRouter(providers)
