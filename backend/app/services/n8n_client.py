"""HTTP client for triggering the single reusable n8n workflow (analyze + deliver modes)."""

from __future__ import annotations

from typing import Any

import httpx

from backend.app.config import Settings
from backend.app.security import redact_secrets


class N8nClient:
    """Triggers the reusable n8n webhook with shared-secret header auth."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-Webhook-Secret": self._settings.n8n_webhook_secret,
        }

    def trigger_analysis(self, payload: dict[str, Any]) -> str | None:
        """Trigger n8n in async analyze mode (expects early 200/202 ACK)."""
        body = {"mode": "analyze", **payload}
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(self._settings.n8n_webhook_url, json=body, headers=self._headers())
        if resp.status_code not in {200, 201, 202}:
            detail = redact_secrets(resp.text[:250])
            raise RuntimeError(
                f"n8n webhook rejected analysis trigger ({resp.status_code}): {detail}"
            )
        try:
            data = resp.json()
        except ValueError:
            return None
        if isinstance(data, dict) and data.get("execution_id"):
            return str(data["execution_id"])
        return None

    def trigger_delivery(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Trigger n8n in sync deliver mode (zero OAuth tokens in payload)."""
        body = {"mode": "deliver", **payload}
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(self._settings.n8n_webhook_url, json=body, headers=self._headers())
        if resp.status_code not in {200, 201, 202}:
            detail = redact_secrets(resp.text[:250])
            raise RuntimeError(
                f"n8n webhook rejected delivery trigger ({resp.status_code}): {detail}"
            )
        try:
            return resp.json()
        except ValueError:
            return {}
