/* RemitRadar frontend — app.js */

const API = window.location.origin;   // same origin as Flask serves
let currentOptimize = "cost";

/* ── Utilities ──────────────────────────────────────────────── */
const $ = (id) => document.getElementById(id);
const fmt = (n) => new Intl.NumberFormat("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(n);
const fmtILS = (n) => new Intl.NumberFormat("en-IL", { minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(n);

function fmtFeeType(type) {
  const map = {
    none: ["free", "Free"],
    fixed: ["fixed", "Fixed"],
    fixed_plus_spread: ["fixed", "Fixed"],
    spread_only: ["pct", "Spread"],
    percentage_only: ["pct", "%"],
    fixed_plus_percentage: ["mixed", "Fixed+%"],
    tiered: ["tiered", "Tiered"],
  };
  return map[type] || ["mixed", type];
}

function providerIcon(platform) {
  const icons = {
    "Wise": "🟢",
    "Revolut": "🔵",
    "XE Money Transfer": "🟡",
    "OFX": "🟠",
    "Interactive Brokers": "⚪",
    "Binance": "🟡",
    "Israeli Bank": "🏦",
    "UK Bank": "🏦",
  };
  return icons[platform] || "🔷";
}

function nodeTypeClass(type) {
  return { source: "source", destination: "dest", intermediary: "inter" }[type] || "inter";
}

/* ── Main search ─────────────────────────────────────────────── */
async function search() {
  const amount = parseFloat($("amountInput").value);
  if (!amount || amount < 50) {
    alert("Please enter an amount of at least ₪50");
    return;
  }

  // Show loading, hide results
  $("results").style.display = "none";
  $("savingsBanner").style.display = "none";
  $("midBar").style.display = "none";
  $("loadingState").style.display = "flex";

  try {
    const resp = await fetch(`${API}/api/routes?amount=${amount}&optimize=${currentOptimize}`);
    if (!resp.ok) throw new Error(`API error ${resp.status}`);
    const data = await resp.json();
    renderResults(data);
  } catch (err) {
    $("loadingState").style.display = "none";
    alert("Could not load routes. Is the API server running?\n\n" + err.message);
  }
}

/* ── Render results ──────────────────────────────────────────── */
function renderResults(data) {
  $("loadingState").style.display = "none";

  // Mid-market bar
  $("midBar").style.display = "flex";
  $("midRate").textContent = `1 ILS = £${data.mid_market_rate.toFixed(4)}`;
  $("midGbp").textContent = `£${fmt(data.mid_market_gbp)}`;

  // Results header
  $("resultsSub").textContent =
    `Sending ₪${fmtILS(data.amount_ils)} • optimising for ${data.optimize === "cost" ? "lowest cost" : "fastest delivery"}`;

  // Cards
  const grid = $("routeGrid");
  grid.innerHTML = "";
  data.routes.forEach((route) => {
    grid.appendChild(buildCard(route, data));
  });

  $("results").style.display = "block";

  // Savings banner
  if (data.routes.length >= 2) {
    const best = data.routes[0];
    const second = data.routes[data.routes.length - 1];
    if (best.gbp_received && second.gbp_received) {
      const saved = best.gbp_received - second.gbp_received;
      if (saved > 0.5) {
        $("savingsText").textContent =
          `Choosing the best route saves you £${fmt(saved)} compared to the ${ordinal(data.routes.length)} option shown.`;
        $("savingsBanner").style.display = "block";
      }
    }
  }
}

/* ── Build route card ────────────────────────────────────────── */
function buildCard(route, data) {
  const card = document.createElement("div");
  card.className = `route-card rank-${route.rank}`;

  // Derive a friendly name from the intermediary nodes
  const interNodes = route.path_nodes.filter(n => n.type === "intermediary");
  const routeName = interNodes.length
    ? interNodes.map(n => n.platform).filter((v, i, a) => a.indexOf(v) === i).join(" + ")
    : "Direct SWIFT";

  // Best badge
  let badgeHTML = "";
  if (route.rank === 1) {
    badgeHTML = currentOptimize === "cost"
      ? `<span class="best-badge rate">★ Best rate</span>`
      : `<span class="best-badge speed">⚡ Fastest</span>`;
  }

  // Stats
  const feePct = route.cost_pct.toFixed(2);
  const timeStr = route.delivery_str;

  // Path steps
  const stepsHTML = route.path_nodes.map((node, idx) => {
    const typeClass = nodeTypeClass(node.type);
    const icon = providerIcon(node.platform);
    const isLast = idx === route.path_nodes.length - 1;

    // Find edge from this node to next
    let edgeFeeHTML = "";
    if (!isLast) {
      const edge = route.edge_details.find(e => e.from === node.id);
      if (edge) {
        const [typeKey, typeLabel] = fmtFeeType(edge.fee_type);
        const hasCost = edge.cost_ils > 0;
        const feeStr = hasCost
          ? `₪${edge.cost_ils.toFixed(1)} (${edge.cost_pct.toFixed(2)}%)`
          : "Free";
        edgeFeeHTML = `
          <div class="step-fee ${hasCost ? "has-cost" : ""}">
            ${feeStr}
            <span class="fee-type-tag ${typeKey}">${typeLabel}</span>
          </div>`;
      }
    }

    return `
      <div class="path-step ${typeClass}">
        <div class="step-connector">
          <div class="step-dot"></div>
          <div class="step-line"></div>
        </div>
        <div class="step-info">
          <div class="step-name">${icon} ${node.platform}</div>
          <div class="step-currency">${node.currency}</div>
          ${edgeFeeHTML}
        </div>
      </div>`;
  }).join("");

  const vsMiddle = route.savings_vs_mid > 0
    ? `<span class="diff">−£${fmt(route.savings_vs_mid)} vs mid-market</span>`
    : "";

  card.innerHTML = `
    <div class="card-header">
      <div class="rank-badge">${route.rank === 1 ? "★" : "#" + route.rank}</div>
      <div class="card-header-text">
        <div class="card-title">${routeName}</div>
        <div class="card-subtitle">${route.path_nodes.length - 1} hop${route.path_nodes.length > 2 ? "s" : ""}</div>
      </div>
      ${badgeHTML}
    </div>

    <div class="receive-block">
      <div class="receive-label">You receive</div>
      <div class="receive-amount">£${fmt(route.gbp_received)}</div>
      <div class="receive-vs-mid">${vsMiddle}</div>
    </div>

    <div class="stats-row">
      <div class="stat-cell">
        <div class="stat-label">Total fees</div>
        <div class="stat-value fee">${feePct}%</div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">Delivery</div>
        <div class="stat-value time">${timeStr}</div>
      </div>
    </div>

    <div class="path-section">
      <div class="path-label">Route</div>
      <div class="path-steps">${stepsHTML}</div>
    </div>
  `;

  return card;
}

/* ── Scenarios strip ─────────────────────────────────────────── */
async function loadScenarios() {
  try {
    const resp = await fetch(`${API}/api/scenarios`);
    if (!resp.ok) return;
    const { scenarios } = await resp.json();
    renderScenarios(scenarios);
  } catch {
    // Silently fail — scenarios are optional
  }
}

function renderScenarios(scenarios) {
  const strip = $("crossoverStrip");
  if (!scenarios || !scenarios.length) {
    strip.innerHTML = `<p class="scenarios-sub" style="padding:1rem">No scenario data available.</p>`;
    return;
  }

  const headerHTML = `
    <div class="crossover-header">
      <div>Amount</div>
      <div>Best route</div>
      <div>You receive</div>
    </div>`;

  let prevWinner = null;
  const rowsHTML = scenarios.map((sc) => {
    const winner = sc.results.find(r => r.optimal);
    if (!winner) return "";

    const isCrossover = prevWinner && winner.path !== prevWinner;
    prevWinner = winner.path;

    const providerName = winner.path
      .replace("path_", "")
      .replace(/_/g, " ")
      .replace(/\b\w/g, c => c.toUpperCase());

    const gbpStr = winner.gbp_received ? `£${fmt(winner.gbp_received)}` : "N/A";
    const costStr = winner.total_cost_pct ? `${winner.total_cost_pct.toFixed(2)}% fee` : "";
    const crossTag = isCrossover ? `<span class="cr-crossover-tag">⚡ Crossover</span>` : "";

    return `
      <div class="crossover-row ${isCrossover ? "is-crossover" : ""}">
        <div class="cr-amount">
          ₪${fmtILS(sc.send_ils)}
          <small>≈ £${fmt(sc.approx_gbp_at_mid)}</small>
        </div>
        <div class="cr-winner">
          <div>
            <div class="cr-winner-name">${providerIcon(providerName)} ${providerName} ${crossTag}</div>
            <div class="cr-insight">${truncate(sc.insight, 80)}</div>
          </div>
        </div>
        <div class="cr-stat">
          <div class="receive">${gbpStr}</div>
          <div class="cost">${costStr}</div>
        </div>
      </div>`;
  }).join("");

  strip.innerHTML = headerHTML + rowsHTML;
}

/* ── Helpers ─────────────────────────────────────────────────── */
function setAmount(val) {
  $("amountInput").value = val;
  document.querySelectorAll(".pill-btn").forEach(b => {
    b.classList.toggle("active", parseInt(b.textContent.replace(/[^\d]/g, "")) === val);
  });
  search();
}

function setOptimize(opt, btn) {
  currentOptimize = opt;
  document.querySelectorAll(".toggle-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  if ($("results").style.display !== "none") search();
}

function ordinal(n) {
  const s = ["th","st","nd","rd"];
  const v = n % 100;
  return n + (s[(v-20)%10] || s[v] || s[0]);
}

function truncate(str, n) {
  return str && str.length > n ? str.slice(0, n) + "…" : str;
}

/* ── Init ────────────────────────────────────────────────────── */
document.addEventListener("DOMContentLoaded", () => {
  loadScenarios();
  search();   // auto-run with default 5,000 ILS
});

// Allow pressing Enter in the amount field
$("amountInput")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") search();
});
