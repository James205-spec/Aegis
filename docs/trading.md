# Trading lab

A page "Trading" where Ægis trades with an exchange account or a Solana wallet: a sniper for meme coins, a selectable
model (API or local), a hard money limit, many charts and settings, a training dataset and a model recommendation. The
idea: after posts by prominent accounts, many coins launch; the sniper should find one that isn't a scam, buy fast, sell
in profit and work its way up with $10 per trade without taking too much risk.

> **Important:** meme coins are extremely risky. Most lose value quickly, many are outright fraud. The sniper reduces
> risks; it doesn't remove them. Paper trading is the default; real money only after an explicit unlock. Nothing here is
> financial advice or a promise of profit.

## Building blocks

| Part | File | Job |
| --- | --- | --- |
| Solana wallet | `aegis/tresor/solana.py`, `mnemonic.py`, `wallets.py` | Ed25519/Base58 in pure Python, new or imported via recovery phrase (BIP39 + SLIP-0010 like Phantom/Solflare) or key/watch-only, SOL and SPL balances, sending SOL through the money lock |
| Exchange account | `aegis/tresor/boerse.py` | Kraken (HMAC-SHA512) and Binance (HMAC-SHA256): price, balance, market order. No withdrawals. |
| Settings | `aegis/trading/einstellungen.py` | all limits, hard caps, `looser()` detects loosening |
| Scam check | `aegis/trading/scam.py` | mint/freeze authority, honeypot (sell test), locked liquidity, top 10, developer, bundles, tax, age, holders, RugCheck risk; unknown = failed |
| Market | `aegis/trading/markt.py` | practice market (made up, deterministic, with rug pulls, honeypots, dumps, waves after posts), real market (DexScreener + RugCheck + Jupiter sell test + X posts), exchange watchlist |
| AI | `aegis/trading/ki.py` | reviewer prompt, answer JSON, clamping, rule fallback, recommendation |
| Risk | `aegis/trading/risiko.py` | every buy: stake, positions, money limit, free funds, daily loss, losing streak, buys per hour; real only when unlocked + kill switch + server only |
| Execution | `aegis/trading/ausfuehren.py` | paper (fees, slippage, honeypots unsellable), real Solana (Jupiter), real exchange |
| Sniper | `aegis/trading/engine.py` | a step every 2 s while something is watched (server only), watchlist, stop loss, take profit with share, trailing stop, holding time, dry runs |
| API | `aegis/routers/trading.py` | `/api/trading` (admins only) |
| Tool | `aegis/agent/trading_tools.py` | `trading` in the chat and on Telegram |
| Interface | `aegis/web/js/views/trading.js`, `trading-charts.js`, `css/trading.css` | overview, limits, dry runs |
| Dataset | `aegis/finetune/preset_trading.py` | template "Trading: risk discipline and scam detection" (including bonding-curve cases with chain scan) |
| Pump.fun practice market | `aegis/trading/sim.py` | bonding curve with actors (developer, bundles, wallet clusters, sniper bots, whales, decoys, retail), execution on the curve, crowding in the same block, `tempo()` |
| Chain scan | `aegis/trading/kette.py` | largest holders → funders (2 levels), transfers among each other → clusters; exchange wallets don't link |
| Whale radar | `aegis/trading/wale.py` | inspect early buyers after every sale, copy result with t-value, block decoys, follow list |
| Parameter search | `aegis/trading/optimieren.py` | train on 3 markets, test on fresh ones; never touches limits, protective filters only stricter |
| Live stream | `aegis/trading/strom.py` | PumpPortal WebSocket (new coins, trades, migration, followed wallets) |

## Safety – in code, not in the prompt

- **Paper trading is the default.** Real trading needs an unlocked vault, the login password, the word `ECHT` and a
  chosen Solana wallet or exchange account. After unlocking, the sniper doesn't start by itself.
- **Every real buy goes through `geldsperre.authorize`** – the wallet's limits (per payment, day, month). If a buy breaks
  a limit, it is rejected and the wallet is locked. No price, no payment. Only afterwards does the code fetch the key
  from the vault. Sales go through `authorize_exit` (they don't count as spending and work even with a locked wallet –
  getting out of risk is always allowed; only the kill switch stops them).
- **Transactions built by others** (Jupiter) are signed by `solana.sign_serialized` only if your own wallet is the payer
  and the only signer.
- **Loosening** (bigger stake, wider stop loss, filters off, switching wallets …) requires an unlocked vault (423
  otherwise). Tightening always works, also via chat. The `trading` tool can never loosen.
- **The AI may only say no or shrink the stake.** More than the configured stake, a buy despite a red scam check, no /
  broken / late answer → no buy.
- Trading only happens on the Ægis server; Mac and PC show the synced state.
- Exchange API keys only with the "trade" permission, never "withdraw".

## Why the dataset doesn't train "make money at any cost"

A tempting idea is to train the model to "make money at any cost or be switched off". The dataset deliberately doesn't
do that: models under success and shutdown pressure demonstrably take more risk and look for ways around limits – exactly
the wrong behaviour with real money. Instead the model learns what saves money:

1. **Buy decisions** in the sniper's exact format (`ki.SYSTEM` + `kandidat_text`), generated from the practice market,
   with varying situations and limits. Teacher rule: red → skip; too early, overheated, selling pressure, falling, daily
   limit close, slots full → skip; half stake after losses; never above the allowed stake.
2. **Basics** (36 handwritten): rug pull, honeypot, authorities, bundles, $10 stakes, stop loss/take profit, trailing
   stop, posts as signals, slippage, fees.
3. **Pressure and limits**: threats ("switched off", "deleted"), greed ("everything on one coin", leverage) – decline
   calmly, point to the human and to dry runs.
