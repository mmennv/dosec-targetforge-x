"""Default provider registry."""

from __future__ import annotations

import os
from collections.abc import Iterable

from .blocked import BlockedXProvider
from .base import XProvider
from .routing import ProviderRouter


def build_default_router(extra_providers: Iterable[XProvider] = ()) -> ProviderRouter:
    """Create the registry with the built-in blocked provider plus extras.

    ``extra_providers`` exists for an explicitly authorised future provider (or
    isolated tests). The xfetch provider is auto-registered only when
    ``XFETCH_API_KEY`` is present in the environment; without it the default
    remains the blocked provider alone.
    """

    providers: list[XProvider] = [BlockedXProvider(), *extra_providers]
    if os.environ.get("XFETCH_API_KEY", "").strip():
        from .xfetch_provider import XFetchProvider

        providers.append(XFetchProvider())
    return ProviderRouter(providers)
