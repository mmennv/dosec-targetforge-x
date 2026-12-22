"""Provider routing with capability checks and explicit fallback causes.

Adapted from the routing/fall-through design in x-tweet-fetcher's
``src/xtf/router.py`` (MIT, Copyright (c) 2026 ythx-101). TargetForge checks
both ``supported`` and ``permitted`` before a provider may run, and never falls
through to a paid, unpermitted or unofficial transport.
See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Optional, TypeVar

from ..models import CapabilityName, ProviderCapabilityReport, ProviderHealth, ProviderStatus
from .base import (
    AllProvidersFailed,
    ProviderNotSupported,
    ProviderUnavailable,
    ProviderUpstreamDown,
    XProvider,
)

T = TypeVar("T")

# Transient/unavailable errors that allow trying the next permitted provider.
_FALLTHROUGH = (ProviderNotSupported, ProviderUnavailable, ProviderUpstreamDown)


class ProviderRouter:
    """Select a provider for a capability, respecting permission flags."""

    def __init__(self, providers: Iterable[XProvider] = ()) -> None:
        self._providers: dict[str, XProvider] = {}
        self.last_provider: Optional[str] = None
        for provider in providers:
            self.register(provider)

    def register(self, provider: XProvider) -> None:
        if provider.provider_id in self._providers:
            raise ValueError(f"Provider already registered: {provider.provider_id}")
        self._providers[provider.provider_id] = provider

    def providers(self) -> list[XProvider]:
        return list(self._providers.values())

    def get(self, provider_id: str) -> XProvider:
        try:
            return self._providers[provider_id]
        except KeyError as exc:
            raise ProviderNotFoundError(f"Unknown provider: {provider_id}") from exc

    def capability_matrix(self) -> list[ProviderCapabilityReport]:
        return [provider.capabilities() for provider in self._providers.values()]

    def health_matrix(self) -> list[ProviderHealth]:
        return [provider.health() for provider in self._providers.values()]

    def available_permitted(
        self,
        *,
        capability_name: Optional[CapabilityName] = None,
        provider_id: Optional[str] = None,
        required: Iterable[CapabilityName] = (),
        prefer: CapabilityName | None = None,
    ) -> list[XProvider]:
        candidates = [self.get(provider_id)] if provider_id else list(self._providers.values())
        selected: list[XProvider] = []
        fallback: list[XProvider] = []
        needed = set(required)
        if capability_name:
            needed.add(capability_name)
        for provider in candidates:
            if provider.provider_id == "xfetch-api-v1" and provider_id is None:
                continue  # Only explicit, budget-reviewed requests may select xfetch.
            health = provider.health()
            if health.status not in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
                continue
            report = provider.capabilities()
            if report.status not in (ProviderStatus.AVAILABLE, ProviderStatus.PARTIAL):
                continue
            allowed = {
                cap.name for cap in report.capabilities
                if cap.supported and cap.permitted and cap.documented
                and (cap.zero_cost or provider_id == "xfetch-api-v1")
            }
            if allowed and needed <= allowed:
                # Preserve registration order within each eligible group.
                if prefer is None or prefer in allowed:
                    selected.append(provider)
                else:
                    fallback.append(provider)
        return selected + fallback

    def run(
        self,
        operation_name: str,
        call: Callable[[XProvider], T],
        *,
        capability_name: Optional[CapabilityName] = None,
        provider_id: Optional[str] = None,
    ) -> T:
        """Run an operation against permitted candidates, collecting fallback causes."""

        candidates = self.available_permitted(capability_name=capability_name, provider_id=provider_id)
        if not candidates:
            raise AllProvidersFailed(
                f"No permitted and available provider for {operation_name}",
                causes={},
            )
        causes = {}
        for provider in candidates:
            try:
                result = call(provider)
                self.last_provider = provider.provider_id
                return result
            except _FALLTHROUGH as exc:
                causes[provider.provider_id] = exc
        raise AllProvidersFailed(f"All candidate providers failed for {operation_name}", causes=causes)


class ProviderNotFoundError(ProviderUnavailable):
    code = "provider_not_found"
