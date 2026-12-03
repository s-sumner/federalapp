"""Writes the synthetic corpus into the simulated object store (raw/, 1000 docs per shard)."""
from __future__ import annotations

from ..config import Settings
from ..infra.object_store import ObjectStore
from .golden import GOLDEN
from .synth import make_doc, plan_types


def build_corpus(settings: Settings, n_docs: int = 50_000, shard_size: int = 1000, log=print) -> int:
    store = ObjectStore(settings.raw_dir)
    store.clear()
    n_random = max(0, n_docs - len(GOLDEN))
    types = plan_types(n_random)
    docs = [dict(g) for g in GOLDEN]
    docs += [make_doc(i + 1, t) for i, t in enumerate(types)]
    docs = docs[:n_docs] if n_docs >= len(GOLDEN) else docs
    for s in range(0, len(docs), shard_size):
        store.put_shard(s // shard_size, docs[s:s + shard_size])
    log(f"corpus: wrote {len(docs)} source documents to {settings.raw_dir} ({len(store.shards())} objects)")
    return len(docs)
