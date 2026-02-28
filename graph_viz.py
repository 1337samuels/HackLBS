"""
graph_viz.py — RemitRadar graph visualizer.

Renders the FX transfer graph as a directed network diagram using
networkx + matplotlib. Highlights the optimal path for a given amount.

Usage:
    python graph_viz.py 5000
    python graph_viz.py 5000 --save fx_graph.png
    python graph_viz.py --no-amount   # show full graph without highlights
"""

import json
import argparse
import textwrap
from pathlib import Path
from typing import Optional

try:
    import networkx as nx
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
except ImportError:
    print("Install dependencies: pip install networkx matplotlib")
    raise

from graph_solver import load_graph, dijkstra, compute_edge_cost, _node_short

DATA_FILE = Path(__file__).parent / "data" / "fx_graph_ils_gbp.json"

# ── Colour palette ────────────────────────────────────────────────────────────
NODE_COLOURS = {
    "source":       "#2ecc71",   # green
    "destination":  "#e74c3c",   # red
    "intermediary": "#3498db",   # blue
}
EDGE_COLOURS = {
    "optimal":  "#f39c12",   # gold  — best path for the given amount
    "default":  "#95a5a6",   # grey  — other edges
    "disabled": "#ecf0f1",   # light — unavailable at this amount
}


def build_nx_graph(graph: dict, send_ils: float) -> tuple[nx.DiGraph, dict, dict]:
    """
    Build a networkx DiGraph from the JSON graph.
    Returns (G, node_attrs, edge_attrs).
    """
    G = nx.DiGraph()

    node_attrs = {}
    for node in graph["nodes"]:
        nid = node["id"]
        G.add_node(nid)
        node_attrs[nid] = {
            "label": f"{node['platform']}\n({node['currency']})",
            "type": node["type"],
            "colour": NODE_COLOURS.get(node["type"], "#bdc3c7"),
        }

    edge_attrs = {}
    for edge in graph["edges"]:
        frm, to, eid = edge["from"], edge["to"], edge["id"]
        cost = compute_edge_cost(edge, send_ils)
        available = cost is not None
        cost_pct = round(cost / send_ils * 100, 2) if cost and send_ils else 0

        G.add_edge(frm, to, id=eid)
        edge_attrs[(frm, to)] = {
            "id": eid,
            "label": edge.get("label", ""),
            "cost_ils": round(cost, 1) if cost else None,
            "cost_pct": cost_pct,
            "available": available,
            "colour": EDGE_COLOURS["disabled"] if not available else EDGE_COLOURS["default"],
            "width": 1.0 if available else 0.5,
        }

    return G, node_attrs, edge_attrs


def highlight_optimal_path(
    edge_attrs: dict,
    results: list[dict],
):
    """Mark the edges of the best path as optimal."""
    if not results:
        return
    best = results[0]
    path_nodes = best["path_nodes"]
    for i in range(len(path_nodes) - 1):
        key = (path_nodes[i], path_nodes[i + 1])
        if key in edge_attrs:
            edge_attrs[key]["colour"] = EDGE_COLOURS["optimal"]
            edge_attrs[key]["width"] = 3.5


