"""Fail-closed switch for offline tests and dry runs.

``TARGETFORGE_OFFLINE=1`` blocks the real provider transports (twscrape and
xfetch) even when their normal approval/key environment variables are present.
Offline tests inject an explicit in-process fake transport instead; if that
injection is accidentally missing, the provider fails closed before any
network client can be created.
"""

from __future__ import annotations

import os
from typing import Optional

ENV_OFFLINE = "TARGETFORGE_OFFLINE"


def offline_mode() -> bool:
    """Return True only for the explicit ``TARGETFORGE_OFFLINE=1`` setting."""

    return os.environ.get(ENV_OFFLINE, "").strip() == "1"


def offline_block_reason(component: str) -> Optional[str]:
    """Return an operator-facing block reason while offline mode is enabled."""

    if not offline_mode():
        return None
    return (
        f"Offline mode ({ENV_OFFLINE}=1) blocks live {component} transport. "
        "Use an isolated environment with an explicit mocked transport for offline tests."
    )
