"""
Flask web application for RemitRadar — serves an interactive dashboard
with Plotly.js charts showing exchange-rate history over the last 30 days.
"""

import os
from datetime import datetime, timedelta

from flask import Flask, jsonify, render_template, request

from database.models import get_engine, get_session, FXRate

app = Flask(
    __name__,
    template_folder=os.path.join(os.path.dirname(__file__), "templates"),
)


def _get_session(db_url: str = "sqlite:///fx_fees.db"):
    engine = get_engine(db_url)
    return get_session(engine)


@app.route("/")
def index():
    """Render the main dashboard page."""
    session = _get_session(app.config.get("DB_URL", "sqlite:///fx_fees.db"))

    # Fetch distinct currency pairs available in the DB
    pairs = (
        session.query(FXRate.from_currency, FXRate.to_currency)
        .filter(FXRate.error.is_(None))
        .distinct()
        .all()
    )
    pair_list = sorted({f"{fc}/{tc}" for fc, tc in pairs})

    # Fetch distinct providers
    providers = sorted(
        r[0]
        for r in session.query(FXRate.provider).filter(FXRate.error.is_(None)).distinct().all()
    )

    session.close()
    return render_template("dashboard.html", pairs=pair_list, providers=providers)


@app.route("/api/rates")
def api_rates():
    """
    Return exchange-rate history for charting.

    Query params:
        pair   – e.g. "GBP/USD" (required)
        days   – lookback window, default 30
        amount – send amount filter (optional, returns all if omitted)
    """
    session = _get_session(app.config.get("DB_URL", "sqlite:///fx_fees.db"))

    pair = request.args.get("pair", "GBP/USD")
    days = int(request.args.get("days", 30))
    amount = request.args.get("amount", type=float)

    parts = pair.upper().replace("-", "/").split("/")
    if len(parts) != 2:
        return jsonify({"error": "Invalid pair format. Use FROM/TO."}), 400
    from_cur, to_cur = parts

    since = datetime.utcnow() - timedelta(days=days)

    query = (
        session.query(FXRate)
        .filter(
            FXRate.from_currency == from_cur,
            FXRate.to_currency == to_cur,
            FXRate.scraped_at >= since,
            FXRate.error.is_(None),
        )
        .order_by(FXRate.scraped_at)
    )

    if amount is not None:
        query = query.filter(FXRate.send_amount == amount)

    rows = query.all()

    # Group by provider
    providers: dict[str, list[dict]] = {}
    for row in rows:
        entry = {
            "date": row.scraped_at.isoformat(),
            "rate": row.exchange_rate,
            "send_amount": row.send_amount,
            "receive_amount": row.receive_amount,
            "total_fee": row.total_fee,
            "fee_percentage": row.fee_percentage,
            "delivery_time": row.delivery_time,
        }
        providers.setdefault(row.provider, []).append(entry)

    session.close()
    return jsonify({
        "pair": f"{from_cur}/{to_cur}",
        "days": days,
        "providers": providers,
    })


@app.route("/api/pairs")
def api_pairs():
    """Return the list of available currency pairs."""
    session = _get_session(app.config.get("DB_URL", "sqlite:///fx_fees.db"))
    pairs = (
        session.query(FXRate.from_currency, FXRate.to_currency)
        .filter(FXRate.error.is_(None))
        .distinct()
        .all()
    )
    session.close()
    return jsonify(sorted({f"{fc}/{tc}" for fc, tc in pairs}))


@app.route("/api/amounts")
def api_amounts():
    """Return distinct send amounts for a given pair."""
    session = _get_session(app.config.get("DB_URL", "sqlite:///fx_fees.db"))
    pair = request.args.get("pair", "GBP/USD")
    parts = pair.upper().replace("-", "/").split("/")
    if len(parts) != 2:
        return jsonify([])
    from_cur, to_cur = parts

    amounts = (
        session.query(FXRate.send_amount)
        .filter(
            FXRate.from_currency == from_cur,
            FXRate.to_currency == to_cur,
            FXRate.error.is_(None),
        )
        .distinct()
        .order_by(FXRate.send_amount)
        .all()
    )
    session.close()
    return jsonify([a[0] for a in amounts])


def create_app(db_url: str = "sqlite:///fx_fees.db") -> Flask:
    """Factory that wires in the DB URL."""
    app.config["DB_URL"] = db_url
    return app
