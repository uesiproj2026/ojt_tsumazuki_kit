"""キット内のフォルダとファイルの場所。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = KIT_ROOT / "schema"
DB_SQL = KIT_ROOT / "db" / "schema.sql"


def default_db_path() -> Path:
    """DBの場所。環境変数 OJT_KIT_DB があればそちらを使う。"""
    return Path(os.environ.get("OJT_KIT_DB", KIT_ROOT / "data" / "ojt_kit.sqlite3"))


@dataclass(frozen=True)
class Folders:
    """AIが書き出したJSONの置き場所と、処理後の移動先。"""

    inbox: Path
    processed: Path
    failed: Path

    @classmethod
    def under(cls, root: Path) -> "Folders":
        return cls(inbox=root / "inbox", processed=root / "processed", failed=root / "failed")

    def ensure(self) -> None:
        for folder in (self.inbox, self.processed, self.failed):
            folder.mkdir(parents=True, exist_ok=True)


# フォルダの置き場所。環境変数 OJT_KIT_WORKDIR があればそちらを使う（テスト用）。
WORKDIR = Path(os.environ.get("OJT_KIT_WORKDIR", KIT_ROOT))
DEFAULT_FOLDERS = Folders.under(WORKDIR)

# 閲覧アプリの「AIと対話」で、Claude Code が書き出す下書きの置き場所。
# 事業者が画面で確認して登録するまでDBには入らない（inbox の自動登録の対象にもならない）。
DEFAULT_DRAFTS = WORKDIR / "drafts"
