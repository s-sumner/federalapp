"""Simulated vector database (production: OpenSearch k-NN / pgvector / Pinecone with metadata filtering).

Layout: one shard per agency  ->  vectors/<AGENCY>.vec.npy  (float32, L2-normalised, memory-mapped)
                                   vectors/<AGENCY>.meta.npz (chunk_id, sens, gmask, dtype_code per row)

Access control is applied *before* scoring:
  * shards the principal has no access to are never opened (physical tenant isolation; also a scaling lever -
    a query touches only its agency shard + the GOV shard),
  * inside a shard a boolean mask on (sensitivity, group bitmask) removes rows the user may not read.
Scores for masked rows are never computed into the result set, so they can't leak via ranking or timing of top-k.
Brute-force exact search is used (50k docs ~ 10^5 chunks => a few ms per shard). At 10^7+ chunks you would replace
the matmul with an ANN index (HNSW/IVF) *with the same filter semantics*.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..config import AGENCIES
from ..security.acl import agency_limits
from ..security.identity import Principal

DTYPE_CODES: dict[str, int] = {}


def dtype_code(doc_type: str) -> int:
    return DTYPE_CODES.setdefault(doc_type, len(DTYPE_CODES))


class VectorStoreBuilder:
    def __init__(self, out_dir: Path, dim: int):
        self.dir, self.dim = Path(out_dir), dim
        self.dir.mkdir(parents=True, exist_ok=True)
        self.buf: dict[str, dict] = {}

    def add(self, agency: str, chunk_ids, sens, gmask, dtypes, vecs: np.ndarray):
        b = self.buf.setdefault(agency, {"ids": [], "sens": [], "gm": [], "dt": [], "v": []})
        b["ids"].extend(chunk_ids); b["sens"].extend(sens); b["gm"].extend(gmask); b["dt"].extend(dtypes); b["v"].append(vecs)

    def finalize(self, version: str):
        for f in self.dir.glob("*"):
            f.unlink()
        for agency, b in self.buf.items():
            np.save(self.dir / f"{agency}.vec.npy", np.concatenate(b["v"]).astype(np.float32))
            np.savez(self.dir / f"{agency}.meta.npz", ids=np.array(b["ids"], dtype=np.int64), sens=np.array(b["sens"], dtype=np.int8),
                     gm=np.array(b["gm"], dtype=np.uint64), dt=np.array(b["dt"], dtype=np.int16))
        (self.dir / "manifest.json").write_text(json.dumps({"version": version, "dim": self.dim,
                                                            "dtypes": DTYPE_CODES, "shards": sorted(self.buf)}))


class VectorStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        man = json.loads((self.dir / "manifest.json").read_text())
        self.version, self.dim, self.dtypes = man["version"], man["dim"], man["dtypes"]
        self.shards = {}
        for a in man["shards"]:
            m = np.load(self.dir / f"{a}.meta.npz")
            self.shards[a] = dict(vec=np.load(self.dir / f"{a}.vec.npy", mmap_mode="r"), ids=m["ids"], sens=m["sens"],
                                  gm=m["gm"], dt=m["dt"])

    def search(self, p: Principal, qvec: np.ndarray, top_n: int = 40, doc_type: str | None = None,
               agency: str | None = None, bypass_acl: bool = False) -> list[tuple[int, float]]:
        limits = agency_limits(p) if not bypass_acl else {a: 99 for a in AGENCIES}
        if not p.has("kb:read") and not bypass_acl:
            return []
        cands: list[tuple[int, float]] = []
        dcode = self.dtypes.get(doc_type) if doc_type else None
        if doc_type and dcode is None:
            return []
        for a, lim in limits.items():
            if agency and a != agency:
                continue
            sh = self.shards.get(a)
            if sh is None:
                continue
            mask = sh["sens"] <= lim
            if not bypass_acl:
                gm = sh["gm"]
                mask &= (gm == 0) | ((gm & np.uint64(p.gmask)) != 0)
            if dcode is not None:
                mask &= sh["dt"] == dcode
            if not mask.any():
                continue
            scores = np.asarray(sh["vec"] @ qvec)
            scores = np.where(mask, scores, -np.inf)
            k = min(top_n, int(mask.sum()))
            idx = np.argpartition(-scores, k - 1)[:k]
            cands.extend((int(sh["ids"][i]), float(scores[i])) for i in idx)
        cands.sort(key=lambda x: -x[1])
        return cands[:top_n]
