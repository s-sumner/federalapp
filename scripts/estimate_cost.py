"""Estimate the real-API bill for contextualizing the corpus (caching + Batch API).   python scripts/estimate_cost.py"""
import json
from fedai.ingestion.contextualize import estimate_cost
for batch in (True, False):
    print(json.dumps(estimate_cost(batch=batch)))
print(json.dumps(estimate_cost(model="claude-sonnet-5-5", batch=True)))