def draw_graph(
    G: nx.DiGraph,
    graph: dict,
    node_attrs: dict,
    edge_attrs: dict,
    send_ils: float,
    results: list[dict],
    save_path: Optional[str] = None,
):

    fig, ax = plt.subplots(figsize=(18, 11))
    fig.patch.set_facecolor("#1a1a2e")
    ax.set_facecolor("#16213e")

    # Custom layout: source left, destination right, intermediaries in between
    pos = {
        "bank_il__ILS":   (-2.5,  0.0),
        "wise__ILS":      (-0.8,  1.5),
        "wise__USD":      ( 0.5,  2.2),
        "wise__GBP":      ( 1.8,  1.5),
        "revolut__ILS":   (-0.8,  0.5),
        "revolut__GBP":   ( 1.8,  0.5),
        "xe__ILS":        (-0.8, -0.5),
        "ofx__ILS":       (-0.8, -1.5),
        "ibkr__ILS":      ( 0.5, -0.8),
        "ibkr__GBP":      ( 1.8, -1.5),
        "binance__ILS":   (-0.8, -2.5),
        "binance__USDT":  ( 0.5, -2.5),
        "bank_uk__GBP":   ( 3.2,  0.0),
    }

    node_list = list(G.nodes())
    node_colours = [node_attrs[n]["colour"] for n in node_list]
    node_labels  = {n: node_attrs[n]["label"] for n in node_list}
    edge_colours = [edge_attrs.get((u, v), {}).get("colour", "#95a5a6") for u, v in G.edges()]
    edge_widths  = [edge_attrs.get((u, v), {}).get("width", 1.0) for u, v in G.edges()]

    nx.draw_networkx_nodes(
        G, pos, ax=ax,
        node_color=node_colours,
        node_size=1800,
        alpha=0.92,
    )
    nx.draw_networkx_labels(
        G, pos, labels=node_labels, ax=ax,
        font_size=7, font_color="white", font_weight="bold",
    )
    nx.draw_networkx_edges(
        G, pos, ax=ax,
        edge_color=edge_colours,
        width=edge_widths,
        arrows=True,
        arrowsize=18,
        connectionstyle="arc3,rad=0.12",
        alpha=0.85,
    )

    # Edge cost labels on available edges
    edge_cost_labels = {}
    for (u, v), attrs in edge_attrs.items():
        if attrs["available"] and attrs["cost_ils"] is not None:
            edge_cost_labels[(u, v)] = f"{attrs['cost_pct']:.1f}%\n({attrs['cost_ils']:.0f} ILS)"

    nx.draw_networkx_edge_labels(
        G, pos, edge_labels=edge_cost_labels, ax=ax,
        font_size=6, font_color="#f1c40f",
        bbox=dict(boxstyle="round,pad=0.2", fc="#0f3460", ec="none", alpha=0.7),
    )

    # Title and annotations
    mid_rate = graph["_meta"]["mid_market_rates"]["ILS/GBP"]
    mid_gbp = round(send_ils * mid_rate, 2)
    title = f"RemitRadar — ILS → GBP Transfer Graph\n{send_ils:,.0f} ILS  (mid-market: £{mid_gbp:,.2f})"
    ax.set_title(title, color="white", fontsize=13, fontweight="bold", pad=15)
    ax.axis("off")

    # Legend
    legend_items = [
        mpatches.Patch(color=NODE_COLOURS["source"],      label="Source bank"),
        mpatches.Patch(color=NODE_COLOURS["destination"], label="Destination bank"),
        mpatches.Patch(color=NODE_COLOURS["intermediary"],label="Intermediary"),
        mpatches.Patch(color=EDGE_COLOURS["optimal"],     label="Optimal path"),
        mpatches.Patch(color=EDGE_COLOURS["default"],     label="Available edge"),
        mpatches.Patch(color=EDGE_COLOURS["disabled"],    label="Unavailable (min not met)"),
    ]
    ax.legend(handles=legend_items, loc="lower left", fontsize=8,
              facecolor="#0f3460", edgecolor="none", labelcolor="white")

    # Best path annotation box
    if results:
        best = results[0]
        path_str = " → ".join(_node_short(n) for n in best["path_nodes"])
        path_str = textwrap.fill(path_str, width=60)
        annotation = (
            f"Best path (by cost):\n{path_str}\n\n"
            f"You receive: £{best['gbp_received']:,.2f}\n"
            f"Total cost:  {best['cost_ils']:,.1f} ILS ({best['cost_pct']:.2f}%)\n"
            f"Delivery:    {best['delivery_hours']:.0f}h"
        )
        ax.text(
            0.72, 0.97, annotation,
            transform=ax.transAxes,
            fontsize=8, verticalalignment="top",
            bbox=dict(boxstyle="round,pad=0.6", fc="#0f3460", ec="#f39c12", alpha=0.92),
            color="white",
        )

    plt.tight_layout()
    if save_path:
        plt.savefig(save_path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
        print(f"Graph saved to {save_path}")
    else:
        plt.show()


def main():
    parser = argparse.ArgumentParser(description="RemitRadar — graph visualizer")
    parser.add_argument("amount", nargs="?", type=float, default=5000,
                        help="Send amount in ILS (default: 5000)")
    parser.add_argument("--save", metavar="PATH", help="Save graph to file instead of showing")
    parser.add_argument("--optimize", choices=["cost", "speed"], default="cost")
    parser.add_argument("--data", default=str(DATA_FILE))
    args = parser.parse_args()

    graph = load_graph(Path(args.data))
    send_ils = args.amount

    G, node_attrs, edge_attrs = build_nx_graph(graph, send_ils)
    results = dijkstra(graph, "bank_il__ILS", "bank_uk__GBP", send_ils, optimize=args.optimize)
    highlight_optimal_path(edge_attrs, results)
    draw_graph(G, graph, node_attrs, edge_attrs, send_ils, results, save_path=args.save)


if __name__ == "__main__":
    main()
