import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def migrate(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migration(version TEXT PRIMARY KEY)")
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if conn.execute("SELECT 1 FROM schema_migration WHERE version=?", (file.name,)).fetchone():
                continue
            version = file.name.replace("'", "''")
            conn.executescript(
                "BEGIN IMMEDIATE;\n" + file.read_text(encoding="utf-8")
                + f"\nINSERT INTO schema_migration VALUES ('{version}');\nCOMMIT;"
            )


def read_workspace(path: Path) -> dict:
    with closing(connect(path)) as conn:
        row = conn.execute("SELECT revision, document FROM workspace WHERE id=1").fetchone()
    return {"revision": row[0], "document": json.loads(row[1])} if row else {"revision": 0, "document": None}


def write_workspace(path: Path, revision: int, document: dict) -> dict | None:
    packed = json.dumps(document, separators=(",", ":"), allow_nan=False)
    if len(packed.encode()) > 200_000:
        raise ValueError("Workspace exceeds 200 KB")
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT revision FROM workspace WHERE id=1").fetchone()
        current = row[0] if row else 0
        if revision != current:
            return None
        conn.execute(
            "INSERT INTO workspace VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "revision=excluded.revision,document=excluded.document,updated_at=excluded.updated_at",
            (current + 1, packed, int(time.time())),
        )
    return {"revision": current + 1, "document": document}


def backup(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive reservation prevents a backup or restore from replacing an existing file.
    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(destination)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("SQLite backup integrity check failed")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
