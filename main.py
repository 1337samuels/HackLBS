#!/usr/bin/env python3
"""
FX Fee Scraper — main entry point.

Scrapes exchange rates and fees from 5 top FX providers:
  1. Wise
  2. XE
  3. OFX
  4. Remitly
  5. Western Union

Results are stored in a local SQLite database (fx_fees.db).

Usage:
    python main.py               # run once for all default pairs/amounts
    python main.py --pairs GBP/USD GBP/EUR USD/EUR
    python main.py --amounts 100 500 1000 5000
    python main.py --provider wise xe
    python main.py --schedule 60  # run every 60 minutes
    python main.py --report       # print a summary from the database
    python main.py --web          # launch interactive web dashboard
    python main.py --demo-history # seed 30 days of historical demo data
"""

import argparse
import logging
import math
import random
import sys
import time
from datetime import datetime, timedelta
from typing import Optional

from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich import box

from database.models import get_engine, get_session, FXRate, MidMarketRate
from scrapers.wise import WiseScraper
from scrapers.xe import XEScraper
from scrapers.ofx import OFXScraper
from scrapers.remitly import RemitlyScraper
from scrapers.westernunion import WesternUnionScraper
from scrapers.base import ScraperResult

console = Console()

# ── Demo data ─────────────────────────────────────────────────────────────────
# Realistic indicative rates/fees as of early 2026 (for demo / offline use).
# Format: (provider, from, to, rate, fee_fixed, delivery)
DEMO_RATES: dict[tuple[str, str], dict] = {
    # GBP → USD
    ("GBP", "USD"): {"mid": 1.2650},
    # GBP → EUR
    ("GBP", "EUR"): {"mid": 1.1720},
    # USD → EUR
    ("USD", "EUR"): {"mid": 0.9270},
    # USD → GBP
    ("USD", "GBP"): {"mid": 0.7905},
    # EUR → USD
    ("EUR", "USD"): {"mid": 1.0790},
    # EUR → GBP
    ("EUR", "GBP"): {"mid": 0.8531},
}

DEMO_PROVIDER_CONFIG = [
    # (provider, margin_pct, fixed_fee, delivery)
    ("Wise",          0.0065, 3.50,  "within 1 business day"),
    ("XE",            0.0130, 0.00,  "1-2 business days"),
    ("OFX",           0.0110, 0.00,  "1-2 business days"),
    ("Remitly",       0.0095, 2.99,  "within 24 hours"),
    ("Western Union", 0.0190, 4.90,  "same day"),
]


def seed_demo_data(session, currency_pairs, amounts):
    """Populate the DB with realistic indicative data for offline demonstration."""
    from datetime import timezone

    count = 0
    now = datetime.utcnow()
    for fc, tc in currency_pairs:
        mid_info = DEMO_RATES.get((fc, tc))
        if mid_info is None:
            # Compute reverse if available
            rev = DEMO_RATES.get((tc, fc))
            if rev:
                mid_rate = 1.0 / rev["mid"]
            else:
                continue
        else:
            mid_rate = mid_info["mid"]

        for provider, margin, fixed_fee, delivery in DEMO_PROVIDER_CONFIG:
            for amount in amounts:
                offered_rate = round(mid_rate * (1 - margin), 6)
                receive = round((amount - fixed_fee) * offered_rate, 2)
                fee_pct = round((margin + fixed_fee / amount) * 100, 4)
                row = FXRate(
                    provider=provider,
                    from_currency=fc,
                    to_currency=tc,
                    send_amount=amount,
                    receive_amount=receive,
                    exchange_rate=offered_rate,
                    fee_fixed=fixed_fee,
                    fee_percentage=fee_pct,
                    total_fee=round(fixed_fee + amount * margin, 2),
                    fee_currency=fc,
                    delivery_time=delivery,
                    raw_data='{"source":"demo"}',
                    scraped_at=now,
                    error=None,
                )
                session.add(row)
                count += 1
    session.commit()
    console.print(f"[green]Demo data seeded: {count} records[/green]")
    return count


