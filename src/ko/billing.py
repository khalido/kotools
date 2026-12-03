"""Billing overview across the paid services ko uses — read-only balances + recent usage.

Vercel AI Gateway (team credit balance) and OpenRouter (credit balance + daily/weekly/monthly
usage, kept for Jev). Each provider is a function that
returns a `Balance` (never raises — a missing key or API error becomes `Balance.error`), so the
overview degrades gracefully like `ko doctor`. Add a provider = add a function to PROVIDERS.

Note: pydantic-ai has no account-billing API (it does per-run token *cost*, not balances), so we
hit each provider's REST API directly.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass

import httpx2 as httpx


@dataclass
class Balance:
    provider: str
    account: str = ""  # which key/account (provider-specific label)
    remaining: float | None = None  # account credit remaining (USD)
    total: float | None = None  # credits granted/purchased
    used: float | None = None  # total used
    trend: str = ""  # e.g. "today $0.00 · month $0.11"
    error: str = ""  # set instead of the numbers when unavailable
    # A key can have its own spend cap, separate from the account balance — hit it and
    # every call 403s while the account still shows credit. Worth its own line: a
    # healthy balance next to a dead key is the confusing case this exists to name.
    key_limit: float | None = None  # this key's cap (None = uncapped)
    key_used: float | None = None  # spent on this key
    key_left: float | None = None  # cap minus spend (None = uncapped)
    key_expires: str = ""  # ISO date if the key expires

    def as_json(self) -> dict:
        """The fields plus `key_capped`: a property, so `asdict()` drops it, but it's the one an
        agent wants ("why did that call 403?"). `ko billing` and `ko usage` both emit this."""
        return {**asdict(self), "key_capped": self.key_capped}

    @property
    def key_capped(self) -> bool:
        """True when this key has spent its cap — calls will fail regardless of balance."""
        return self.key_left is not None and self.key_left <= 0


def openrouter() -> Balance:
    """OpenRouter credit balance (/credits) + this key's recent usage (/key)."""
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        return Balance("openrouter", error="OPENROUTER_API_KEY not set")
    headers = {"Authorization": f"Bearer {key}"}
    try:
        with httpx.Client(timeout=10.0, headers=headers) as c:
            credits = c.get("https://openrouter.ai/api/v1/credits").raise_for_status().json()["data"]
            keyinfo = c.get("https://openrouter.ai/api/v1/key").raise_for_status().json().get("data", {})
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return Balance("openrouter", error=str(e))
    total, used = credits.get("total_credits"), credits.get("total_usage")
    remaining = (total - used) if (total is not None and used is not None) else None
    trend = " · ".join(
        f"{label} ${keyinfo[field]:.2f}"
        for label, field in (("today", "usage_daily"), ("week", "usage_weekly"), ("month", "usage_monthly"))
        if keyinfo.get(field) is not None
    )
    # OpenRouter's key API exposes the key label + free-tier flag, but not account email/project.
    account = keyinfo.get("label", "") or ""
    if keyinfo.get("is_free_tier"):
        account = f"{account} (free tier)".strip()
    key_limit, key_used = keyinfo.get("limit"), keyinfo.get("usage")
    key_left = keyinfo.get("limit_remaining")
    if key_left is None and key_limit is not None and key_used is not None:
        key_left = key_limit - key_used  # older responses omit limit_remaining
    return Balance(
        "openrouter",
        account,
        remaining,
        total,
        used,
        trend,
        key_limit=key_limit,
        key_used=key_used,
        key_left=key_left,
        key_expires=keyinfo.get("expires_at") or "",
    )


def gateway() -> Balance:
    """Vercel AI Gateway team credit balance (/v1/credits). Per-key quotas live behind the
    Vercel team API (`vercel ai-gateway api-keys inspect <id>`), not this key."""
    key = os.environ.get("VERCEL_AI_GATEWAY_API_KEY")
    if not key:
        return Balance("ai-gateway", error="VERCEL_AI_GATEWAY_API_KEY not set")
    try:
        r = httpx.get(
            "https://ai-gateway.vercel.sh/v1/credits", headers={"Authorization": f"Bearer {key}"}, timeout=10.0
        )
        data = r.raise_for_status().json()
        remaining, used = float(data["balance"]), float(data["total_used"])
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return Balance("ai-gateway", error=str(e))
    return Balance("ai-gateway", remaining=remaining, total=remaining + used, used=used)


PROVIDERS = [gateway, openrouter]
