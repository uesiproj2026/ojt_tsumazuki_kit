"""SQLiteの接続と初期化。"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from .paths import DB_SQL, default_db_path

ID_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 見間違えやすい I O 0 1 を除く


def connect(db_path: Path | str | None = None, *, init: bool = True) -> sqlite3.Connection:
    """DBに接続する。init=True ならテーブルがなければ作る。"""
    path = Path(db_path) if db_path else default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if init:
        init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(DB_SQL.read_text(encoding="utf-8"))
    conn.execute("PRAGMA foreign_keys = ON")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def to_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def content_hash(obj: Any) -> str:
    """内容のハッシュ。キーの順番や空白の違いでは変わらない。"""
    canonical = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def new_suffix(length: int = 6) -> str:
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(length))
