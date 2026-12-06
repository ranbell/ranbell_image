"""Every collection the app creates is backed up.

A release shipped with the video talks, the scan folders and the LoRA buckets
and sheets outside the daily backup — hand-edited LoRA captions among them —
because adding a collection never asked anyone to add it here too.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def test_every_collection_constant_is_snapshotted():
    from app.backup.service import SNAPSHOT_COLLECTIONS
    from app.db import qdrant_client

    names = {v for k, v in vars(qdrant_client).items()
             if k.endswith("_COLLECTION") and isinstance(v, str)}
    assert names, "no *_COLLECTION constants found"
    missing = sorted(names - set(SNAPSHOT_COLLECTIONS))
    assert not missing, f"not in the daily backup: {missing}"
