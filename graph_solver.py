"""
graph_solver.py — RemitRadar path optimizer.

Loads the FX transfer graph from data/fx_graph_ils_gbp.json and uses
a modified Dijkstra's algorithm to find the cheapest (or fastest) path
from a source node to a destination node for a given send amount.

Cost formula per edge:
    cost_ils = fee_fixed_ils
             + send_amount_ils * fee_pct
             + send_amount_ils * fx_spread_pct

For tiered edges, the applicable tier is selected based on send_amount_ils.

Usage:
    python graph_solver.py 5000
    python graph_solver.py 5000 --optimize speed
    python graph_solver.py 5000 --from bank_il__ILS --to bank_uk__GBP
    python graph_solver.py --all-scenarios
"""

import json
import heapq
import argparse
from pathlib import Path
from typing import Optional

try:
    from rich.console import Console
    from rich.table import Table
    from rich import box
    console = Console()
    HAS_RICH = True
except ImportError:
    HAS_RICH = False
    class _FallbackConsole:
        def print(self, *args, **kwargs):
            text = args[0] if args else ""
            import re
            print(re.sub(r"\[/?[^\]]+\]", "", str(text)))
        def rule(self, title=""):
            print(f"\n{'─' * 60}")
            print(f"  {title}")
            print(f"{'─' * 60}")
    console = _FallbackConsole()


DATA_FILE = Path(__file__).parent / "data" / "fx_graph_ils_gbp.json"


def load_graph(path: Path = DATA_FILE) -> dict:
    with open(path) as f:
        return json.load(f)


def compute_edge_cost(edge: dict, send_ils: float) -> Optional[float]:
    """
    Return the total cost of traversing this edge in ILS.
    Returns None if the send amount is below the edge minimum.
    """
    min_amt = edge.get("min_amount_ils", 0) or 0
    if send_ils < min_amt:
        return None  # edge unavailable at this amount

    fee = edge["fee"]
    fee_type = fee.get("type", "none")

    if fee_type == "none":
        return 0.0

    elif fee_type in ("fixed", "fixed_plus_spread", "spread_only"):
        fixed = fee.get("total_fixed_ils") or fee.get("fixed_ils", 0)
        spread = fee.get("fx_spread_pct", 0.0)
        pct = fee.get("fee_pct", 0.0)
        return fixed + send_ils * pct + send_ils * spread

    elif fee_type == "percentage_only":
        spread = fee.get("fx_spread_pct", 0.0)
        pct = fee.get("fee_pct", 0.0)
        return send_ils * (pct + spread)

    elif fee_type == "fixed_plus_percentage":
        fixed = fee.get("fixed_ils", 0)
        spread = fee.get("fx_spread_pct", 0.0)
        pct = fee.get("fee_pct", 0.0)
        return fixed + send_ils * (pct + spread)

    elif fee_type == "tiered":
        tiers = fee.get("tiers", [])
        model = fee.get("tiered_model", "bracket")

        if model == "flat":
            # Whole amount is priced at whichever tier threshold is matched.
            for tier in tiers:
                cap = tier.get("up_to_ils")
                if cap is None or send_ils <= cap:
                    fixed = tier.get("fixed_ils", 0)
                    pct = tier.get("fee_pct", 0.0)
                    spread = tier.get("fx_spread_pct", 0.0)
                    return fixed + send_ils * (pct + spread)
            last = tiers[-1] if tiers else {}
            return send_ils * (last.get("fee_pct", 0) + last.get("fx_spread_pct", 0))
        else:
            # "bracket" model: each tier's rate applies only to the amount in its
            # bracket (like income tax bands or Revolut's free-then-0.5% structure).
            total_cost = 0.0
            prev_cap = 0.0
            for tier in tiers:
                cap = tier.get("up_to_ils")
                pct = tier.get("fee_pct", 0.0)
                spread = tier.get("fx_spread_pct", 0.0)
                fixed = tier.get("fixed_ils", 0)
                if cap is None:
                    # Last / open-ended tier — applies to remainder
                    bracket_amt = max(0.0, send_ils - prev_cap)
                    total_cost += fixed + bracket_amt * (pct + spread)
                    break
                elif send_ils <= cap:
                    bracket_amt = send_ils - prev_cap
                    total_cost += fixed + bracket_amt * (pct + spread)
                    break
                else:
                    bracket_amt = cap - prev_cap
                    total_cost += fixed + bracket_amt * (pct + spread)
                    prev_cap = cap
            return total_cost

    return 0.0


def compute_edge_delivery(edge: dict) -> float:
    """Return delivery time in hours for this edge."""
    return edge.get("delivery_hours", 0.0)


