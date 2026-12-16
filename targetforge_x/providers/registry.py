"""Default provider registry."""

from __future__ import annotations

from collections.abc import Iterable

from .blocked import BlockedXProvider
from .base import XProvider
from .routing import ProviderRouter


def build_default_router(extra_providers: Iterable[XProvider] = ()) -> ProviderRouter:
    """Create the registry with the built-in blocked provider plus extras.

    ``extra_providers`` exists for an explicitly authorised future provider (or
    isolated tests). No extra provider is configured by default.
    """

    return ProviderRouter([BlockedXProvider(), *extra_providers])
