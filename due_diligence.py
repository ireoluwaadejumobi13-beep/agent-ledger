#!/usr/bin/env python3
"""Solana token due-diligence agent, built on the Agent Ledger core.

Given a Solana mint address (or a ticker to resolve via CoinGecko
search), fetch:

  * CoinGecko onchain token data (price, liquidity, volume, supply)
    when COINGECKO_API_KEY is set, and
  * Solana mainnet RPC read-only mint-account data (mint/freeze
    authority, supply, decimals) via a public RPC endpoint,

then emit a Markdown memo in which every figure cites the endpoint
and fetch timestamp it came from. Anything an endpoint did not
return is written as "missing" — never estimated or invented.
The Agent Ledger core then audits the memo's own claims and flags
anything unsourced or conflicting between the two sources.

Read-only throughout: no wallet, no signing, no transactions.
No third-party dependencies (Python 3.10+ standard library only).

Built 2026-12-11 during the CoinGecko Long Tail Hackathon window.
"""
import argparse
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from agent_ledger import analyse

DEFAULT_RPC = "https://api.mainnet-beta.solana.com"
CG_PRO_BASE = "https://pro-api.coingecko.com/api/v3"
CG_DEMO_BASE = "https://api.coingecko.com/api/v3"
MISSING = "missing"
BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class FetchError(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_valid_mint(address):
    """A Solana mint address is base58 encoding exactly 32 bytes."""
    if not isinstance(address, str) or not 32 <= len(address) <= 44:
        return False
    n = 0
    for ch in address:
        idx = BASE58_ALPHABET.find(ch)
        if idx < 0:
            return False
        n = n * 58 + idx
    leading_ones = len(address) - len(address.lstrip("1"))
    return leading_ones + (n.bit_length() + 7) // 8 == 32


def http_json(url, headers=None, payload=None, timeout=20):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={
        "Accept": "application/json",
        "Content-Type": "application/json",
        **(headers or {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code} from {urllib.parse.urlparse(url).path}")
    except (urllib.error.URLError, OSError, http.client.HTTPException,
            json.JSONDecodeError) as e:
        raise FetchError(f"{type(e).__name__}: {e}")


# --- CoinGecko -------------------------------------------------------------

def coingecko_config(env):
    """Return (base_url, headers) or None when no API key is configured.

    COINGECKO_API_KEY_TYPE=pro (default, e.g. the hackathon Analyst key)
    uses pro-api.coingecko.com with x-cg-pro-api-key; =demo uses
    api.coingecko.com with x-cg-demo-api-key. The key itself is only
    ever sent as a header — never printed, logged or written to disk.
    """
    key = env.get("COINGECKO_API_KEY")
    if not key:
        return None
    if env.get("COINGECKO_API_KEY_TYPE", "pro").lower() == "demo":
        return CG_DEMO_BASE, {"x-cg-demo-api-key": key}
    return CG_PRO_BASE, {"x-cg-pro-api-key": key}


def parse_coingecko_token(payload):
    """Normalise a CoinGecko onchain token payload; absent -> None."""
    attrs = ((payload or {}).get("data") or {}).get("attributes") or {}
    volume = attrs.get("volume_usd") or {}
    return {
        "name": attrs.get("name"),
        "symbol": attrs.get("symbol"),
        "decimals": attrs.get("decimals"),
        "price_usd": attrs.get("price_usd"),
        "market_cap_usd": attrs.get("market_cap_usd"),
        "fdv_usd": attrs.get("fdv_usd"),
        "total_reserve_in_usd": attrs.get("total_reserve_in_usd"),
        "volume_usd_24h": volume.get("h24"),
        "normalized_total_supply": attrs.get("normalized_total_supply"),
        "coingecko_coin_id": attrs.get("coingecko_coin_id"),
    }


def fetch_coingecko_token(mint, env):
    cfg = coingecko_config(env)
    if cfg is None:
        raise FetchError("COINGECKO_API_KEY not set; CoinGecko data not fetched")
    base, headers = cfg
    path = f"/onchain/networks/solana/tokens/{mint}"
    return parse_coingecko_token(http_json(base + path, headers)), f"CoinGecko GET {path}"


def resolve_ticker(ticker, env):
    """Resolve a ticker/name to a Solana mint via CoinGecko search.

    Checks the top search hits for a Solana platform address and
    returns the first mint found, or None.
    """
    cfg = coingecko_config(env)
    if cfg is None:
        raise FetchError("ticker lookup needs COINGECKO_API_KEY")
    base, headers = cfg
    query = urllib.parse.urlencode({"query": ticker})
    hits = (http_json(f"{base}/search?{query}", headers).get("coins") or [])[:10]
    # Exact symbol matches first (search ranks name matches too, e.g.
    # "SOL" can surface Solstice/SLX ahead of Solana itself), then by
    # market-cap rank so the canonical token wins over clones.
    hits.sort(key=lambda h: (
        (h.get("symbol") or "").lower() != ticker.lower(),
        h.get("market_cap_rank") or 10 ** 9))
    exact = [h for h in hits
             if (h.get("symbol") or "").lower() == ticker.lower()]
    # If the ticker matches a coin exactly, never fall through to a
    # different symbol (SOL must not resolve to Solstice/SLX). Native
    # coins have no Solana platform mint; try their wrapped form.
    candidates = exact if exact else hits
    for hit in candidates:
        coin_id = hit.get("id")
        if not coin_id:
            continue
        for cid in ([coin_id, f"wrapped-{coin_id}"] if exact else [coin_id]):
            try:
                detail = http_json(
                    f"{base}/coins/{cid}?localization=false&tickers=false"
                    "&market_data=false&community_data=false"
                    "&developer_data=false", headers)
            except FetchError:
                continue
            mint = (detail.get("platforms") or {}).get("solana")
            if mint and is_valid_mint(mint):
                return mint
    return None


# --- Solana RPC (read-only) ------------------------------------------------

def parse_rpc_mint(payload):
    """Normalise a getAccountInfo(jsonParsed) mint payload; absent -> None.

    mint/freeze authority are returned as the string "none" when the
    account data explicitly holds null (authority revoked), which is
    real data — distinct from the field being absent ("missing").
    """
    value = ((payload or {}).get("result") or {}).get("value")
    if not value:
        return None
    info = (((value.get("data") or {}).get("parsed") or {}).get("info")) or {}
    if not info:
        return None

    def authority(key):
        if key not in info:
            return None
        return info[key] if info[key] is not None else "none"

    return {
        "mint_authority": authority("mintAuthority"),
        "freeze_authority": authority("freezeAuthority"),
        "supply_raw": info.get("supply"),
        "decimals": info.get("decimals"),
        "is_initialized": info.get("isInitialized"),
    }


def fetch_solana_mint(mint, rpc_url):
    payload = {"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
               "params": [mint, {"encoding": "jsonParsed"}]}
    info = parse_rpc_mint(http_json(rpc_url, payload=payload))
    slot = None
    try:
        slot = http_json(rpc_url, payload={"jsonrpc": "2.0", "id": 2,
                                           "method": "getSlot"}).get("result")
    except FetchError:
        pass  # slot is context only; its absence is reported as missing
    return info, slot, f"Solana RPC getAccountInfo ({rpc_url})"


# --- Claims, risk flags, memo ----------------------------------------------

CG_FIELDS = ["name", "symbol", "decimals", "price_usd", "market_cap_usd",
             "fdv_usd", "total_reserve_in_usd", "volume_usd_24h",
             "normalized_total_supply", "coingecko_coin_id"]
RPC_FIELDS = ["mint_authority", "freeze_authority", "supply_raw",
              "decimals", "is_initialized"]


def build_claims(mint, cg, cg_source, rpc, rpc_source, fetched_at):
    """Turn fetched fields into Agent Ledger claims.

    Present values become sourced claims; absent values become
    unsourced "missing" claims so the ledger flags them instead of
    letting a gap pass silently. Decimals is claimed by both sources
    under the same subject/predicate, so a disagreement is a CONFLICT.
    """
    claims = []
    for agent, data, fields, source in (
            ("coingecko", cg, CG_FIELDS, cg_source),
            ("solana-rpc", rpc, RPC_FIELDS, rpc_source)):
        for field in fields:
            value = (data or {}).get(field)
            if value is None:
                claims.append({"agent": agent,
                               "claim": f"{mint} {field}: {MISSING}"})
            else:
                claims.append({"agent": agent,
                               "claim": f"{mint} {field} = {value}",
                               "source": f"{source} @ {fetched_at}",
                               "confidence": 1.0,
                               "subject": mint, "predicate": field,
                               "value": value})
    return claims


def risk_flags(cg, rpc):
    """Deterministic, labelled heuristics — not a safety verdict."""
    flags = []
    if rpc is None:
        flags.append("On-chain mint account could not be read; authority "
                     "and supply are unverified.")
    else:
        if rpc.get("mint_authority") not in (None, "none"):
            flags.append("Mint authority is still active: supply can be "
                         "increased by that key.")
        if rpc.get("freeze_authority") not in (None, "none"):
            flags.append("Freeze authority is still active: holder token "
                         "accounts can be frozen by that key.")
        if rpc.get("is_initialized") is False:
            flags.append("Mint account reports isInitialized=false.")
    reserve = (cg or {}).get("total_reserve_in_usd")
    if cg is None:
        flags.append("No CoinGecko market data fetched; price/liquidity "
                     "are unverified.")
    elif reserve is None:
        flags.append("CoinGecko returned no total reserve (liquidity) figure.")
    else:
        try:
            if float(reserve) < 10_000:
                flags.append(f"Low reported liquidity: total reserve "
                             f"${float(reserve):,.2f} (< $10,000 heuristic).")
        except (TypeError, ValueError):
            flags.append("CoinGecko total reserve was not numeric.")
    return flags


def _row(label, value, source, fetched_at):
    shown = MISSING if value is None else str(value)
    cite = f"{source} @ {fetched_at}" if value is not None else "not returned"
    return f"| {label} | {shown} | {cite} |"


def render_memo(mint, cg, cg_source, rpc, rpc_source, slot,
                fetched_at, errors=(), sample=False):
    lines = [f"# Token due-diligence memo — Solana mint `{mint}`", ""]
    if sample:
        lines += ["> **SAMPLE DATA** — offline fixture with invented figures "
                  "for demonstration. Not a real token; do not act on it.", ""]
    lines += [f"Generated {fetched_at}. Every figure below cites its "
              "endpoint and fetch time; anything not returned is "
              f"written \"{MISSING}\".", ""]
    for err in errors:
        lines.append(f"- Fetch problem: {err}")
    if errors:
        lines.append("")

    lines += ["## Market data (CoinGecko onchain)", "",
              "| Field | Value | Source |", "|---|---|---|"]
    labels = {"name": "Name", "symbol": "Symbol", "decimals": "Decimals",
              "price_usd": "Price (USD)", "market_cap_usd": "Market cap (USD)",
              "fdv_usd": "FDV (USD)",
              "total_reserve_in_usd": "Total reserve / liquidity (USD)",
              "volume_usd_24h": "Volume 24h (USD)",
              "normalized_total_supply": "Normalised total supply",
              "coingecko_coin_id": "CoinGecko coin id"}
    for field in CG_FIELDS:
        lines.append(_row(labels[field], (cg or {}).get(field),
                          cg_source, fetched_at))

    lines += ["", "## On-chain mint account (Solana RPC, read-only)", "",
              "| Field | Value | Source |", "|---|---|---|"]
    rpc_labels = {"mint_authority": "Mint authority",
                  "freeze_authority": "Freeze authority",
                  "supply_raw": "Supply (raw base units)",
                  "decimals": "Decimals",
                  "is_initialized": "Is initialised"}
    for field in RPC_FIELDS:
        lines.append(_row(rpc_labels[field], (rpc or {}).get(field),
                          rpc_source, fetched_at))
    supply_ui = None
    if rpc and rpc.get("supply_raw") is not None and rpc.get("decimals") is not None:
        supply_ui = int(rpc["supply_raw"]) / 10 ** int(rpc["decimals"])
    lines.append(_row("Supply (UI units, derived: raw / 10^decimals)",
                      supply_ui, rpc_source, fetched_at))
    lines.append(_row("Solana slot at fetch", slot, rpc_source, fetched_at))

    lines += ["", "## Risk flags (heuristics, not a verdict)", ""]
    flags = risk_flags(cg, rpc)
    lines += [f"- {f}" for f in flags] or ["- None triggered by the checks above."]

    claims = build_claims(mint, cg, cg_source, rpc, rpc_source, fetched_at)
    _, ledger_flags = analyse(claims)
    lines += ["", "## Agent Ledger audit of this memo", "",
              f"{len(claims)} claims checked; {len(ledger_flags)} flag(s). "
              "UNSOURCED here means the endpoint did not return that field "
              "(shown as \"missing\" above); CONFLICT means the two sources "
              "disagree.", ""]
    lines += [f"- [{kind}] claim {i} — {msg}"
              for i, kind, msg in ledger_flags] or \
             ["- None. Every figure is sourced and consistent."]
    lines += ["", "---",
              "Read-only research output, not financial advice. Verify "
              "independently before acting.", ""]
    return "\n".join(lines)


def load_fixture(path):
    with open(path) as f:
        fx = json.load(f)
    label = f"offline fixture fixtures/{os.path.basename(path)} (SAMPLE)"
    return (fx["mint"],
            parse_coingecko_token(fx.get("coingecko_onchain_token")),
            label,
            parse_rpc_mint(fx.get("solana_get_account_info")),
            label,
            fx.get("solana_slot"),
            fx.get("fetched_at", "sample"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mint", nargs="?", help="Solana mint address (base58)")
    ap.add_argument("--ticker", help="resolve mint via CoinGecko search")
    ap.add_argument("--offline", action="store_true",
                    help="run on the labelled sample fixture, no network")
    ap.add_argument("--fixture", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures", "sample_solana_token.json"))
    ap.add_argument("--rpc-url", default=os.environ.get("SOLANA_RPC_URL",
                                                        DEFAULT_RPC))
    ap.add_argument("--output", help="also write the memo to this path")
    args = ap.parse_args(argv)

    if args.offline:
        mint, cg, cg_src, rpc, rpc_src, slot, fetched = load_fixture(args.fixture)
        memo = render_memo(mint, cg, cg_src, rpc, rpc_src, slot, fetched,
                           sample=True)
        print(memo)
        if args.output:
            open(args.output, "w").write(memo)
        return 0

    mint = args.mint
    if not mint and args.ticker:
        try:
            mint = resolve_ticker(args.ticker, os.environ)
        except FetchError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        if not mint:
            print(f"error: no Solana mint found for ticker {args.ticker!r}",
                  file=sys.stderr)
            return 2
        print(f"Resolved {args.ticker!r} -> {mint} via CoinGecko search",
              file=sys.stderr)
    if not mint or not is_valid_mint(mint):
        print("error: provide a valid Solana mint address (base58, 32 bytes) "
              "or --ticker", file=sys.stderr)
        return 2

    fetched = now_iso()
    errors, cg, rpc, slot = [], None, None, None
    cg_src = "CoinGecko onchain token endpoint"
    rpc_src = f"Solana RPC getAccountInfo ({args.rpc_url})"
    try:
        cg, cg_src = fetch_coingecko_token(mint, os.environ)
    except FetchError as e:
        errors.append(str(e))
    try:
        rpc, slot, rpc_src = fetch_solana_mint(mint, args.rpc_url)
        if rpc is None:
            errors.append("Solana RPC returned no parsed mint account "
                          "(address may not be an SPL mint)")
    except FetchError as e:
        errors.append(str(e))

    memo = render_memo(mint, cg, cg_src, rpc, rpc_src, slot, fetched, errors)
    print(memo)
    if args.output:
        open(args.output, "w").write(memo)
    return 0 if (cg is not None or rpc is not None) else 1


if __name__ == "__main__":
    sys.exit(main())
