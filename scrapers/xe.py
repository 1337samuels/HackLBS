"""
XE.com scraper.

XE is one of the most popular FX reference sites. They provide exchange rates
and a money transfer service. Their rates page loads data via internal JSON APIs.

Strategy:
1. XE Money Transfer uses an endpoint they call from the /send-money calculator.
2. We replicate those API calls to get the offered rate and fee.
"""

import json
import logging
import re
from typing import Optional

from bs4 import BeautifulSoup

from .base import BaseScraper, ScraperResult, JSON_HEADERS

logger = logging.getLogger(__name__)

XE_RATE_URL = "https://www.xe.com/currencyconverter/convert/"
XE_SEND_MONEY_URL = "https://www.xe.com/xemf/api/quote"
XE_GRAPH_URL = "https://www.xe.com/api/protected/midmarket-converter/"


class XEScraper(BaseScraper):
    PROVIDER_NAME = "XE"

    def __init__(self):
        super().__init__()
        self.session.headers.update({
            "Origin": "https://www.xe.com",
            "Referer": "https://www.xe.com/",
        })

    def _get_rate_from_page(self, from_currency: str, to_currency: str) -> Optional[float]:
        """
        Scrape the XE currency converter page to extract the current rate.
        The rate is embedded in the page's JSON data (Next.js __NEXT_DATA__).
        """
        url = XE_RATE_URL
        params = {"Amount": "1", "From": from_currency, "To": to_currency}
        try:
            resp = self.get(url, params=params)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            # XE embeds rate data in a <p> element with class containing "result__BigRate"
            rate_tag = soup.find("p", class_=re.compile(r"result__BigRate"))
            if rate_tag:
                rate_text = rate_tag.get_text(strip=True)
                # Remove currency symbols and commas
                rate_text = re.sub(r"[^\d.]", "", rate_text)
                if rate_text:
                    return float(rate_text)

            # Fallback: search in __NEXT_DATA__ JSON blob
            script = soup.find("script", id="__NEXT_DATA__")
            if script:
                data = json.loads(script.string)
                # Navigate to the rate in the deeply nested structure
                try:
                    props = data["props"]["pageProps"]
                    # Different keys depending on page version
                    for key in ("currencyInfo", "conversionResult", "rate"):
                        if key in props:
                            node = props[key]
                            if isinstance(node, dict) and "rate" in node:
                                return float(node["rate"])
                            elif isinstance(node, (int, float)):
                                return float(node)
                except (KeyError, TypeError):
                    pass

        except Exception as exc:
            logger.warning(f"XE page scrape failed: {exc}")
        return None

    def _get_send_money_quote(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """
        Call XE's money transfer quote API (same endpoint used by their calculator).
        """
        payload = {
            "sellCurrency": from_currency,
            "buyCurrency": to_currency,
            "fixedSide": "sell",
            "amount": send_amount,
            "paymentMethod": "BankTransfer",
        }
        try:
            resp = self.post(
                XE_SEND_MONEY_URL,
                json=payload,
                headers={**JSON_HEADERS, "Referer": "https://www.xe.com/send-money/"},
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            logger.warning(f"XE send-money quote failed: {exc}")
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

        # 1. Try the send-money quote API
        quote = self._get_send_money_quote(from_currency, to_currency, send_amount)
        if quote:
            raw["send_money_quote"] = quote
            try:
                exchange_rate = float(quote.get("customerRate") or quote.get("rate") or 0) or None
                receive_amount = float(quote.get("buyAmount") or quote.get("receiveAmount") or 0) or None
                fee_fixed = float(quote.get("fee") or quote.get("transferFee") or 0) or None
                total_fee = fee_fixed
                if total_fee and send_amount:
                    fee_pct = round((total_fee / send_amount) * 100, 4)
                delivery_time = str(quote.get("deliveryTime") or quote.get("eta") or "")
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(f"XE: failed to parse quote: {exc}")

        # 2. Fallback to page scraping for the exchange rate
        if exchange_rate is None:
            page_rate = self._get_rate_from_page(from_currency, to_currency)
            if page_rate:
                exchange_rate = page_rate
                raw["page_rate"] = page_rate
                # XE Money Transfer typically charges ~1-2% margin + fixed fee
                # When we can only get the rate (no fee breakdown), record that
                if receive_amount is None and exchange_rate:
                    # XE applies a ~1.3% spread on top of mid-market
                    # We note this as an approximation
                    receive_amount = round(send_amount * exchange_rate, 2)

        if exchange_rate is None:
            error = "Could not retrieve rate data from XE"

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
            delivery_time=delivery_time or None,
            raw_data=json.dumps(raw, default=str)[:4000],
            error=error,
        )
