#!/usr/bin/env python3
"""架空の事業所「ほしなみ珈琲舎」のサンプルデータをDBに読み込む。

  python tools/load_sample.py           サンプルを読み込む（既にあればスキップ）
  python tools/load_sample.py --reset   DBを作り直してから読み込む

サンプルはすべて架空のデータです。実在の店舗・人物とは関係ありません。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

from kitlib.paths import default_db_path  # noqa: E402
from kitlib.registry import register_file  # noqa: E402
from kitlib.store import connect  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SAMPLE_DIR = KIT_ROOT / "examples" / "hoshinami"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--reset", action="store_true", help="DBを削除して作り直す")
    args = parser.parse_args()

    db_path = args.db or default_db_path()
    if args.reset and db_path.exists():
        db_path.unlink()
        print(f"DBを削除しました：{db_path}")

    conn = connect(db_path)
    had_error = False
    for path in sorted(SAMPLE_DIR.glob("*.json")):
        report = register_file(conn, path)
        print(f"■ {path.name}")
        for r in report.results:
            print(f"  {r.line()}")
        had_error |= report.status == "error"
    conn.close()
    print(f"\nDB：{db_path}")
    return 1 if had_error else 0


if __name__ == "__main__":
    sys.exit(main())
