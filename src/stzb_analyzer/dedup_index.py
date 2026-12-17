from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .paths import bundled_source_root


def raw_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalized_sha256(text: str) -> str:
    cleaned = text.strip().replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def load_sealed_ids(source_root: Path | None = None) -> set[str]:
    """Load sealed holdout battle IDs so sealed rows are never overwritten."""
    source = Path(source_root) if source_root is not None else bundled_source_root()
    if not source.exists():
        source = bundled_source_root()
    root = source / "msim" / "truth"
    holdouts = sorted(root.glob("external_holdout_*"))
    if not holdouts:
        raise ValueError("sealed manifest unavailable: no external_holdout_* directory")
    sealed_ids: set[str] = set()
    for directory in holdouts:
        manifest = directory / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise ValueError(f"invalid sealed manifest records: {manifest}")
        for record in data["records"]:
            if not isinstance(record, dict):
                raise ValueError(f"invalid sealed manifest record: {manifest}")
            bid = str(record.get("battleId", "")).strip()
            if not bid.isdigit():
                raise ValueError(f"invalid sealed battleId: {manifest}")
            sealed_ids.add(bid)
    return sealed_ids