def dijkstra(
    graph: dict,
    source: str,
    target: str,
    send_ils: float,
    optimize: str = "cost",
) -> list[dict]:
    """
    Find the top-5 cheapest (or fastest) paths from source to target.

    Returns a list of result dicts, sorted best-first.
    Each result: {cost_ils, cost_pct, delivery_hours, path_nodes, path_edges, gbp_received}
    """
    # Build adjacency: node_id → [(neighbour_id, edge)]
    adj: dict[str, list] = {n["id"]: [] for n in graph["nodes"]}
    for edge in graph["edges"]:
        frm = edge["from"]
        to = edge["to"]
        if frm in adj:
            adj[frm].append((to, edge))

    # Heap: (cost_or_time, path_nodes, path_edges)
    heap = [(0.0, [source], [])]
    # Allow revisiting nodes across multiple paths; cap explored paths
    results = []
    visited_paths = set()

    while heap and len(results) < 10:
        weight, path_nodes, path_edges = heapq.heappop(heap)
        current = path_nodes[-1]

        if current == target:
            key = tuple(path_nodes)
            if key not in visited_paths:
                visited_paths.add(key)
                # Compute GBP received
                gbp = _compute_gbp_received(graph, path_edges, send_ils)
                cost_ils = _compute_total_cost(graph, path_edges, send_ils)
                hours = sum(e.get("delivery_hours", 0) for e in path_edges)
                results.append({
                    "cost_ils": round(cost_ils, 2),
                    "cost_pct": round(cost_ils / send_ils * 100, 3),
                    "delivery_hours": hours,
                    "path_nodes": path_nodes,
                    "path_edges": [e["id"] for e in path_edges],
                    "path_labels": [e.get("label", e["id"]) for e in path_edges],
                    "gbp_received": round(gbp, 2) if gbp else None,
                })
            continue

        # Avoid cycles
        if len(path_nodes) > 8:
            continue

        for neighbour, edge in adj.get(current, []):
            # Skip if already in path (no cycles)
            if neighbour in path_nodes:
                continue

            cost = compute_edge_cost(edge, send_ils)
            if cost is None:
                continue  # edge unavailable at this amount

            if optimize == "cost":
                new_weight = weight + cost
            else:  # speed
                new_weight = weight + edge.get("delivery_hours", 0)

            heapq.heappush(heap, (new_weight, path_nodes + [neighbour], path_edges + [edge]))

    results.sort(key=lambda r: r["cost_ils"] if optimize == "cost" else r["delivery_hours"])
    return results[:5]


def _compute_total_cost(graph: dict, path_edges: list, send_ils: float) -> float:
    return sum(compute_edge_cost(e, send_ils) or 0 for e in path_edges)


def _compute_gbp_received(graph: dict, path_edges: list, send_ils: float) -> Optional[float]:
    """
    Walk the path edges and apply exchange rates to compute how much GBP arrives.
    Tracks the running balance as it converts through currencies.
    """
    balance = send_ils
    for edge in path_edges:
        fee_cost = compute_edge_cost(edge, send_ils) or 0
        # Deduct fee from balance in the source currency of this edge
        balance -= fee_cost
        rate = edge.get("offered_rate", 1.0)
        balance = balance * rate
    return balance


def node_label(graph: dict, node_id: str) -> str:
    for n in graph["nodes"]:
        if n["id"] == node_id:
            return n.get("label", node_id) or f"{n['platform']} ({n['currency']})"
    return node_id


def print_results(graph: dict, results: list[dict], send_ils: float, optimize: str):
    mid_rate = graph["_meta"]["mid_market_rates"]["ILS/GBP"]
    mid_gbp = round(send_ils * mid_rate, 2)
    console.rule(f"[bold cyan]Best paths for {send_ils:,.0f} ILS → GBP  (mid-market: £{mid_gbp:,.2f})")

    if not results:
        console.print("[red]No paths found for this amount.[/red]")
        return

    if HAS_RICH:
        table = Table(box=box.ROUNDED, show_lines=True)
        table.add_column("Rank", justify="center", style="bold")
        table.add_column("Path", style="cyan")
        table.add_column("You receive", justify="right", style="green bold")
        table.add_column("Cost (ILS)", justify="right", style="yellow")
        table.add_column("Cost %", justify="right")
        table.add_column("Time", justify="right", style="dim")

        for i, r in enumerate(results, 1):
            path_str = " → ".join(
                f"{graph['_meta']['mid_market_rates'] and _node_short(nid)}"
                for nid in r["path_nodes"]
            )
            hours = r["delivery_hours"]
            time_str = (
                "instant" if hours < 0.5
                else f"{hours:.0f}h" if hours < 24
                else f"{hours/24:.1f} days"
            )
            savings = round(mid_gbp - (r["gbp_received"] or 0), 2)
            gbp_str = f"£{r['gbp_received']:,.2f}" if r["gbp_received"] else "N/A"
            savings_str = f"  (-£{savings:,.2f} vs mid)" if savings > 0 else ""

            table.add_row(
                f"#{i}" + (" ★" if i == 1 else ""),
                "\n".join(_path_to_lines(r["path_nodes"])),
                gbp_str + savings_str,
                f"{r['cost_ils']:,.1f}",
                f"{r['cost_pct']:.2f}%",
                time_str,
            )
        console.print(table)
    else:
        for i, r in enumerate(results, 1):
            path_str = " → ".join(_node_short(nid) for nid in r["path_nodes"])
            print(f"\n#{i}: {path_str}")
            print(f"   Receive: £{r['gbp_received']:,.2f}  |  Cost: {r['cost_ils']:,.1f} ILS ({r['cost_pct']:.2f}%)  |  Time: {r['delivery_hours']:.0f}h")


