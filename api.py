"""
RemitRadar API — Flask backend serving graph solver results to the frontend.

Endpoints:
  GET /api/routes?amount=5000&optimize=cost   → top-N paths
  GET /api/graph                               → full graph nodes + edges
  GET /api/scenarios                           → pre-computed scenarios from sample data
"""

import json
from pathlib import Path
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

from graph_solver import load_graph, dijkstra, compute_edge_cost, _node_short

app = Flask(__name__, static_folder="frontend", static_url_path="")
CORS(app)

DATA_FILE = Path(__file__).parent / "data" / "fx_graph_ils_gbp.json"
_graph_cache = None


def get_graph():
    global _graph_cache
    if _graph_cache is None:
        _graph_cache = load_graph(DATA_FILE)
    return _graph_cache


def _node_display(node_id: str, graph: dict) -> dict:
    for n in graph["nodes"]:
        if n["id"] == node_id:
            return {
                "id": node_id,
                "platform": n["platform"],
                "currency": n["currency"],
                "type": n["type"],
                "short": f"{n['platform']} ({n['currency']})",
            }
    parts = node_id.split("__")
    return {"id": node_id, "platform": parts[0], "currency": parts[1] if len(parts) > 1 else "", "type": "unknown", "short": _node_short(node_id)}


@app.route("/")
def index():
    return send_from_directory("frontend", "index.html")


@app.route("/api/routes")
def api_routes():
    graph = get_graph()
    try:
        amount = float(request.args.get("amount", 5000))
    except ValueError:
        return jsonify({"error": "Invalid amount"}), 400

    optimize = request.args.get("optimize", "cost")
    if optimize not in ("cost", "speed"):
        optimize = "cost"

    src = request.args.get("from", "bank_il__ILS")
    dst = request.args.get("to", "bank_uk__GBP")

    results = dijkstra(graph, src, dst, amount, optimize=optimize)

    mid_rate = graph["_meta"]["mid_market_rates"].get("ILS/GBP", 0.2095)
    mid_gbp = round(amount * mid_rate, 2)

    enriched = []
    for rank, r in enumerate(results[:3], 1):
        # Build enriched node list
        nodes = [_node_display(nid, graph) for nid in r["path_nodes"]]

        # Build per-edge breakdown
        edge_details = []
        for eid in r["path_edges"]:
            edge = next((e for e in graph["edges"] if e["id"] == eid), None)
            if edge:
                cost = compute_edge_cost(edge, amount) or 0
                edge_details.append({
                    "id": eid,
                    "label": edge.get("label", eid),
                    "cost_ils": round(cost, 2),
                    "cost_pct": round(cost / amount * 100, 3) if amount else 0,
                    "delivery_hours": edge.get("delivery_hours", 0),
                    "fee_type": edge["fee"].get("type", "unknown"),
                    "from": edge["from"],
                    "to": edge["to"],
                })

        gbp = r.get("gbp_received") or 0
        savings_vs_direct = None
        direct = next((res for res in dijkstra(graph, src, dst, amount) if len(res["path_nodes"]) == 2), None)
        if direct and direct.get("gbp_received"):
            savings_vs_direct = round(gbp - direct["gbp_received"], 2)

        hours = r["delivery_hours"]
        if hours < 0.5:
            delivery_str = "Instant"
        elif hours < 24:
            h = int(round(hours))
            delivery_str = f"{h} hour{'s' if h != 1 else ''}"
        else:
            days = int(round(hours / 24))
            delivery_str = f"{days}–{days+1} business days" if days < 4 else f"~{days} days"

        enriched.append({
            "rank": rank,
            "path_nodes": nodes,
            "path_edges": r["path_edges"],
            "edge_details": edge_details,
            "gbp_received": gbp,
            "savings_vs_mid": round(mid_gbp - gbp, 2),
            "savings_vs_direct": savings_vs_direct,
            "cost_ils": r["cost_ils"],
            "cost_pct": r["cost_pct"],
            "delivery_hours": hours,
            "delivery_str": delivery_str,
        })

    return jsonify({
        "amount_ils": amount,
        "mid_market_gbp": mid_gbp,
        "mid_market_rate": mid_rate,
        "optimize": optimize,
        "routes": enriched,
    })


@app.route("/api/graph")
def api_graph():
    graph = get_graph()
    amount = float(request.args.get("amount", 5000))

    nodes = []
    for n in graph["nodes"]:
        nodes.append({
            "id": n["id"],
            "platform": n["platform"],
            "currency": n["currency"],
            "type": n["type"],
            "short": f"{n['platform']} ({n['currency']})",
        })

    edges = []
    for e in graph["edges"]:
        cost = compute_edge_cost(e, amount)
        edges.append({
            "id": e["id"],
            "from": e["from"],
            "to": e["to"],
            "label": e.get("label", ""),
            "available": cost is not None,
            "cost_ils": round(cost, 2) if cost is not None else None,
            "cost_pct": round(cost / amount * 100, 3) if cost and amount else None,
            "delivery_hours": e.get("delivery_hours", 0),
            "fee_type": e["fee"].get("type", "unknown"),
        })

    return jsonify({"nodes": nodes, "edges": edges, "amount_ils": amount})


@app.route("/api/scenarios")
def api_scenarios():
    graph = get_graph()
    scenarios = graph.get("scenarios", [])
    return jsonify({"scenarios": scenarios})


if __name__ == "__main__":
    print("RemitRadar API running at http://localhost:5000")
    app.run(debug=True, port=5000)
