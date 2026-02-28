"""
Remitly scraper.

Remitly is a major digital remittance service. They expose a public
rate/fee estimation API that their calculator uses.

Strategy:
- Call Remitly's public estimate API to get rate and fees.
- Fallback: scrape their website calculator page.
"""

import json
import logging
from typing import Optional

from .base import BaseScraper, ScraperResult, JSON_HEADERS

logger = logging.getLogger(__name__)

REMITLY_ESTIMATE_URL = "https://api.remitly.io/v3/pricing/estimate"
REMITLY_CORRIDORS_URL = "https://api.remitly.io/v3/pricing/corridors"


class RemitlyScraper(BaseScraper):
    PROVIDER_NAME = "Remitly"

    # Remitly's corridor codes (send country -> receive country mapping)
    # We map currency pairs to Remitly's corridor format
    CURRENCY_TO_COUNTRY = {
        "GBP": "GBR",
        "USD": "USA",
        "EUR": "EUR",   # Eurozone
        "CAD": "CAN",
        "AUD": "AUS",
        "JPY": "JPN",
        "INR": "IND",
        "MXN": "MEX",
        "PHP": "PHL",
    }

    def __init__(self):
        super().__init__()
        self.session.headers.update({
            "Origin": "https://www.remitly.com",
            "Referer": "https://www.remitly.com/",
        })

    def _get_estimate(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """Call Remitly's public pricing estimate endpoint."""
        params = {
            "anchor_currency": from_currency,
            "anchor_amount": str(int(send_amount)),
            "send_currency": from_currency,
            "receive_currency": to_currency,
            "conduit": "bank_deposit",   # bank transfer
        }
        try:
            resp = self.get(
                REMITLY_ESTIMATE_URL,
                params=params,
                headers={**JSON_HEADERS, "Accept": "application/json"},
            )
            if resp.status_code == 200:
                return resp.json()
            logger.warning(f"Remitly estimate API returned {resp.status_code}: {resp.text[:200]}")
        except Exception as exc:
            logger.warning(f"Remitly estimate API failed: {exc}")
        return None

    def _scrape_landing_page(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """
        Scrape Remitly's send money page which embeds rate data in the HTML
        as JSON in a <script type="application/ld+json"> or window.__data blob.
        """
        import re
        from bs4 import BeautifulSoup

        url = f"https://www.remitly.com/gb/en/corridors/{from_currency.lower()}-to-{to_currency.lower()}"
        try:
            resp = self.get(url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            # Search for JSON-LD rate data
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    data = json.loads(script.string)
                    if "exchangeRate" in str(data):
                        return {"ld_json": data}
                except Exception:
                    pass

            # Search for embedded data in regular scripts
            for script in soup.find_all("script"):
                if script.string and "exchangeRate" in script.string:
                    match = re.search(r'"exchangeRate"\s*:\s*"?([\d.]+)"?', script.string)
                    if match:
                        return {"exchange_rate": float(match.group(1))}

        except Exception as exc:
            logger.warning(f"Remitly page scrape failed: {exc}")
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

        # 1. Try the estimate API
        estimate = self._get_estimate(from_currency, to_currency, send_amount)
        if estimate:
            raw["estimate"] = estimate
            try:
                # Remitly response structure varies; handle common shapes
                data = estimate
                if "data" in estimate:
                    data = estimate["data"]

                exchange_rate = float(
                    data.get("exchange_rate")
                    or data.get("exchangeRate")
                    or data.get("rate")
                    or 0
                ) or None

                receive_amount = float(
                    data.get("receive_amount")
                    or data.get("receiveAmount")
                    or data.get("target_amount")
                    or 0
                ) or None

                fee_fixed = float(
                    data.get("fee")
                    or data.get("send_fee")
                    or data.get("transferFee")
                    or 0
                ) or None
                total_fee = fee_fixed

                delivery_time = (
                    data.get("delivery_estimate")
                    or data.get("estimated_arrival")
                    or data.get("speed")
                )

                if total_fee and send_amount:
                    fee_pct = round((total_fee / send_amount) * 100, 4)

            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(f"Remitly: failed to parse estimate: {exc}")

        # 2. Fallback to page scrape
        if exchange_rate is None:
            page_data = self._scrape_landing_page(from_currency, to_currency, send_amount)
            if page_data:
                raw["page_data"] = page_data
                rate = page_data.get("exchange_rate")
                if rate:
                    exchange_rate = float(rate)
                    receive_amount = round(send_amount * exchange_rate, 2)

        if exchange_rate is None:
            error = "Could not retrieve rate data from Remitly"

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
            delivery_time=str(delivery_time) if delivery_time else None,
            raw_data=json.dumps(raw, default=str)[:4000],
            error=error,
        )
