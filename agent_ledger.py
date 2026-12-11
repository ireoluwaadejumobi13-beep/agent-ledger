#!/usr/bin/env python3
"""Agent Ledger — attribute every claim an AI agent makes to its source.

Core built 2026-12-11, during the CoinGecko Long Tail Hackathon window
(1-15 Dec 2026), and tailored here for Solana token due diligence:
every figure an agent reports must carry the endpoint it came from,
or be flagged.

Input: a list of claims, each with agent, claim, and optionally
source, confidence (0-1), subject, predicate and value.
Output: flags for unsourced, low-confidence and conflicting claims,
plus a per-agent trust summary. No dependencies.
"""
import json
import sys
from collections import defaultdict


def analyse(claims):
    """Return (claims_by_agent, flags). Each flag is (index, kind, message)."""
    flags = []
    by_agent = defaultdict(list)
    seen = {}
    for i, c in enumerate(claims):
        agent = c.get("agent", "unknown")
        by_agent[agent].append(c)
        if not c.get("source"):
            flags.append((i, "UNSOURCED", f"{agent}: claim has no source"))
        conf = c.get("confidence")
        if conf is not None and conf < 0.5:
            flags.append((i, "LOW-CONFIDENCE", f"{agent}: confidence {conf}"))
        key = (c.get("subject"), c.get("predicate"))
        if key[0] and key[1]:
            if key in seen and seen[key][1] != c.get("value"):
                flags.append((i, "CONFLICT",
                              f"{key[0]} {key[1]}: {seen[key][1]!r} (claim {seen[key][0]}) "
                              f"vs {c.get('value')!r} (claim {i}, {agent})"))
            else:
                seen[key] = (i, c.get("value"))
    return by_agent, flags


def report(claims):
    """Render claims and their flags as a Markdown report."""
    by_agent, flags = analyse(claims)
    lines = ["# Agent Ledger report", "",
             f"{len(claims)} claims from {len(by_agent)} agent(s); "
             f"{len(flags)} flag(s).", "", "## Per-agent summary", ""]
    for agent, items in sorted(by_agent.items()):
        sourced = sum(1 for c in items if c.get("source"))
        lines.append(f"- **{agent}**: {len(items)} claims, "
                     f"{sourced} sourced ({sourced}/{len(items)})")
    lines += ["", "## Flags", ""]
    if flags:
        for i, kind, msg in flags:
            lines.append(f"- [{kind}] claim {i} — {msg}")
    else:
        lines.append("- None. Every claim is sourced and consistent.")
    lines += ["", "## Claims", ""]
    for i, c in enumerate(claims):
        src = c.get("source") or "no source"
        lines.append(f"{i}. **{c.get('agent', 'unknown')}** — "
                     f"{c.get('claim', '')}  \n   source: {src}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    data = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else json.load(sys.stdin)
    print(report(data))
