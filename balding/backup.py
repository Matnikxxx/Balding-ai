"""Backup and restore of everything that matters: database, private screenshots, payment proofs, session key.
Archives contain private customer data: keep them off public storage."""
from __future__ import annotations

import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PARTS = ("uploads", "proofs", "secret_key")


def backup(data: Path, dest: Path) -> Path:
    data, dest = Path(data), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = dest / f"balding-backup-{stamp}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "balding.db"
        src, dst = sqlite3.connect(data / "balding.db"), sqlite3.connect(snap)
        with dst:
            src.backup(dst)  # consistent copy even while the app is running
        src.close()
        dst.close()
        with tarfile.open(out, "w:gz") as t:
            t.add(snap, "balding.db")
            for p in PARTS:
                if (data / p).exists():
                    t.add(data / p, p)
    out.chmod(0o600)
    return out


def restore(archive: Path, data: Path) -> Path:
    """Stop the app first. The current data folder is kept aside, never deleted."""
    data = Path(data)
    with tarfile.open(archive, "r:gz") as t:
        names = t.getnames()
        if "balding.db" not in names:
            raise ValueError("Not a Balding AI backup (no balding.db inside).")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        aside = data.with_name(f"{data.name}-before-restore-{stamp}")
        if data.exists():
            shutil.move(str(data), aside)
        data.mkdir(parents=True)
        t.extractall(data, filter="data")  # refuses absolute paths, '..' and links outside the folder
    return aside
