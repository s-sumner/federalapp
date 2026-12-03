"""Run ingestion (redact -> chunk -> contextualize -> embed -> index) and seed the case database.

  python scripts/ingest.py                         # simulated contextual headers (free, offline)
  python scripts/ingest.py --contextualizer llm    # real Contextual Retrieval via the configured LLM backend (spends money!)
"""
import argparse
import sys

from fedai.config import Settings
from fedai.infra import ops_db
from fedai.ingestion.contextualize import LLMContextualizer, SimulatedContextualizer, estimate_cost
from fedai.ingestion.pipeline import ingest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contextualizer", choices=["sim", "llm"], default="sim")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--yes", action="store_true", help="skip the cost confirmation for --contextualizer llm")
    a = ap.parse_args()
    s = Settings.from_env()
    if a.contextualizer == "llm":
        from fedai.llm import make_backend
        llm = make_backend(s)
        est = estimate_cost()
        print(f"LLM contextualization of ~{est['chunks']} chunks with {est['model']}: est ${est['usd_with_caching']} (batch) / "
              f"${est['usd_without_caching']} without caching. Backend: {llm.name}")
        if not a.yes and input("Proceed? [y/N] ").lower() != "y":
            sys.exit(1)
        ctx = LLMContextualizer(llm, s)
    else:
        ctx = SimulatedContextualizer()
    ingest(s, ctx, workers=a.workers)
    print("cases seeded:", ops_db.seed_cases(s.ops_db))


if __name__ == "__main__":   # required on Windows: multiprocessing re-imports this file in workers
    main()
