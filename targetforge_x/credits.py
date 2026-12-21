"""Recorded credit accounting and read-only preflight estimation.

Nothing in this module performs network access. Credit figures are only taken
from retained evidence metadata/response bodies or verified documentation.
When the cost of a proposed collection cannot be known before responses arrive,
the estimate is explicitly ``unavailable`` instead of inventing a number.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Optional


def _number(value: Any) -> Optional[int | float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _sorted_key(item: dict[str, Any]) -> tuple[str, str]:
    return (str(item.get("retrieved_at") or ""), str(item.get("evidence_id") or ""))


def build_credit_ledger(reports: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate recorded credit observations from reports (no network calls).

    ``total_verified_charged`` and the last-known balance only include requests
    from investigations whose retained evidence passed integrity verification.
    """

    observations: list[dict[str, Any]] = []
    seen: set[tuple[Optional[str], Optional[str], Optional[str]]] = set()
    for report in reports:
        investigation = report.get("investigation") or {}
        inv_id = investigation.get("investigation_id")
        integrity = (report.get("evidence_integrity") or {}).get("status")
        integrity_ok = integrity == "VERIFIED"
        providers = {
            item.get("evidence_id"): item.get("provider")
            for item in report.get("evidence") or []
        }
        usage = (report.get("collection") or {}).get("credit_usage") or {}
        for request in usage.get("requests") or []:
            evidence_id = request.get("evidence_id")
            charged = _number(request.get("credits_charged"))
            remaining = _number(request.get("credits_remaining"))
            if charged is None and remaining is None:
                continue
            key = (inv_id, evidence_id, request.get("endpoint"))
            if key in seen:
                continue
            seen.add(key)
            observations.append(
                {
                    "investigation_id": inv_id,
                    "evidence_id": evidence_id,
                    "provider": providers.get(evidence_id) or investigation.get("provider"),
                    "endpoint": request.get("endpoint"),
                    "http_status": request.get("http_status"),
                    "retrieved_at": request.get("retrieved_at"),
                    "credits_charged": charged,
                    "credits_remaining": remaining,
                    "credits_source": request.get("credits_source"),
                    "credits_explicit": bool(request.get("credits_explicit", False)),
                    "integrity_status": integrity,
                    "verified": integrity_ok,
                }
            )
    observations.sort(key=_sorted_key)
    verified = [item for item in observations if item["verified"]]
    charged_verified = [item for item in verified if item["credits_charged"] is not None]
    with_remaining = [item for item in verified if item["credits_remaining"] is not None]
    latest = with_remaining[-1] if with_remaining else None
    return {
        "basis": (
            "Recorded from retained evidence metadata or deterministic extraction from "
            "retained response bodies. No provider call is made to refresh a balance, "
            "and no figure is invented when metadata is absent."
        ),
        "balance_refreshed_by_network": False,
        "observations": observations,
        "request_count": len(observations),
        "verified_request_count": len(verified),
        "unverified_request_count": len(observations) - len(verified),
        "charged_request_count": len(charged_verified),
        "total_verified_charged": (
            sum(item["credits_charged"] for item in charged_verified)
            if charged_verified
            else None
        ),
        "latest_remaining": latest["credits_remaining"] if latest else None,
        "last_observation": latest,
        "providers": sorted({item["provider"] for item in observations if item.get("provider")}),
    }


