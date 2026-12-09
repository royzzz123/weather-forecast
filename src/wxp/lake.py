"""Bronze landing zone + warehouse connection.

Bronze rules:
  * every downloaded payload is written once, byte for byte, under
    bronze/<source>/<logical key>/<sha256[:12]>.<ext>
  * a manifest row records url/params/fetch time/hash; the same bytes fetched
    twice map to the same file, so reruns never create bronze duplicates
  * writes are atomic (tmp + rename) so a crash never leaves a half file
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from . import config


def manifest_path() -> Path:
    return config.BRONZE / "_manifest.jsonl"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def land(source: str, key: str, data: bytes, ext: str, meta: dict) -> Path:
    """Store raw bytes in bronze; return the file path. Idempotent on content."""
    digest = hashlib.sha256(data).hexdigest()
    path = config.BRONZE / source / key / f"{digest[:12]}.{ext}"
    if not path.exists():
        _atomic_write(path, data)
        row = {
            "source": source,
            "key": key,
            "path": str(path.relative_to(config.BRONZE)),
            "sha256": digest,
            "bytes": len(data),
            "fetched_at": utcnow().isoformat(),
            **meta,
        }
        mp = manifest_path()
        mp.parent.mkdir(parents=True, exist_ok=True)
        with mp.open("a") as f:
            f.write(json.dumps(row, default=str) + "\n")
    return path


def manifest(include_missing: bool = False) -> list[dict]:
    """Every landed file. Entries whose file is not on this machine (a repository checkout ships
    a subset; `wxp fetch-history` restores the rest) are skipped, so readers never trip on them
    and downloaders fetch them again."""
    mp = manifest_path()
    if not mp.exists():
        return []
    rows = [json.loads(l) for l in mp.read_text().splitlines() if l.strip()]
    return rows if include_missing else [m for m in rows if (config.BRONZE / m["path"]).exists()]


def connect(read_only: bool = False, wait_s: float = 120) -> duckdb.DuckDBPyConnection:
    """DuckDB allows one writing process at a time. Readers (the API, a long download reading
    its point list) wait and retry while a rebuild holds the lock, instead of failing."""
    import time

    config.DATA.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_s
    while True:
        try:
            con = duckdb.connect(str(config.WAREHOUSE), read_only=read_only)
            break
        except duckdb.IOException as e:
            if "lock" not in str(e).lower() or time.monotonic() > deadline:
                raise
            time.sleep(1)
    con.execute("SET TimeZone='UTC'")
    return con
