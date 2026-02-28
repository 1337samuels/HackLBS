Im building an app called RemitRadar. Its going to be an app that tracks the best way to transfer money from a country to another. For example I discovered that the best way to transfer money from COP to GBP in the UK is if I transfer from my bancolombia account, to dollar app, then to wise in USD, then within Wise convert to GBP, send to revolut. Find all the possible combinations that could work for converting money and how could I aggregate the options into a website to recommend for the final user.

12:06 PM
Santiago, this is a great idea — and clearly born from real pain you've experienced with the COP→GBP corridor. Let me break this down systematically.

The Combinatorial Problem
Every cross-border remittance is really a chain of hops, where each hop is a conversion or transfer between platforms. Your example has 5 nodes:

Bancolombia → Dollar App (COP→USD) → Wise (USD→USD) → Wise internal (USD→GBP) → Revolut (GBP→GBP)

The total cost at each hop = FX spread + transfer fee + time cost. RemitRadar's job is to find the cheapest (or fastest, or best-rated) path through this graph.

All Possible Hop Categories
Here's how to think about the universe of combinations:

1. Source nodes (local bank/wallet in origin country)

Traditional banks (Bancolombia, Davivienda, BBVA Colombia, etc.)
Local e-wallets (Nequi, Daviplata, Rappipay)
Crypto on-ramps (Binance P2P in COP, Bitso)
2. Intermediate bridge platforms

USD-denominated fintechs: Dollar App, Global66, Remitly
Crypto stablecoins: USDT/USDC via Binance, Kraken
Multi-currency wallets: Wise, Payoneer, Mercury
3. FX conversion platforms

Wise (mid-market rate + small fee)
OFX, CurrencyFair, Atlantic Money
Interactive Brokers (near-interbank rates, great for large amounts)
Revolut (good rates within limits)
4. Destination nodes (receiving account in target country)

UK bank accounts (Monzo, Starling, Barclays)
Revolut, Wise local GBP account
Crypto off-ramps
The Graph Model
Think of it as a weighted directed graph:

Nodes = (Platform, Currency) pairs — e.g., (Wise, USD), (Revolut, GBP), (Binance, USDT)
Edges = a possible transfer or conversion between two nodes, weighted by total cost (fee + FX spread + speed penalty if desired)
Objective = find the shortest path from (Source, COP) to (Destination, GBP) using Dijkstra's or a similar algorithm
For your COP→GBP example, realistic paths include:

Path	Why it might win
Bancolombia → Dollar App → Wise → Revolut	Your discovery — cheap USD bridge
Bancolombia → Wise direct (COP→GBP)	Simplest, but Wise's COP spread is often bad
Nequi → Binance P2P (COP→USDT) → Binance convert (USDT→GBP) → UK bank	Crypto bridge, can beat traditional FX
Bancolombia → Global66 (COP→GBP) → UK bank	Single-hop fintech
Bancolombia → Interactive Brokers (COP→USD→GBP) → UK bank	Best for large amounts
Davivienda → Remitly → Revolut	Traditional remittance
How to Aggregate This Into a Product
Data layer — three approaches from scrappy to scalable:

Manual/crowdsourced (MVP for HackLBS): Users self-report their routes and costs. You curate a database of corridors. This is your fastest path to March 15.
API scraping: Wise, Remitly, CurrencyFair, and OFX all have public APIs or partner APIs that return real-time quotes. You query them programmatically, then compare. For platforms without APIs, you screen-scrape pricing pages.
Hybrid with crypto: For crypto bridges, pull rates from Binance/Kraken APIs (these are well-documented and free).
Algorithm layer:

Model the graph with nodes and edges as described above
Each edge stores: {fee_fixed, fee_percent, fx_spread_bps, transfer_time_hours, reliability_score}
User inputs: origin country, destination country, amount, urgency
Run a modified Dijkstra that minimizes total_cost = fee_fixed + (fee_percent × amount) + (fx_spread × amount) with optional time constraints
Return the top 3-5 paths ranked by cost, speed, or simplicity
Frontend:

User enters: "Send 5,000,000 COP to GBP"
App shows ranked routes like Google Flights shows itineraries — each "leg" of the transfer displayed visually
Affiliate links to each platform (this is your monetization — Wise, Revolut, etc. all have referral programs)
For the HackLBS MVP
I'd recommend scoping it to 3-5 corridors you know well (COP→GBP, COP→USD, MXN→USD, PHP→GBP, INR→GBP — high-diaspora routes), hardcode the graph edges from manual research, and build a clean React frontend that visualizes the path comparison. The demo writes itself because you can show a live example saving real money on your own transfers.
