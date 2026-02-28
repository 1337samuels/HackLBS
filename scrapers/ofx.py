"""
OFX scraper.

OFX is an Australian-based FX provider that operates globally.
They publish exchange rates on their website and their rate API is
accessible without authentication for indicative quotes.

Strategy:
- Use OFX's public rate API endpoint used by their website calculator.
- URL: https://www.ofx.com/api/...
"""

import json
import logging
from typing import Optional

from .base import BaseScraper, ScraperResult, JSON_HEADERS

logger = logging.getLogger(__name__)

# OFX public rate API (used by their web calculator)
OFX_RATE_API = "https://www.ofx.com/api/tradingrate/GetTradeableRates"
OFX_QUOTE_API = "https://www.ofx.com/api/tradingrate/GetIndicativeRateWithFees"


class OFXScraper(BaseScraper):
    PROVIDER_NAME = "OFX"

    def __init__(self):
        super().__init__()
        self.session.headers.update({
            "Origin": "https://www.ofx.com",
            "Referer": "https://www.ofx.com/en-gb/exchange-rates/",
        })

    def _get_rate(self, from_currency: str, to_currency: str) -> Optional[dict]:
        """Fetch OFX's indicative rate."""
        # OFX uses "BuyCurrency/SellCurrency" naming (from customer perspective)
        # Customer sends from_currency, receives to_currency
        params = {
            "buyCurrency": to_currency,
            "sellCurrency": from_currency,
            "channel": "web",
        }
        try:
            resp = self.get(OFX_RATE_API, params=params, headers=JSON_HEADERS)
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            logger.warning(f"OFX rate API failed: {exc}")
        return None

    def _get_quote_with_fees(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """Fetch OFX quote with fee breakdown."""
        payload = {
            "buyCurrency": to_currency,
            "sellCurrency": from_currency,
            "sellAmount": send_amount,
            "buyAmount": None,
            "fixedSide": "sell",
            "channel": "web",
            "transferPurpose": "OTHER",
        }
        try:
            resp = self.post(
                OFX_QUOTE_API,
                json=payload,
                headers={**JSON_HEADERS, "Content-Type": "application/json"},
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            logger.warning(f"OFX quote API failed: {exc}")
        return None

    def _scrape_rate_from_page(self, from_currency: str, to_currency: str) -> Optional[float]:
        """Fallback: scrape the OFX exchange rates page."""
        import re
        from bs4 import BeautifulSoup

        url = f"https://www.ofx.com/en-gb/exchange-rates/{from_currency.lower()}-{to_currency.lower()}/"
        try:
            resp = self.get(url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")
            # Look for rate in the page text
            rate_el = soup.find(class_=re.compile(r"rate|Rate|exchange"))
            if rate_el:
                text = rate_el.get_text()
                matches = re.findall(r"\d+\.\d{4,}", text)
                if matches:
                    return float(matches[0])
        except Exception as exc:
            logger.warning(f"OFX page scrape failed: {exc}")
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

        # 1. Try quote API with fees
        quote = self._get_quote_with_fees(from_currency, to_currency, send_amount)
        if quote:
            raw["quote"] = quote
            try:
                exchange_rate = float(quote.get("customerRate") or quote.get("rate") or 0) or None
                receive_amount = float(quote.get("buyAmount") or quote.get("targetAmount") or 0) or None
                fee_fixed = float(quote.get("fee") or quote.get("transferFee") or 0) or None
                total_fee = fee_fixed
                delivery_time = quote.get("deliveryDate") or quote.get("eta")
                if total_fee and send_amount:
                    fee_pct = round((total_fee / send_amount) * 100, 4)
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(f"OFX: failed to parse quote: {exc}")

        # 2. Try rate API
        if exchange_rate is None:
            rate_data = self._get_rate(from_currency, to_currency)
            if rate_data:
                raw["rate_data"] = rate_data
                try:
                    rate = (
                        rate_data.get("customerRate")
                        or rate_data.get("rate")
                        or (rate_data.get("rates", [{}])[0] or {}).get("rate")
                    )
                    if rate:
                        exchange_rate = float(rate)
                        receive_amount = round(send_amount * exchange_rate, 2)
                except (KeyError, TypeError, IndexError, ValueError) as exc:
                    logger.warning(f"OFX: failed to parse rate data: {exc}")

        # 3. Fallback page scrape
        if exchange_rate is None:
            page_rate = self._scrape_rate_from_page(from_currency, to_currency)
            if page_rate:
                exchange_rate = page_rate
                raw["page_rate"] = page_rate
                receive_amount = round(send_amount * exchange_rate, 2)

        if exchange_rate is None:
            error = "Could not retrieve rate data from OFX"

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
