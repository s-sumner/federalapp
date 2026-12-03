"""Prices in USD per million tokens (first-party API list prices as of the bundled model table, 2026-11).
Cache write = 1.25x input (5-minute TTL); cache read per model; Batch API = 50% of everything.
Haiku 5.5 cache-read price is assumed at 0.1x input (verify against the live pricing page before budgeting)."""
from __future__ import annotations

PRICES = {
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10},
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01},
    "claude-opus-5-5": {"in": 4.00, "out": 20.00, "cache_read": 0.20},
    "claude-fable-5-2": {"in": 8.00, "out": 40.00, "cache_read": 0.20},
}
BATCH_DISCOUNT = 0.5


def price_for(model: str) -> dict:
    return PRICES.get(model, PRICES["claude-sonnet-5-5"])


def cost_usd(usage, model: str, batch: bool = False) -> float:
    p = price_for(model)
    c = (usage.input_tokens * p["in"] + usage.output_tokens * p["out"] +
         usage.cache_write_tokens * p["in"] * 1.25 + usage.cache_read_tokens * p["cache_read"]) / 1e6
    return c * (BATCH_DISCOUNT if batch else 1.0)