def seed_demo_history(session, currency_pairs, amounts, days=30):
    """Seed 30 days of historical demo data with realistic daily fluctuations."""
    count = 0
    now = datetime.utcnow()

    for fc, tc in currency_pairs:
        mid_info = DEMO_RATES.get((fc, tc))
        if mid_info is None:
            rev = DEMO_RATES.get((tc, fc))
            if rev:
                base_mid = 1.0 / rev["mid"]
            else:
                continue
        else:
            base_mid = mid_info["mid"]

        for provider, margin, fixed_fee, delivery in DEMO_PROVIDER_CONFIG:
            # Each provider gets a slightly different random walk
            random.seed(hash((fc, tc, provider)))
            drift = 0.0

            for day_offset in range(days, -1, -1):
                ts = now - timedelta(days=day_offset)

                # Simulate realistic daily fluctuation: small random walk
                drift += random.gauss(0, 0.0008)
                # Add a gentle sine-wave trend
                trend = 0.005 * math.sin(2 * math.pi * (days - day_offset) / 15)
                daily_mid = base_mid * (1 + drift + trend)

                for amount in amounts:
                    offered_rate = round(daily_mid * (1 - margin), 6)
                    receive = round((amount - fixed_fee) * offered_rate, 2)
                    fee_pct = round((margin + fixed_fee / amount) * 100, 4)
                    row = FXRate(
                        provider=provider,
                        from_currency=fc,
                        to_currency=tc,
                        send_amount=amount,
                        receive_amount=receive,
                        exchange_rate=offered_rate,
                        fee_fixed=fixed_fee,
                        fee_percentage=fee_pct,
                        total_fee=round(fixed_fee + amount * margin, 2),
                        fee_currency=fc,
                        delivery_time=delivery,
                        raw_data='{"source":"demo_history"}',
                        scraped_at=ts,
                        error=None,
                    )
                    session.add(row)
                    count += 1

    session.commit()
    console.print(f"[green]Historical demo data seeded: {count} records over {days} days[/green]")
    return count

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.FileHandler("scraper.log"), logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

# ── Default configuration ────────────────────────────────────────────────────

DEFAULT_CURRENCY_PAIRS = [
    ("GBP", "USD"),
    ("GBP", "EUR"),
    ("USD", "EUR"),
    ("USD", "GBP"),
    ("EUR", "USD"),
    ("EUR", "GBP"),
]

DEFAULT_AMOUNTS = [100.0, 500.0, 1000.0, 5000.0, 10000.0]

ALL_SCRAPERS = {
    "wise": WiseScraper,
    "xe": XEScraper,
    "ofx": OFXScraper,
    "remitly": RemitlyScraper,
    "westernunion": WesternUnionScraper,
}

# ── Database helpers ─────────────────────────────────────────────────────────

def save_results(session, results: list[ScraperResult]):
    """Persist scrape results to the database."""
    saved = 0
    for r in results:
        row = FXRate(
            provider=r.provider,
            from_currency=r.from_currency,
            to_currency=r.to_currency,
            send_amount=r.send_amount,
            receive_amount=r.receive_amount,
            exchange_rate=r.exchange_rate,
            fee_fixed=r.fee_fixed,
            fee_percentage=r.fee_percentage,
            total_fee=r.total_fee,
            fee_currency=r.fee_currency,
            delivery_time=r.delivery_time,
            raw_data=r.raw_data,
            scraped_at=r.scraped_at,
            error=r.error,
        )
        session.add(row)
        saved += 1
    session.commit()
    return saved


# ── Scraping ─────────────────────────────────────────────────────────────────

def run_scrapers(
    providers: list[str],
    currency_pairs: list[tuple[str, str]],
    amounts: list[float],
) -> list[ScraperResult]:
    """Instantiate and run each enabled scraper."""
    all_results: list[ScraperResult] = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
        transient=True,
    ) as progress:
        for name in providers:
            cls = ALL_SCRAPERS[name]
            task = progress.add_task(f"[cyan]Scraping {cls.PROVIDER_NAME}...", total=None)
            try:
                scraper = cls()
                results = scraper.get_quotes(currency_pairs, amounts)
                all_results.extend(results)
                ok = sum(1 for r in results if r.is_ok())
                console.print(
                    f"[green]✓[/green] {cls.PROVIDER_NAME}: "
                    f"{ok}/{len(results)} quotes retrieved"
                )
            except Exception as exc:
                console.print(f"[red]✗[/red] {cls.PROVIDER_NAME}: {exc}")
                logger.exception(f"Scraper {name} crashed")
            finally:
                progress.remove_task(task)

    return all_results


# ── Reporting ─────────────────────────────────────────────────────────────────

