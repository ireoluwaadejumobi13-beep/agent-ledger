import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from agent_ledger import analyse, report  # noqa: E402

claims = [
    {"agent": "a", "claim": "x is free", "source": "contract", "confidence": 0.9,
     "subject": "x", "predicate": "price", "value": 0},
    {"agent": "b", "claim": "x costs money", "confidence": 0.3,
     "subject": "x", "predicate": "price", "value": 5},
]
by_agent, flags = analyse(claims)
kinds = {k for _, k, _ in flags}
assert kinds == {"UNSOURCED", "LOW-CONFIDENCE", "CONFLICT"}, kinds
assert "Agent Ledger report" in report(claims)
assert analyse([])[1] == []
print("ok")
