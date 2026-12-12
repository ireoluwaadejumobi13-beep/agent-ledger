# Agent Ledger — Solana token due-diligence agent

An AI agent that writes token due-diligence memos it can be audited on:
**every figure cites the endpoint and timestamp it came from, and
anything an endpoint did not return is written `missing` — never
estimated, never invented.** A built-in claim ledger then audits the
memo's own claims and flags anything unsourced or conflicting between
sources.

Built 11 Dec 2026 during the CoinGecko Long Tail Hackathon window
(1–15 Dec 2026), AI Agents track. Python 3.10+ standard library only —
no dependencies to install.

## Quickstart

Offline demo (no key, no network — runs on a clearly labelled sample
fixture with invented figures):

```bash
python3 due_diligence.py --offline
```

Live memo for a Solana mint (CoinGecko data needs an API key; the
Solana RPC half works without one):

```bash
export COINGECKO_API_KEY="your-key"          # never commit this
python3 due_diligence.py <MINT_ADDRESS>
python3 due_diligence.py --ticker SOL        # resolve mint via CoinGecko search
python3 due_diligence.py <MINT_ADDRESS> --output memo.md
```

Demo/free CoinGecko keys: `export COINGECKO_API_KEY_TYPE=demo`
(switches host to `api.coingecko.com` and header to
`x-cg-demo-api-key`; default `pro` uses `pro-api.coingecko.com` with
`x-cg-pro-api-key`, e.g. the hackathon Analyst key).
Custom RPC: `--rpc-url <url>` or `SOLANA_RPC_URL`.

Tests (offline):

```bash
python3 tests/test_agent_ledger.py
python3 tests/test_due_diligence.py
```

The claim-ledger core also runs standalone on any agent's claims:

```bash
python3 agent_ledger.py examples/token_claims.json
```

## How it works

```
mint address (or --ticker)
   │
   ├─ CoinGecko API ── GET /onchain/networks/solana/tokens/{mint}
   │                    price, market cap, FDV, total reserve
   │                    (liquidity), 24h volume, normalised supply
   │                    (ticker mode: GET /search, then /coins/{id}
   │                    platforms.solana to resolve the mint)
   │
   └─ Solana mainnet RPC (read-only, public endpoint)
                        getAccountInfo(jsonParsed) on the mint:
                        mint authority, freeze authority, raw supply,
                        decimals, initialised; plus getSlot
   │
   ▼
Markdown memo: figure → endpoint + fetch timestamp, or "missing"
   + deterministic risk flags (active mint/freeze authority,
     low reported liquidity, unreadable mint account, ...)
   + Agent Ledger audit: every figure re-checked as a claim;
     gaps flag UNSOURCED, cross-source disagreement (e.g. decimals)
     flags CONFLICT
```

- `due_diligence.py` — CLI, fetching, memo rendering.
- `agent_ledger.py` — the claim-attribution core (built 11 Dec 2026):
  attributes each claim to its source; flags unsourced,
  low-confidence and conflicting claims.
- `fixtures/sample_solana_token.json` — sample data for the offline
  demo/tests. **Invented figures, not a real token**, labelled as
  such in the fixture and in every memo it produces.

Read-only throughout: no wallet, no signing, no transactions. The API
key is read from the environment, sent only as a request header, and
never printed or written to disk (`.gitignore` covers `.env`/keys).

## How CoinGecko API is used

CoinGecko data is the market-data core of every memo. Ticker mode
resolves a symbol to a Solana mint via `GET /search` then
`GET /coins/{id}` (`platforms.solana`); the memo's price, market cap,
FDV, total reserve (liquidity), 24h volume and normalised supply come
from `GET /onchain/networks/solana/tokens/{mint}`. Every figure is
attributed in the memo to that endpoint with its fetch timestamp.
Verified live on the hackathon Analyst plan, 11 Dec 2026.

## Solana integration

The mint account is read directly from Solana mainnet RPC
(read-only `getAccountInfo` jsonParsed + `getSlot`): mint authority,
freeze authority, raw supply, decimals, initialised status. CoinGecko
decimals are cross-checked against on-chain decimals; disagreement
flags as a CONFLICT in the ledger audit. No wallet connection, no
signing, no transactions.

## Honest limitations

- Market figures are only as good as CoinGecko's onchain indexing for
  that mint; a token CoinGecko has not indexed returns `missing`, and
  the memo says so instead of filling the gap.
- Risk flags are simple heuristics (authority still active, reserve
  under a $10,000 threshold). They are prompts to investigate, not a
  safety verdict — a token can pass every check here and still be a
  rug, and vice versa.
- Holder distribution, LP lock/burn status, metadata mutability and
  transaction history are not checked yet.
- Public Solana RPC endpoints rate-limit; heavy use needs a dedicated
  RPC URL via `--rpc-url`.
- Ticker resolution prefers exact symbol matches (then market-cap
  rank) and tries the wrapped form for native coins, so SOL resolves
  to Wrapped SOL rather than a name-alike; still confirm the resolved
  mint printed to stderr is the token you meant.
- Not financial advice.

## Licence

MIT — see `LICENSE`.
