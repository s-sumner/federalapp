# `indexes/` — the two indexes
| File | Role |
|---|---|
| `embeddings.py` | Local signed-feature-hashing embedder (256-d, unigrams + bigrams + a small concept lexicon, so *refund≈reimburse*); `tokenize`/`stem` shared with rerank + the simulated model. Swap point for Voyage/Titan/Cohere (`Embedder.embed(list[str]) -> float32[n,d]`, L2-normalised). Anthropic has no embeddings endpoint; Voyage is the recommended partner. |
| `vector_store.py` | **Vector index**: one shard per agency (`vectors/<AGENCY>.vec.npy` mmap float32 + `.meta.npz` with chunk_id, sensitivity, group bitmask, doc-type). `search(principal, qvec)` opens only shards the user may read, masks rows by sensitivity/group (+ optional doc_type/agency filters) *before* scoring, returns top-N. Exact search (matmul) — fine to ~10⁶ chunks. |
| `keyword_store.py` | **Keyword index**: FTS5 BM25 over `context + section + text` (contextual BM25) with the ACL predicate in the SQL; builds a sanitised OR query (stop-words dropped, capped terms). |
Both are built by `ingestion/pipeline.py` and queried only by `retrieval/hybrid.py`.
**Scale:** shard by tenant; replace exact search by HNSW/IVF-PQ with identical filter semantics; quantise (int8/binary) for 4–32× less memory (160k×256×4 B = 160 MB today). **Protection:** filtering happens in the index, not after retrieval.