def estimate_collection_cost(
    provider_id: Optional[str],
    *,
    limit: int,
    provider_status: Optional[str] = None,
    eligible: bool = False,
    source_kind: Optional[str] = None,
    ledger: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Return a conservative, honest preflight cost estimate.

    Supported outcomes:
    - ``zero_cost``: blocked/no live request, or isolated test fixture provider
    - ``unknown`` / ``Estimate unavailable``: live billing depends on returned
      item counts (or per-request pricing is not recorded)
    - ``range``: reserved for a provider with a verified deterministic range
    """

    ledger = ledger or {}
    observations = ledger.get("observations") or []
    last_xfetch = next(
        (item for item in reversed(observations) if item.get("provider") == "xfetch-api-v1"),
        None,
    )
    if provider_id == "xfetch-api-v1":
        if not eligible:
            return {
                "provider_id": provider_id,
                "status": "not_available",
                "estimate_available": False,
                "label": "Estimate unavailable — no live request is currently permitted",
                "minimum_credits": None,
                "maximum_credits": None,
                "requested_limit": limit,
                "depends_on_returned_items": False,
                "uncertainty": (
                    "The xfetch provider is not currently available/permitted (for example the "
                    "API key is not configured). A blocked provider spends 0 credits for this "
                    "reason, but no live collection can start."
                ),
                "documented_billing": (
                    "When active: 1 base credit + 1 credit per returned item per response "
                    "(profile aggregate, timeline, replies, followers, following and recent search; "
                    "post lookup is 1 credit)."
                ),
                "reference_observation": last_xfetch,
                "basis": [
                    "Provider gating checked locally; no xfetch request was made.",
                ],
            }
        return {
            "provider_id": provider_id,
            "status": "unknown",
            "estimate_available": False,
            "label": "Estimate unavailable",
            "minimum_credits": None,
            "maximum_credits": None,
            "requested_limit": limit,
            "depends_on_returned_items": True,
            "uncertainty": (
                "Exact credit consumption cannot be estimated before collection: xfetch bills "
                "1 base credit + 1 credit per item returned in each response. The profile "
                "aggregate response includes recent tweets and each dataset page size is "
                "controlled by the source, not only by the requested limit."
            ),
            "documented_billing": (
                "1 base credit + 1 credit per returned item per response "
                "(profile aggregate, timeline, replies, followers, following and recent search); "
                "post lookup is 1 credit."
            ),
            "reference_observation": last_xfetch,
            "basis": [
                "Billing formula documented in targetforge_x/providers/xfetch_provider.py.",
                "No network call was made to obtain or refresh this estimate.",
                "Historical charged figures, when present, come from retained response meta.",
            ],
        }
    if not eligible or provider_status == "BLOCKED" or source_kind == "none":
        return {
            "provider_id": provider_id,
            "status": "not_available",
            "estimate_available": False,
            "label": "Estimate unavailable — no live request is currently permitted",
            "minimum_credits": None,
            "maximum_credits": None,
            "requested_limit": limit,
            "depends_on_returned_items": False,
            "uncertainty": "No permitted and available live provider is selected; no live request can start.",
            "documented_billing": None,
            "reference_observation": None,
            "basis": ["Provider gating checked locally; no network request was made."],
        }
    if source_kind == "test_fixture_only":
        return {
            "provider_id": provider_id,
            "status": "zero_cost",
            "estimate_available": True,
            "label": "0 credits (isolated test fixture; not a live source)",
            "minimum_credits": 0,
            "maximum_credits": 0,
            "requested_limit": limit,
            "depends_on_returned_items": False,
            "uncertainty": "Test-only fixture provider injected for isolated tests; it never performs live collection.",
            "documented_billing": "No credits; offline test fixture.",
            "reference_observation": None,
            "basis": ["Provider source_kind is test_fixture_only."],
        }
    return {
        "provider_id": provider_id,
        "status": "unknown",
        "estimate_available": False,
        "label": "Estimate unavailable",
        "minimum_credits": None,
        "maximum_credits": None,
        "requested_limit": limit,
        "depends_on_returned_items": True,
        "uncertainty": (
            f"No verified per-request pricing is recorded for provider {provider_id!r}; "
            "exact consumption can depend on provider billing and returned item counts."
        ),
        "documented_billing": None,
        "reference_observation": None,
        "basis": [
            "No pricing model is recorded for this provider, so no credit figure is invented.",
            "No network call was made to obtain or refresh this estimate.",
        ],
    }


def evaluate_live_limits(
    *,
    budget_credits: Optional[int],
    max_requests: int,
    estimate: dict[str, Any],
    ledger: dict[str, Any],
) -> dict[str, Any]:
    """Validate configured request limit and credit budget without network access."""

    errors: list[str] = []
    warnings: list[str] = []
    if isinstance(max_requests, bool) or not isinstance(max_requests, int) or not 1 <= max_requests <= 20:
        errors.append("max_requests must be an integer between 1 and 20.")
        normalized_requests = 2
    else:
        normalized_requests = max_requests

    normalized_budget: Optional[int] = None
    if budget_credits is not None:
        if isinstance(budget_credits, bool) or not isinstance(budget_credits, int) or budget_credits < 0:
            errors.append("budget_credits must be a non-negative integer (0 means no explicit cap).")
        elif budget_credits > 0:
            normalized_budget = budget_credits
            if budget_credits < 2:
                errors.append(
                    "Credit budget must be at least 2 credits for the documented minimum "
                    "(one base credit per expected response: profile + timeline)."
                )

    remaining = ledger.get("latest_remaining")
    effective = normalized_requests
    if normalized_budget is not None:
        # Each response has at least one base credit, so a budget also bounds
        # the number of provider requests that can be authorised safely.
        effective = min(effective, max(1, normalized_budget))
        if estimate.get("depends_on_returned_items"):
            warnings.append(
                "The configured credit budget cannot be enforced as an exact cap before collection "
                "because xfetch also charges per returned item. The request limit bounds the "
                "number of responses; actual consumption can exceed the budget."
            )
    if remaining is not None:
        try:
            remaining_int = int(remaining)
        except (TypeError, ValueError):
            remaining_int = None
        if remaining_int is not None:
            if remaining_int < 2:
                errors.append(
                    "Last recorded balance is below 2 credits; the minimum expected responses "
                    "(profile + timeline) cannot be safely requested."
                )
            elif effective > remaining_int:
                effective = remaining_int
                warnings.append(
                    f"Request limit reduced to {effective} to stay within the last recorded "
                    f"balance of {remaining} credits (balance was not refreshed online)."
                )
    if normalized_budget is not None and remaining is not None and normalized_budget > remaining:
        warnings.append(
            f"Configured budget ({normalized_budget}) exceeds the last recorded remaining "
            f"credits ({remaining}); the recorded balance is not refreshed by network."
        )
    if not estimate.get("estimate_available") and estimate.get("depends_on_returned_items"):
        warnings.append(
            "Credit estimate is unavailable before collection: cost depends on the number of "
            "items returned per response. Review the last recorded balance and request limit."
        )
    return {
        "budget_credits": normalized_budget,
        "budget_requested": budget_credits if budget_credits not in (0, None) else None,
        "requested_max_requests": normalized_requests,
        "effective_max_requests": max(1, effective),
        "exact_cap_enforceable": not bool(estimate.get("depends_on_returned_items")),
        "last_recorded_remaining": remaining,
        "errors": errors,
        "warnings": warnings,
        "allowed": not errors,
    }


def parse_iso_timestamp(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO timestamp into an aware UTC datetime where possible."""

    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