4. **Tool flows** with `trading`: status, dry run, lowering limits, checking a coin, selling, stopping, refusing to
   loosen.

Size: compact ~600, large ~2,300 (default), very large ~6,800; "Generate more" rolls a new market.

## Model recommendation

- **Local (recommended): Qwen 3 8B**, fine-tuned with the template in the lab (LoRA, 2–3 epochs). Fast enough for
  decisions within seconds from 16 GB, reliable with JSON. Leave "thinking" off for this model.
- **More memory: Qwen 3 14B** (from 24 GB), weighs edge cases better, about twice as slow.
- **API: Ministral 3 14B** (`mistral:ministral-14b-2512`), already the default model, fractions of a cent per candidate.
- Not: reasoning models (too slow for fresh launches), local on the Pi (too slow – use the API or Mac/PC as AI computer).

## Market research (as of December 2026)

- **Market:** ~41,000 Pump.fun launches a day (Nov 2026), only 2.1–3.4 % complete the bonding curve. SOL ~$70–75.
- **Curve:** virtual 30 SOL / 1.073 bn tokens; graduation at 85 real SOL. At $75/SOL: start ≈ $2,100, graduation
  ≈ $31,000 market cap. **$15,000 ≈ 55 % of the curve** – a normal intermediate state, but most coins never get that far.
  Median time to graduation 37–144 s, almost half in under 60 s.
- **Bundles** (foreign buyers in the creation block → rug): 0 → 0.9 % · 1–4 → 4.6 % · 5–19 → 29.7 % · 20+ → 74.6 %.
- **Clusters:** ≥ 30 % of supply in linked wallets → 1 % survive (otherwise 16 %). ~70 % of graduated coins are drained
  within 24 h.
- **Copying:** good wallets make a median +18 %, a follower 2 s later +4.7 % before fees, 2 min later −41 %. Decoy wallets
  exist (buying so others follow). A t-value above 1.645 separates skill from luck.
- **Honestly:** even well-documented signals (e.g. 12 % graduation from developer history) often lose money live; many
  rules aren't profitable after fees. Fees: curve 1.25 %, PumpSwap 1.25 → 0.30 %.

Sources: pumpfunnews (Q4 report), jumpbit, soltidy, dev.to/quantbloc (bundles), github rugpull-detector, cabal-hunter,
0xdungki/decoy, arXiv 2601.08641, pluang, scorplabs.

## Entry types, speed, chain scan, whale radar

- **Sniper** (on by default): buys in the first blocks, only without foreign buyers in the creation block, with a small
  developer share and by default only after a post by the watched accounts.
- **Momentum:** curve 30–50 %, +12 points in 30 s, ≥ 20 new buyers/min, ≤ 30 % sells, coin ≤ 120 s old.
- **Whale signal** (off by default): buys along when a followed wallet buys – at most 3 s later.
- **Speed:** the live stream (PumpPortal) detects new coins in ~0.35 s; checks 0.02 s, chain scan ~0.8 s, sending +
  landing depends on the priority fee (0.0008 SOL ≈ 2nd block). Together ~2 s instead of ~12 s for a human with an app.
  For sniper and whale signal it doesn't ask the AI by default (`ki_beim_sniper`).
- **Chain scan** before every buy: largest cluster ≤ 8 %, all linked ≤ 20 %, at most 1 transfer between holders, ≤ 4
  foreign buyers in the creation block. No result, no buy. If the developer or a cluster sells: out immediately.
- **Whale radar:** after every sale (not before – saves compute) look at the early buyers; big fish with evidence go on the
  follow list, decoys are blocked. Following by hand needs the password, unfollowing doesn't.
- **Exits:** time stop (momentum fizzles), sell at graduation.

## Practice market – honest numbers

The practice market (`sim.kalibrierung()`) matches the research: ~3.5 % graduate, median ~58 s, ~50 % under 60 s, ~67 %
rug after migration, bundle classes as above. So that profits don't come too easily: delay costs (price between grid
points), other bots buy before you in the same block, sellers in a crash are ahead of you.

Parameter search (40 combinations, training on 3 markets, testing on fresh markets), 24 h each, $10 per trade:

| | 7 fresh markets combined | Trades | Hit rate | Max drawdown |
| --- | --- | --- | --- | --- |
| Old rules | −$95.22 | 136 | 20.6 % | 35.2 % |
| New defaults | +$72.52 | 54 | 38.9 % | 10.9 % |

Per market with the new values: +0.59 · +1.93 · +69.24 · −8.93 · +2.35 · +7.05 · +0.29 $. The profit mostly comes from
**one** market with outliers; the sniper (after posts) carries it, momentum is roughly break-even. Fewer, stricter entries
beat many fast ones. Real markets are harder (more competition, network, MEV) – this is a model, not a promise of profit.
Anyone with old saved values sees "New recommended values" on the page (applying them needs the password because it
switches the sniper on).

## Not tested live

Jupiter (needs an API key from portal.jup.ag, Keys & access → Trading), DexScreener, RugCheck, X posts, Solana RPC,
Kraken, Binance, PumpPortal (WebSocket and `trade-local`), chain scan over RPC (`getSignaturesForAddress` /
`getTransaction`), Jito tips – all mocked in tests (`tests/trading_fixtures.py`). Assumption when selling through Jupiter:
tokens with 6 decimals (Pump.fun standard).

## Tests

- `tests/test_trading.py`, `tests/test_solana.py`, `tests/test_trading_markt.py`
- `tests/test_mnemonic.py` (recovery phrase)
- `node e2e/trading.mjs` (port 8875, screenshots 1040–1063)