def _node_short(node_id: str) -> str:
    parts = node_id.split("__")
    if len(parts) == 2:
        return f"{parts[0].replace('_', ' ').title()} ({parts[1]})"
    return node_id


def _path_to_lines(path_nodes: list) -> list[str]:
    return [_node_short(n) for n in path_nodes]


def print_all_scenarios(graph: dict):
    console.rule("[bold]All pre-computed scenarios from sample data")
    for scenario in graph.get("scenarios", []):
        send = scenario["send_ils"]
        label = scenario["label"]
        insight = scenario["insight"]
        console.print(f"\n[bold yellow]{label}[/bold yellow]")
        console.print(f"[dim]{insight}[/dim]\n")

        if HAS_RICH:
            table = Table(box=box.SIMPLE, show_header=True)
            table.add_column("Rank", justify="center")
            table.add_column("Path")
            table.add_column("£ Received", justify="right", style="green")
            table.add_column("Cost ILS", justify="right", style="yellow")
            table.add_column("Cost %", justify="right")

            for r in scenario["results"]:
                if r.get("error"):
                    table.add_row("—", r["path"], "[red]N/A[/red]", "[red]" + r["error"] + "[/red]", "")
                    continue
                star = " ★" if r.get("optimal") else ""
                table.add_row(
                    f"{r.get('rank', '—')}{star}",
                    r["path"].replace("path_", "").replace("_", " ").title(),
                    f"£{r['gbp_received']:,.2f}",
                    f"{r['total_cost_ils']:,.1f}",
                    f"{r['total_cost_pct']:.2f}%",
                )
            console.print(table)
        else:
            for r in scenario["results"]:
                if r.get("error"):
                    print(f"  — {r['path']}: {r['error']}")
                else:
                    star = " ★" if r.get("optimal") else ""
                    print(f"  #{r.get('rank','?')}{star} {r['path']}: £{r['gbp_received']:,.2f} | {r['total_cost_pct']:.2f}%")


def main():
    parser = argparse.ArgumentParser(description="RemitRadar — FX path optimizer")
    parser.add_argument("amount", nargs="?", type=float, help="Amount in ILS to send")
    parser.add_argument("--from", dest="src", default="bank_il__ILS", help="Source node ID")
    parser.add_argument("--to", dest="dst", default="bank_uk__GBP", help="Destination node ID")
    parser.add_argument("--optimize", choices=["cost", "speed"], default="cost",
                        help="Optimize for cost (default) or speed")
    parser.add_argument("--all-scenarios", action="store_true",
                        help="Print all pre-computed scenarios from the sample data")
    parser.add_argument("--data", default=str(DATA_FILE), help="Path to graph JSON file")
    args = parser.parse_args()

    graph = load_graph(Path(args.data))

    if args.all_scenarios:
        print_all_scenarios(graph)
        return

    if args.amount is None:
        parser.error("Please provide an amount in ILS (e.g. python graph_solver.py 5000)")

    console.print(f"\n[bold]RemitRadar[/bold] — optimizing for [cyan]{args.optimize}[/cyan]")
    console.print(f"Routing [bold]{args.amount:,.0f} ILS[/bold] from [cyan]{args.src}[/cyan] → [cyan]{args.dst}[/cyan]\n")

    results = dijkstra(graph, args.src, args.dst, args.amount, optimize=args.optimize)
    print_results(graph, results, args.amount, args.optimize)

    if results:
        best = results[0]
        console.print(f"\n[bold green]Best path:[/bold green] {' → '.join(_node_short(n) for n in best['path_nodes'])}")
        console.print(f"[green]You receive: £{best['gbp_received']:,.2f}  |  Cost: {best['cost_ils']:,.1f} ILS ({best['cost_pct']:.2f}%)[/green]\n")


if __name__ == "__main__":
    main()