def print_report(session, from_currency: str = "GBP", to_currency: str = "USD",
                 amount: float = 1000.0, hours: int = 24):
    """Print a comparison table for a given currency pair and amount."""

    since = datetime.utcnow() - timedelta(hours=hours)
    rows = (
        session.query(FXRate)
        .filter(
            FXRate.from_currency == from_currency,
            FXRate.to_currency == to_currency,
            FXRate.send_amount == amount,
            FXRate.scraped_at >= since,
            FXRate.error.is_(None),
        )
        .order_by(FXRate.provider, FXRate.scraped_at.desc())
        .all()
    )

    if not rows:
        console.print(
            f"[yellow]No data found for {from_currency}->{to_currency} "
            f"amount={amount} in last {hours}h[/yellow]"
        )
        return

    # Deduplicate: keep latest per provider
    seen: dict[str, FXRate] = {}
    for row in rows:
        if row.provider not in seen:
            seen[row.provider] = row

    table = Table(
        title=f"FX Comparison: {amount} {from_currency} → {to_currency}",
        box=box.ROUNDED,
        show_lines=True,
    )
    table.add_column("Provider", style="bold cyan", no_wrap=True)
    table.add_column("Rate", justify="right")
    table.add_column("You receive", justify="right", style="green")
    table.add_column("Total fee", justify="right", style="yellow")
    table.add_column("Fee %", justify="right")
    table.add_column("Delivery", style="dim")
    table.add_column("Scraped at", style="dim")

    # Sort by receive amount descending (best deal first)
    sorted_rows = sorted(seen.values(), key=lambda r: r.receive_amount or 0, reverse=True)

    for row in sorted_rows:
        table.add_row(
            row.provider,
            f"{row.exchange_rate:.4f}" if row.exchange_rate else "N/A",
            f"{row.receive_amount:,.2f} {to_currency}" if row.receive_amount else "N/A",
            f"{row.total_fee:.2f} {row.fee_currency}" if row.total_fee else "N/A",
            f"{row.fee_percentage:.2f}%" if row.fee_percentage else "N/A",
            row.delivery_time or "N/A",
            row.scraped_at.strftime("%H:%M:%S"),
        )

    console.print(table)


def print_all_pairs_report(session, hours: int = 24):
    """Print a summary of all currency pairs in the database."""
    since = datetime.utcnow() - timedelta(hours=hours)
    pairs = (
        session.query(FXRate.from_currency, FXRate.to_currency)
        .filter(FXRate.scraped_at >= since, FXRate.error.is_(None))
        .distinct()
        .all()
    )
    amounts = (
        session.query(FXRate.send_amount)
        .filter(FXRate.scraped_at >= since, FXRate.error.is_(None))
        .distinct()
        .all()
    )
    for (fc, tc) in pairs:
        for (amt,) in amounts:
            print_report(session, fc, tc, amt, hours)


def print_db_stats(session):
    """Print summary statistics about data in the database."""
    total = session.query(FXRate).count()
    errors = session.query(FXRate).filter(FXRate.error.isnot(None)).count()
    providers = [r[0] for r in session.query(FXRate.provider).distinct().all()]
    oldest = session.query(FXRate).order_by(FXRate.scraped_at).first()
    newest = session.query(FXRate).order_by(FXRate.scraped_at.desc()).first()

    console.print(f"\n[bold]Database statistics:[/bold]")
    console.print(f"  Total records : {total}")
    console.print(f"  Errors        : {errors}")
    console.print(f"  Providers     : {', '.join(providers) or 'none'}")
    if oldest:
        console.print(f"  Oldest record : {oldest.scraped_at}")
    if newest:
        console.print(f"  Newest record : {newest.scraped_at}")


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="FX Fee Scraper")
    p.add_argument(
        "--providers", nargs="+",
        choices=list(ALL_SCRAPERS.keys()),
        default=list(ALL_SCRAPERS.keys()),
        help="Providers to scrape (default: all)",
    )
    p.add_argument(
        "--pairs", nargs="+",
        metavar="FROM/TO",
        help="Currency pairs e.g. GBP/USD USD/EUR (default: 6 major pairs)",
    )
    p.add_argument(
        "--amounts", nargs="+", type=float,
        default=DEFAULT_AMOUNTS,
        help="Send amounts to query (default: 100 500 1000 5000 10000)",
    )
    p.add_argument(
        "--db", default="sqlite:///fx_fees.db",
        help="SQLAlchemy database URL (default: sqlite:///fx_fees.db)",
    )
    p.add_argument(
        "--schedule", type=int, metavar="MINUTES",
        help="Run repeatedly every N minutes",
    )
    p.add_argument(
        "--report", action="store_true",
        help="Print comparison report from existing DB data and exit",
    )
    p.add_argument(
        "--report-pair", metavar="FROM/TO",
        help="Currency pair for report (default: GBP/USD)",
    )
    p.add_argument(
        "--report-amount", type=float, default=1000.0,
        help="Amount for report (default: 1000)",
    )
    p.add_argument(
        "--stats", action="store_true",
        help="Show database statistics",
    )
    p.add_argument(
        "--demo", action="store_true",
        help="Seed the DB with realistic sample data (no network required)",
    )
    p.add_argument(
        "--demo-history", action="store_true",
        help="Seed 30 days of historical demo data for graph visualisation",
    )
    p.add_argument(
        "--web", action="store_true",
        help="Launch the interactive web dashboard with exchange-rate charts",
    )
    p.add_argument(
        "--web-port", type=int, default=5000,
        help="Port for the web dashboard (default: 5000)",
    )
    return p.parse_args()


