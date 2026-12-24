"""Typed Razorpay REST client and separate HMAC-SHA256 signature verifiers.

Uses the project's existing httpx dependency plus Python stdlib hmac/hashlib to avoid
introducing redundant third-party SDK dependencies.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.commerce.errors import CommerceError
from app.config import Settings

logger = logging.getLogger("twiggy.payments")


@dataclass(frozen=True)
class GatewayOrder:
    id: str
    amount_paise: int
    currency: str
    status: str


@dataclass(frozen=True)
class GatewayPayment:
    id: str
    order_id: str | None
    amount_paise: int
    currency: str
    status: str
    error_description: str | None = None


class RazorpayClientProtocol(Protocol):
    key_id: str

    def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrder: ...

    def fetch_payment(self, payment_id: str) -> GatewayPayment: ...


def compute_payment_signature(
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    key_secret: str,
) -> str:
    """Compute Razorpay Checkout HMAC-SHA256 signature for ``order_id|payment_id``."""
    payload = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
    return hmac.new(key_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_payment_signature(
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
    key_secret: str,
) -> bool:
    """Constant-time verification of a Razorpay Checkout payment signature."""
    if not razorpay_order_id or not razorpay_payment_id or not razorpay_signature or not key_secret:
        return False
    expected = compute_payment_signature(
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        key_secret=key_secret,
    )
    return hmac.compare_digest(expected, razorpay_signature.strip())


def compute_webhook_signature(*, raw_body: bytes, webhook_secret: str) -> str:
    """Compute Razorpay webhook HMAC-SHA256 signature over the exact raw request body."""
    return hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    *,
    raw_body: bytes,
    webhook_signature: str,
    webhook_secret: str,
) -> bool:
    """Constant-time verification of ``X-Razorpay-Signature`` against raw request bytes.

    Distinct from checkout payment signature verification: uses RAZORPAY_WEBHOOK_SECRET
    and the unmodified raw HTTP body.
    """
    if not raw_body or not webhook_signature or not webhook_secret:
        return False
    expected = compute_webhook_signature(raw_body=raw_body, webhook_secret=webhook_secret)
    return hmac.compare_digest(expected, webhook_signature.strip())


class RazorpayHttpClient:
    """Minimal synchronous Razorpay REST API client backed by httpx."""

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        base_url: str = "https://api.razorpay.com/v1",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.key_id = key_id
        self._key_secret = key_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    def _request(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.request(
                    method,
                    url,
                    auth=(self.key_id, self._key_secret),
                    json=json_body,
                )
        except httpx.TimeoutException as exc:
            logger.warning("Razorpay request timed out: method=%s path=%s", method, path)
            raise CommerceError(
                "PAYMENT_GATEWAY_TIMEOUT",
                "Payment gateway timed out. Please try again.",
                status_code=504,
            ) from exc
        except httpx.RequestError as exc:
            logger.warning(
                "Razorpay network error: method=%s path=%s exc=%s",
                method,
                path,
                type(exc).__name__,
            )
            raise CommerceError(
                "PAYMENT_GATEWAY_ERROR",
                "Unable to reach payment gateway right now. Please try again.",
                status_code=502,
            ) from exc

        if response.status_code >= 400:
            # Never log credentials or full raw payloads containing sensitive data.
            err_code = None
            try:
                err_code = response.json().get("error", {}).get("code")
            except Exception:
                err_code = None
            logger.warning(
                "Razorpay API error: method=%s path=%s status=%s code=%s",
                method,
                path,
                response.status_code,
                err_code,
            )
            raise CommerceError(
                "PAYMENT_GATEWAY_ERROR",
                "Payment gateway rejected the request. Please try again.",
                status_code=502,
            )

        data = response.json()
        if not isinstance(data, dict):
            raise CommerceError(
                "PAYMENT_GATEWAY_ERROR",
                "Unexpected response from payment gateway.",
                status_code=502,
            )
        return data

    def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrder:
        payload: dict[str, Any] = {
            "amount": amount_paise,
            "currency": currency,
            "receipt": receipt[:40],
        }
        if notes:
            payload["notes"] = notes
        data = self._request("POST", "/orders", json_body=payload)
        return GatewayOrder(
            id=str(data["id"]),
            amount_paise=int(data["amount"]),
            currency=str(data.get("currency", currency)).upper(),
            status=str(data.get("status", "created")),
        )

    def fetch_payment(self, payment_id: str) -> GatewayPayment:
        data = self._request("GET", f"/payments/{payment_id}")
        return GatewayPayment(
            id=str(data["id"]),
            order_id=str(data["order_id"]) if data.get("order_id") is not None else None,
            amount_paise=int(data["amount"]),
            currency=str(data.get("currency", "INR")).upper(),
            status=str(data.get("status", "")).lower(),
            error_description=(
                str(data["error_description"])[:240]
                if data.get("error_description")
                else None
            ),
        )


def build_razorpay_client(settings: Settings) -> RazorpayHttpClient:
    """Construct a configured Razorpay REST client or fail cleanly with 503."""
    key_id = (settings.razorpay_key_id or "").strip()
    key_secret = (settings.razorpay_key_secret or "").strip()
    if not key_id or not key_secret:
        raise CommerceError(
            "PAYMENT_GATEWAY_NOT_CONFIGURED",
            "Payment gateway is not configured on this server.",
            status_code=503,
        )
    return RazorpayHttpClient(
        key_id=key_id,
        key_secret=key_secret,
        base_url=settings.razorpay_api_base_url,
        timeout_seconds=settings.razorpay_timeout_seconds,
    )
