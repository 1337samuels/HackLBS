"""
Base scraper class providing shared HTTP session management,
rate limiting, retry logic, and browser-like headers.
"""

import time
import random
import logging
from abc import ABC, abstractmethod
from typing import Optional
from datetime import datetime, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

# Browser-like headers to reduce bot detection
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

JSON_HEADERS = {
    **HEADERS,
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
}


class ScraperResult:
    """Holds a single scrape result."""

    def __init__(
        self,
        provider: str,
        from_currency: str,
        to_currency: str,
        send_amount: float,
        receive_amount: Optional[float] = None,
        exchange_rate: Optional[float] = None,
        fee_fixed: Optional[float] = None,
        fee_percentage: Optional[float] = None,
        total_fee: Optional[float] = None,
        fee_currency: Optional[str] = None,
        delivery_time: Optional[str] = None,
        raw_data: Optional[str] = None,
        error: Optional[str] = None,
    ):
        self.provider = provider
        self.from_currency = from_currency
        self.to_currency = to_currency
        self.send_amount = send_amount
        self.receive_amount = receive_amount
        self.exchange_rate = exchange_rate
        self.fee_fixed = fee_fixed
        self.fee_percentage = fee_percentage
        self.total_fee = total_fee
        self.fee_currency = fee_currency or from_currency
        self.delivery_time = delivery_time
        self.raw_data = raw_data
        self.error = error
        self.scraped_at = datetime.now(timezone.utc)

    def is_ok(self) -> bool:
        return self.error is None

    def __repr__(self):
        if self.error:
            return f"<ScraperResult ERROR {self.provider}: {self.error}>"
        return (
            f"<ScraperResult {self.provider} {self.from_currency}->{self.to_currency} "
            f"send={self.send_amount} rate={self.exchange_rate:.4f} "
            f"fee={self.total_fee} receive={self.receive_amount}>"
        )


class BaseScraper(ABC):
    """Abstract base class for all FX provider scrapers."""

    PROVIDER_NAME: str = "Unknown"

    # Delay between requests (seconds) - be polite to servers
    REQUEST_DELAY_MIN = 1.0
    REQUEST_DELAY_MAX = 3.0

    TIMEOUT = 20

    def __init__(self):
        self.session = self._build_session()

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST"],
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        session.headers.update(HEADERS)
        return session

    def _sleep(self):
        """Polite delay between requests."""
        time.sleep(random.uniform(self.REQUEST_DELAY_MIN, self.REQUEST_DELAY_MAX))

    def get(self, url: str, **kwargs) -> requests.Response:
        self._sleep()
        logger.debug(f"GET {url}")
        return self.session.get(url, timeout=self.TIMEOUT, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        self._sleep()
        logger.debug(f"POST {url}")
        return self.session.post(url, timeout=self.TIMEOUT, **kwargs)

    @abstractmethod
    def get_quote(
        self,
        from_currency: str,
        to_currency: str,
        send_amount: float,
    ) -> ScraperResult:
        """
        Fetch a single FX quote from the provider.
        Returns a ScraperResult (with error set if the scrape fails).
        """
        pass

    def get_quotes(
        self,
        currency_pairs: list[tuple[str, str]],
        amounts: list[float],
    ) -> list[ScraperResult]:
        """
        Fetch quotes for all (from, to, amount) combinations.
        Catches and records exceptions so one failure doesn't abort the run.
        """
        results = []
        for from_cur, to_cur in currency_pairs:
            for amount in amounts:
                try:
                    result = self.get_quote(from_cur, to_cur, amount)
                    results.append(result)
                    logger.info(f"[{self.PROVIDER_NAME}] {from_cur}->{to_cur} {amount}: {result}")
                except Exception as exc:
                    logger.error(f"[{self.PROVIDER_NAME}] {from_cur}->{to_cur} {amount}: {exc}")
                    results.append(ScraperResult(
                        provider=self.PROVIDER_NAME,
                        from_currency=from_cur,
                        to_currency=to_cur,
                        send_amount=amount,
                        error=str(exc),
                    ))
        return results
