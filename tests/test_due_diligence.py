"""Offline tests: no network, no API key. Run: python3 tests/test_due_diligence.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import due_diligence as dd  # noqa: E402
from agent_ledger import analyse  # noqa: E402

# Mint address validation (base58, exactly 32 bytes)
assert dd.is_valid_mint("11111111111111111111111111111111")
assert dd.is_valid_mint("So11111111111111111111111111111111111111112")
assert not dd.is_valid_mint("0OIl-not-base58")
assert not dd.is_valid_mint("short")
assert not dd.is_valid_mint("1" * 45)
assert not dd.is_valid_mint(None)

# CoinGecko key handling: pro vs demo header/host, none without a key
assert dd.coingecko_config({}) is None
base, headers = dd.coingecko_config({"COINGECKO_API_KEY": "k"})
assert base == "https://pro-api.coingecko.com/api/v3"
assert headers == {"x-cg-pro-api-key": "k"}
base, headers = dd.coingecko_config(
    {"COINGECKO_API_KEY": "k", "COINGECKO_API_KEY_TYPE": "demo"})
assert base == "https://api.coingecko.com/api/v3"
assert headers == {"x-cg-demo-api-key": "k"}

# Parsers: absent fields stay None; explicit null authority is "none"
cg = dd.parse_coingecko_token({"data": {"attributes": {
    "symbol": "SAMPLE", "decimals": 6, "volume_usd": {"h24": "10"}}}})
assert cg["symbol"] == "SAMPLE" and cg["price_usd"] is None
assert cg["volume_usd_24h"] == "10"
assert dd.parse_coingecko_token({})["name"] is None
rpc = dd.parse_rpc_mint({"result": {"value": {"data": {"parsed": {"info": {
    "decimals": 6, "supply": "1000", "mintAuthority": None,
    "isInitialized": True}}}}}})
assert rpc["mint_authority"] == "none" and rpc["freeze_authority"] is None
assert dd.parse_rpc_mint({"result": {"value": None}}) is None

# Fixture -> memo: sample banner, missing shown, authorities flagged
fixture = os.path.join(os.path.dirname(__file__), "..",
                       "fixtures", "sample_solana_token.json")
mint, cg, cg_src, rpc, rpc_src, slot, fetched = dd.load_fixture(fixture)
memo = dd.render_memo(mint, cg, cg_src, rpc, rpc_src, slot, fetched,
                      sample=True)
assert "SAMPLE DATA" in memo
assert "| Market cap (USD) | missing | not returned |" in memo
assert "Mint authority is still active" in memo
assert "Low reported liquidity" in memo
assert "Freeze authority | none" in memo
assert "Agent Ledger audit of this memo" in memo

# Ledger flags gaps and cross-source conflicts, stays quiet when clean
claims = dd.build_claims(mint, cg, cg_src, rpc, rpc_src, fetched)
kinds = {k for _, k, _ in analyse(claims)[1]}
assert "UNSOURCED" in kinds and "CONFLICT" not in kinds, kinds
bad_rpc = dict(rpc, decimals=9)
claims = dd.build_claims(mint, cg, cg_src, bad_rpc, rpc_src, fetched)
assert "CONFLICT" in {k for _, k, _ in analyse(claims)[1]}

# No data at all: everything missing, nothing invented
memo = dd.render_memo(mint, None, "cg", None, "rpc", None, fetched,
                      errors=["COINGECKO_API_KEY not set"])
assert memo.count("| missing |") >= 10
assert "Fetch problem: COINGECKO_API_KEY not set" in memo

print("ok")
