"""Simulated object storage (production: S3/GovCloud bucket with SSE-KMS, bucket policy limited to the ingest role).

Raw source documents live here *with their PII*. Only the ingestion pipeline reads this prefix; the web app and
the agent have no code path to it. Layout: raw/part-0000.jsonl.gz (1000 docs per object).
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Iterator


class ObjectStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def put_shard(self, idx: int, docs: list[dict]):
        self.root.mkdir(parents=True, exist_ok=True)
        with gzip.open(self.root / f"part-{idx:04d}.jsonl.gz", "wt", encoding="utf-8") as f:
            for d in docs:
                f.write(json.dumps(d) + "\n")

    def shards(self) -> list[Path]:
        return sorted(self.root.glob("part-*.jsonl.gz")) if self.root.exists() else []

    def read_shard(self, path: Path) -> list[dict]:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def iter_docs(self) -> Iterator[dict]:
        for s in self.shards():
            yield from self.read_shard(s)

    def clear(self):
        for s in self.shards():
            s.unlink()