def main():
    args = parse_args()

    engine = get_engine(args.db)
    session = get_session(engine)

    # Parse currency pairs
    if args.pairs:
        currency_pairs = []
        for pair in args.pairs:
            parts = pair.upper().replace("-", "/").split("/")
            if len(parts) != 2:
                console.print(f"[red]Invalid pair format: {pair} (use FROM/TO)[/red]")
                sys.exit(1)
            currency_pairs.append((parts[0], parts[1]))
    else:
        currency_pairs = DEFAULT_CURRENCY_PAIRS

    # Demo seed mode
    if args.demo:
        seed_demo_data(session, currency_pairs, args.amounts)
        console.print("\n[bold]Sample report after seeding:[/bold]")
        print_report(session, currency_pairs[0][0], currency_pairs[0][1], args.amounts[2])
        return

    # Demo history seed mode (30 days of data for graphs)
    if args.demo_history:
        seed_demo_history(session, currency_pairs, args.amounts)
        console.print(
            "\n[bold]30 days of historical data seeded.[/bold]\n"
            "Run [cyan]python main.py --web[/cyan] to view the charts."
        )
        return

    # Web dashboard mode
    if args.web:
        from web.app import create_app
        webapp = create_app(args.db)
        console.print(
            f"\n[bold]RemitRadar Web Dashboard[/bold]\n"
            f"Open [link=http://127.0.0.1:{args.web_port}]http://127.0.0.1:{args.web_port}[/link] in your browser.\n"
            f"Press Ctrl+C to stop.\n"
        )
        webapp.run(host="0.0.0.0", port=args.web_port, debug=True)
        return

    # Report-only mode
    if args.stats:
        print_db_stats(session)
        return

    if args.report:
        if args.report_pair:
            parts = args.report_pair.upper().split("/")
            print_report(session, parts[0], parts[1], args.report_amount)
        else:
            print_all_pairs_report(session)
        return

    console.print(
        f"\n[bold]FX Fee Scraper[/bold] — "
        f"{len(args.providers)} providers, "
        f"{len(currency_pairs)} pairs, "
        f"{len(args.amounts)} amounts\n"
    )

    def run_once():
        console.rule(f"[bold cyan]Run at {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")
        results = run_scrapers(args.providers, currency_pairs, args.amounts)
        n = save_results(session, results)
        ok = sum(1 for r in results if r.is_ok())
        console.print(f"\n[bold green]Saved {n} records[/bold green] ({ok} successful, {n-ok} errors)\n")

        # Show a quick report for the most common pair
        for fc, tc in currency_pairs[:1]:
            for amt in [args.amounts[2] if len(args.amounts) > 2 else args.amounts[0]]:
                print_report(session, fc, tc, amt)

    if args.schedule:
        console.print(f"[cyan]Scheduled mode: running every {args.schedule} minute(s)[/cyan]")
        while True:
            run_once()
            console.print(f"Next run in {args.schedule} minutes. Press Ctrl+C to stop.")
            time.sleep(args.schedule * 60)
    else:
        run_once()


if __name__ == "__main__":
    main()
