"""Ingestion pipeline: raw object store -> redact -> chunk -> contextualize -> embed -> index.

Stages (each batch of docs flows through all of them; workers are processes so it scales with cores):
    1 prep    (workers)  PII-redact body/title (+ exact-value scrub of known identifiers), structured recursive chunk
    2 context (main)     contextual header per chunk (simulated, or LLM w/ prompt caching + Batch API)
    3 embed   (workers)  embed `context + section + text`
    4 write   (main)     documents/chunks rows, FTS5 rows, vector shard buffers
Scaling story: shards are independent -> in production each shard is an SQS message consumed by a Lambda/Fargate worker;
the stages here map 1:1 to Step Functions states. Re-ingest is idempotent (index_version changes -> caches invalidate).
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import time

import numpy as np

from ..config import Settings
from ..infra import kb_db
from ..infra.object_store import ObjectStore
from ..indexes.embeddings import HashingEmbedder
from ..indexes.vector_store import VectorStoreBuilder, dtype_code
from ..security.identity import group_mask
from ..security.pii import redact
from .chunking import chunk_document
from .contextualize import SimulatedContextualizer


def _prep(args):
    docs, max_c, min_c, ov = args
    out = []
    for d in docs:
        body = redact(d["body"], d.get("known_pii", ()))
        title = redact(d["title"], d.get("known_pii", ()))
        meta = dict(doc_id=d["doc_id"], agency=d["agency"], doc_type=d["doc_type"], title=title.text, sens=d["sens"],
                    groups=d["groups"], gmask=group_mask(d["groups"]), doc_date=d["doc_date"], status=d["status"],
                    case_id=d.get("case_id"), source_uri=d["source_uri"], body_redacted=body.text,
                    pii_found=body.count + title.count)
        out.append((meta, chunk_document(body.text, max_c, min_c, ov)))
    return out


def _embed(args):
    texts, dim = args
    return HashingEmbedder(dim).embed(texts)


def index_text(context: str, section_path: str, text: str) -> str:
    return f"{context}\n{section_path}\n{text}"


def ingest(settings: Settings, contextualizer=None, workers: int | None = None, shard_limit: int | None = None, log=print) -> dict:
    t0 = time.time()
    contextualizer = contextualizer or SimulatedContextualizer()
    store = ObjectStore(settings.raw_dir)
    shards = store.shards()[:shard_limit]
    if not shards:
        raise RuntimeError(f"no raw documents in {settings.raw_dir}; run scripts/build_corpus.py first")
    workers = workers or max(1, (mp.cpu_count() or 2))
    kb_db.reset(settings.kb_db)
    con = kb_db.connect(settings.kb_db)
    vb = VectorStoreBuilder(settings.vector_dir, settings.vector_dim)
    next_chunk_id, n_docs, pii_total = 1, 0, 0
    ctx = mp.get_context("fork") if "fork" in mp.get_all_start_methods() else mp.get_context()
    with ctx.Pool(workers) as pool:
        for si, shard in enumerate(shards):
            docs = store.read_shard(shard)
            step = max(1, len(docs) // (workers * 2))
            prepped = [x for part in pool.map(_prep, [(docs[i:i + step], settings.chunk_max_chars, settings.chunk_min_chars,
                                                       settings.chunk_overlap_chars) for i in range(0, len(docs), step)]) for x in part]
            doc_rows, chunk_rows, fts_rows, texts, vec_meta = [], [], [], [], []
            for meta, chunks in prepped:
                n_docs += 1
                pii_total += meta["pii_found"]
                contexts = contextualizer.contextualize(meta, chunks)
                doc_rows.append((meta["doc_id"], meta["agency"], meta["doc_type"], meta["title"], meta["sens"], meta["gmask"],
                                 ",".join(meta["groups"]), meta["doc_date"], meta["status"], meta["case_id"], meta["source_uri"],
                                 len(chunks), meta["body_redacted"]))
                for c, cx in zip(chunks, contexts):
                    cid = next_chunk_id; next_chunk_id += 1
                    chunk_rows.append((cid, meta["doc_id"], c.ord, c.section_path, c.text, cx, meta["agency"], meta["sens"],
                                       meta["gmask"], meta["doc_type"]))
                    it = index_text(cx, c.section_path, c.text)
                    fts_rows.append((cid, it)); texts.append(it)
                    vec_meta.append((meta["agency"], cid, meta["sens"], meta["gmask"], dtype_code(meta["doc_type"])))
            if texts:
                step_e = max(500, len(texts) // (workers * 2))
                vecs = np.concatenate(pool.map(_embed, [(texts[i:i + step_e], settings.vector_dim) for i in range(0, len(texts), step_e)]))
                by_agency: dict[str, list[int]] = {}
                for row, (a, *_r) in enumerate(vec_meta):
                    by_agency.setdefault(a, []).append(row)
                for a, rows in by_agency.items():
                    vb.add(a, [vec_meta[r][1] for r in rows], [vec_meta[r][2] for r in rows], [vec_meta[r][3] for r in rows],
                           [vec_meta[r][4] for r in rows], vecs[rows])
            con.executemany("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", doc_rows)
            con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?)", chunk_rows)
            con.executemany("INSERT INTO chunks_fts(rowid, content) VALUES(?,?)", fts_rows)
            con.commit()
            if (si + 1) % 5 == 0 or si == len(shards) - 1:
                log(f"  ingested {n_docs} docs / {next_chunk_id - 1} chunks  ({time.time() - t0:.0f}s)")
    version = hashlib.sha256(f"{n_docs}:{next_chunk_id}:{contextualizer.name}:{time.time()}".encode()).hexdigest()[:12]
    vb.finalize(version)
    con.execute("INSERT OR REPLACE INTO meta VALUES('index_version', ?)", (version,))
    con.execute("INSERT OR REPLACE INTO meta VALUES('stats', ?)", (json.dumps({"docs": n_docs, "chunks": next_chunk_id - 1,
                                                                                "contextualizer": contextualizer.name}),))
    con.commit()
    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize')")
    con.commit(); con.close()
    stats = {"docs": n_docs, "chunks": next_chunk_id - 1, "pii_items_redacted": pii_total, "index_version": version,
             "contextualizer": contextualizer.name, "seconds": round(time.time() - t0, 1)}
    log(f"ingest complete: {stats}")
    return stats
