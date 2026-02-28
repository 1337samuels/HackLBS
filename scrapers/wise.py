"""
Wise (formerly TransferWise) scraper.

Uses Wise's public pricing API which powers their website calculator.
Endpoint: https://api.wise.com/v1/rates  (mid-market rate)
Fee endpoint: https://api.wise.com/v3/comparisons  (public comparison data)

Wise is known for fee transparency; fees = fixed fee + variable % of send amount.
"""

import json
import logging
from typing import Optional

from .base import BaseScraper, ScraperResult, JSON_HEADERS

logger = logging.getLogger(__name__)

# Wise public API — no auth required for rates
WISE_RATES_URL = "https://api.wise.com/v1/rates"

# Wise public price comparison API (used by their website)
WISE_COMPARE_URL = "https://api.wise.com/v3/comparisons"

# Wise profile-free quote endpoint (used by their calculator page)
WISE_QUOTE_URL = "https://api.wise.com/v3/quotes"


class WiseScraper(BaseScraper):
    PROVIDER_NAME = "Wise"

    def __init__(self):
        super().__init__()
        # Wise API needs a specific Origin header
        self.session.headers.update({
            "Origin": "https://wise.com",
            "Referer": "https://wise.com/",
            **JSON_HEADERS,
        })

    def _get_mid_market_rate(self, from_currency: str, to_currency: str) -> Optional[float]:
        """Fetch the mid-market rate from Wise's public rates endpoint."""
        try:
            resp = self.get(
                WISE_RATES_URL,
                params={"source": from_currency, "target": to_currency},
            )
            resp.raise_for_status()
            data = resp.json()
            # Response is a list of rate objects
            if isinstance(data, list) and data:
                return float(data[0]["rate"])
            elif isinstance(data, dict) and "rate" in data:
                return float(data["rate"])
        except Exception as exc:
            logger.warning(f"Wise mid-market rate failed: {exc}")
        return None

    def _get_anonymous_quote(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """
        Fetch an anonymous quote using Wise's quote endpoint.
        This is what their calculator page calls internally.
        """
        payload = {
            "sourceCurrency": from_currency,
            "targetCurrency": to_currency,
            "sourceAmount": send_amount,
            "targetAmount": None,
            "payOut": "BANK_TRANSFER",
        }
        try:
            resp = self.post(
                WISE_QUOTE_URL,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning(f"Wise anonymous quote failed: {exc}")
        return None

    def _get_comparison_data(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """Fetch Wise's public comparison data (shows Wise vs competitors)."""
        try:
            resp = self.get(
                WISE_COMPARE_URL,
                params={
                    "sourceCurrency": from_currency,
                    "targetCurrency": to_currency,
                    "sendAmount": send_amount,
                    "paymentMethod": "BANK_TRANSFER",
                },
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.warning(f"Wise comparison data failed: {exc}")
        return None

    def get_quote(
        self,
        from_currency: str,
        to_currency: str,
        send_amount: float,
    ) -> ScraperResult:

        raw: dict = {}
        fee_fixed: Optional[float] = None
        fee_pct: Optional[float] = None
        total_fee: Optional[float] = None
        receive_amount: Optional[float] = None
        exchange_rate: Optional[float] = None
        delivery_time: Optional[str] = None
        error: Optional[str] = None

        # 1. Try mid-market rate
        mid_rate = self._get_mid_market_rate(from_currency, to_currency)
        if mid_rate:
            exchange_rate = mid_rate
            raw["mid_market_rate"] = mid_rate

        # 2. Try anonymous quote for fee breakdown
        quote_data = self._get_anonymous_quote(from_currency, to_currency, send_amount)
        if quote_data:
            raw["quote"] = quote_data
            try:
                # Navigate Wise's quote response structure
                payment_options = quote_data.get("paymentOptions", [])
                # Find BANK_TRANSFER option
                bank_option = next(
                    (p for p in payment_options if p.get("payOut") == "BANK_TRANSFER"),
                    payment_options[0] if payment_options else None,
                )
                if bank_option:
                    fee_info = bank_option.get("fee", {})
                    fee_fixed = fee_info.get("transferwise", 0.0) or fee_info.get("total", 0.0)
                    total_fee = fee_info.get("total", fee_fixed)
                    receive_amount = bank_option.get("targetAmount")
                    if bank_option.get("rate"):
                        exchange_rate = float(bank_option["rate"])
                    eta = bank_option.get("formattedEstimatedDelivery") or bank_option.get("estimatedDelivery")
                    if eta:
                        delivery_time = str(eta)
                    # Calculate percentage fee
                    if total_fee and send_amount:
                        fee_pct = round((total_fee / send_amount) * 100, 4)
            except (KeyError, TypeError, StopIteration) as exc:
                logger.warning(f"Wise: failed to parse quote data: {exc}")

        # 3. Try comparison data as fallback / supplement
        if total_fee is None:
            comp_data = self._get_comparison_data(from_currency, to_currency, send_amount)
            if comp_data:
                raw["comparison"] = comp_data
                try:
                    providers = comp_data.get("providers", [])
                    wise_entry = next(
                        (p for p in providers if p.get("id", "").lower() == "wise"),
                        None,
                    )
                    if wise_entry:
                        total_fee = wise_entry.get("fees", {}).get("total")
                        receive_amount = wise_entry.get("targetAmount")
                        if total_fee and send_amount:
                            fee_pct = round((total_fee / send_amount) * 100, 4)
                except Exception as exc:
                    logger.warning(f"Wise: failed to parse comparison data: {exc}")

        if exchange_rate is None and receive_amount and send_amount:
            effective_send = send_amount - (total_fee or 0)
            if effective_send > 0:
                exchange_rate = round(receive_amount / effective_send, 6)

        if exchange_rate is None and total_fee is None:
            error = "Could not retrieve rate or fee data from Wise API"

        return ScraperResult(
            provider=self.PROVIDER_NAME,
            from_currency=from_currency,
            to_currency=to_currency,
            send_amount=send_amount,
            receive_amount=receive_amount,
            exchange_rate=exchange_rate,
            fee_fixed=fee_fixed,
            fee_percentage=fee_pct,
            total_fee=total_fee,
            fee_currency=from_currency,
            delivery_time=delivery_time,
            raw_data=json.dumps(raw, default=str)[:4000],
            error=error,
        )
