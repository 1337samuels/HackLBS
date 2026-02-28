"""
Western Union scraper.

Western Union is the world's largest money transfer service.
They have a price estimator on their website backed by a JSON API.

Strategy:
- Call Western Union's public FX quote API used by their price estimator.
- The endpoint returns the rate, fee, and receive amount.
"""

import json
import logging
from typing import Optional

from .base import BaseScraper, ScraperResult, JSON_HEADERS

logger = logging.getLogger(__name__)

# WU price estimator API (used by their website calculator)
WU_PRICE_URL = "https://www.westernunion.com/wuconnect/rest/pricepoint/getpricepointdetails"
WU_FX_URL = "https://www.westernunion.com/content/dam/wu/json/fx-rates.json"

# WU country codes for common currencies
CURRENCY_TO_ISO2 = {
    "GBP": "GB",
    "USD": "US",
    "EUR": "DE",   # Germany as Eurozone representative
    "CAD": "CA",
    "AUD": "AU",
    "JPY": "JP",
    "INR": "IN",
    "MXN": "MX",
    "PHP": "PH",
    "CHF": "CH",
    "SGD": "SG",
    "HKD": "HK",
    "NZD": "NZ",
    "SEK": "SE",
    "NOK": "NO",
    "DKK": "DK",
    "ZAR": "ZA",
    "BRL": "BR",
    "CNY": "CN",
    "TRY": "TR",
}


class WesternUnionScraper(BaseScraper):
    PROVIDER_NAME = "Western Union"

    def __init__(self):
        super().__init__()
        self.session.headers.update({
            "Origin": "https://www.westernunion.com",
            "Referer": "https://www.westernunion.com/",
        })

    def _get_fx_rates_json(self) -> Optional[dict]:
        """
        Fetch WU's published FX rates JSON file.
        Western Union publishes indicative rates as a static JSON file.
        """
        try:
            resp = self.get(WU_FX_URL)
            if resp.status_code == 200:
                return resp.json()
        except Exception as exc:
            logger.warning(f"WU FX rates JSON failed: {exc}")
        return None

    def _get_price_estimate(
        self, from_currency: str, to_currency: str, send_amount: float
    ) -> Optional[dict]:
        """
        Call WU's price point API. This is the JSON endpoint behind their
        'Send Money' calculator.
        """
        send_country = CURRENCY_TO_ISO2.get(from_currency, "US")
        receive_country = CURRENCY_TO_ISO2.get(to_currency, "US")

        payload = {
            "originCountry": send_country,
            "destinationCountry": receive_country,
            "originCurrencyCode": from_currency,
            "destinationCurrencyCode": to_currency,
            "principalAmount": str(send_amount),
            "transactionType": "WMN",   # Wire money
            "channel": "WEB",
            "paymentType": "ACH",       # Bank account
            "serviceType": "000",       # Standard
        }
        try:
            resp = self.post(
                WU_PRICE_URL,
                json=payload,
                headers={
                    **JSON_HEADERS,
                    "Content-Type": "application/json; charset=UTF-8",
                },
            )
            if resp.status_code == 200:
                return resp.json()
            logger.warning(f"WU price API returned {resp.status_code}: {resp.text[:200]}")
        except Exception as exc:
            logger.warning(f"WU price API failed: {exc}")
        return None

    def _extract_rate_from_json(
        self, rates_data: dict, from_currency: str, to_currency: str
    ) -> Optional[float]:
        """Extract a specific rate from WU's rates JSON file."""
        try:
            # WU's rates JSON structure: {"rates": [{"from": "GBP", "to": "USD", "rate": 1.26}, ...]}
            rates = rates_data.get("rates") or rates_data.get("fxRates") or []
            for entry in rates:
                fc = entry.get("fromCurrency") or entry.get("from")
                tc = entry.get("toCurrency") or entry.get("to")
                if fc == from_currency and tc == to_currency:
                    return float(entry.get("exchangeRate") or entry.get("rate"))
        except Exception as exc:
            logger.warning(f"WU: failed to parse rates JSON: {exc}")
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

        # 1. Try the price estimator API
        price_data = self._get_price_estimate(from_currency, to_currency, send_amount)
        if price_data:
            raw["price_estimate"] = price_data
            try:
                # WU response varies; handle common structures
                payload = price_data
                if "paymentTransaction" in price_data:
                    payload = price_data["paymentTransaction"]
                elif "pricePoint" in price_data:
                    payload = price_data["pricePoint"]

                exchange_rate = float(
                    payload.get("exchangeRate")
                    or payload.get("fxRate")
                    or payload.get("fx_rate")
                    or 0
                ) or None

                receive_amount = float(
                    payload.get("destinationPrincipalAmount")
                    or payload.get("receiveAmount")
                    or payload.get("payoutAmount")
                    or 0
                ) or None

                fee_fixed = float(
                    payload.get("charges")
                    or payload.get("fee")
                    or payload.get("transferFee")
                    or payload.get("grossCharge")
                    or 0
                ) or None
                total_fee = fee_fixed

                delivery_time = payload.get("deliveryTime") or payload.get("eta")

                if total_fee and send_amount:
                    fee_pct = round((total_fee / send_amount) * 100, 4)

            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(f"WU: failed to parse price estimate: {exc}")

        # 2. Fallback: static FX rates JSON
        if exchange_rate is None:
            rates_json = self._get_fx_rates_json()
            if rates_json:
                raw["fx_rates"] = str(rates_json)[:500]
                rate = self._extract_rate_from_json(rates_json, from_currency, to_currency)
                if rate:
                    exchange_rate = rate
                    # WU typically charges a flat fee + margin
                    # Without the API we can't know exact fee, so record rate only
                    receive_amount = round(send_amount * exchange_rate, 2)

        if exchange_rate is None:
            error = "Could not retrieve rate data from Western Union"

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
