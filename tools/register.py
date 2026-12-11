#!/usr/bin/env python3
"""AIが作ったJSONを検証し、SQLiteへ登録するスクリプト。

使い方（キットのフォルダで実行）
  python tools/register.py init                         DBとフォルダを用意する
  python tools/register.py list-steps                   工程ID・つまずきIDの一覧（AIに渡す用）
  python tools/register.py validate inbox/xxx.json      形式の検証だけ行う（DBは変えない）
  python tools/register.py inbox                        inbox/ のJSONをまとめて登録し、processed/ か failed/ へ移す
  python tools/register.py inbox --watch                inbox/ を見張り、置かれたJSONを自動で登録する
  python tools/register.py add FILE...                  指定したファイルを登録する（ファイルは動かさない）
  python tools/register.py export-map P-OPEN -o map.md   つまずきマップ付き手順書をMarkdownで書き出す

DBの場所は --db（サブコマンドの前に書く）か、環境変数 OJT_KIT_DB で変えられる。
終了コード：0=成功（スキップを含む） 1=登録エラーあり 2=使い方の誤り
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

from kitlib import queries  # noqa: E402
from kitlib.paths import DEFAULT_FOLDERS, Folders, default_db_path  # noqa: E402
from kitlib.registry import FileReport, RegistrationError, parse_items, register_file  # noqa: E402
from kitlib.store import connect  # noqa: E402
from kitlib.validation import validate_payload  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _print_report(report: FileReport) -> None:
    print(f"■ {report.source}")
    for r in report.results:
        print(f"  {r.line()}")
    if report.moved_to is not None:
        print(f"  → {report.moved_to.parent.name}/{report.moved_to.name} へ移動しました")


def _json_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.glob("*.json") if not f.name.startswith((".", "~")))
        elif p.exists():
            files.append(p)
        else:
            print(f"見つかりません：{p}", file=sys.stderr)
    return files


def cmd_init(args: argparse.Namespace) -> int:
    connect(args.db).close()
    DEFAULT_FOLDERS.ensure()
    print(f"DBを準備しました：{args.db or default_db_path()}")
    print("フォルダ inbox/ processed/ failed/ を用意しました")
    return 0


def cmd_list_steps(args: argparse.Namespace) -> int:
    conn = connect(args.db)
    steps = queries.list_steps(conn, args.procedure)
    if not steps:
        print("登録済みの業務手順がありません。先に業務手順のJSONを登録してください。")
        return 0
    current = None
    stumbles: dict = {}
    for s in steps:
        if s["procedure_id"] != current:
            current = s["procedure_id"]
            print(f"\n{current}　{s['procedure_name']}")
            stumbles = queries.stumbles_by_step(conn, current)
        print(f"  {s['step_id']}  {s['step_order']}. {s['title']}")
        for sp in stumbles.get(s["step_id"], []):
            print(f"      {sp['stumble_id']}  {sp['observed_behavior']}")
    print()
    conn.close()
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    failed = False
    for path in _json_files(args.paths):
        try:
            items = parse_items(path.read_text(encoding="utf-8-sig"))
        except RegistrationError as exc:
            print(f"✕ {path.name}：{exc}")
            failed = True
            continue
        for i, item in enumerate(items, start=1):
            errors = validate_payload(item)
            tag = path.name + (f"（{i}件目）" if len(items) > 1 else "")
            if errors:
                failed = True
                print(f"✕ {tag}")
                for e in errors:
                    print(f"    - {e}")
            else:
                print(f"○ {tag}：{item['kind']} として形式は正しいです")
    print("（工程IDなどの参照先は、登録時に確認します）")
    return 1 if failed else 0


def _register_paths(args: argparse.Namespace, paths: list[Path], folders: Folders | None) -> int:
    files = _json_files(paths)
    if not files:
        print("登録するJSONファイルがありません。")
        return 0
    conn = connect(args.db)
    had_error = False
    for f in files:
        report = register_file(conn, f, folders=folders)
        _print_report(report)
        had_error |= report.status == "error"
    conn.close()
    return 1 if had_error else 0


def cmd_add(args: argparse.Namespace) -> int:
    return _register_paths(args, args.paths, None)


def cmd_inbox(args: argparse.Namespace) -> int:
    folders = DEFAULT_FOLDERS
    folders.ensure()
    if not args.watch:
        return _register_paths(args, [folders.inbox], folders)

    print(f"inbox/ を見張っています（{args.interval}秒ごと）。終了は Ctrl+C")
    try:
        while True:
            ready = [
                f for f in _json_files([folders.inbox])
                if time.time() - f.stat().st_mtime >= 1.0  # 書き込み途中のファイルを避ける
            ]
            if ready:
                _register_paths(args, ready, folders)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n見張りを終了しました。")
    return 0


def cmd_export_map(args: argparse.Namespace) -> int:
    conn = connect(args.db)
    try:
        text = queries.map_markdown(conn, args.procedure)
    except KeyError:
        print(f"業務 {args.procedure} は未登録です。", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"書き出しました：{args.output}")
    else:
        print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="業務手順×つまずきマップ キット：JSON登録スクリプト",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--db", type=Path, default=None, help="DBファイル（省略時 data/ojt_kit.sqlite3）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="DBとフォルダを用意する").set_defaults(func=cmd_init)

    p = sub.add_parser("list-steps", help="工程ID・つまずきIDの一覧")
    p.add_argument("procedure", nargs="?", help="業務ID（省略時はすべて）")
    p.set_defaults(func=cmd_list_steps)

    p = sub.add_parser("validate", help="形式の検証だけを行う")
    p.add_argument("paths", nargs="+", type=Path)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("add", help="ファイルを登録する（ファイルは動かさない）")
    p.add_argument("paths", nargs="+", type=Path)
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("inbox", help="inbox/ のJSONを登録する")
    p.add_argument("--watch", action="store_true", help="見張り続けて自動で登録する")
    p.add_argument("--interval", type=float, default=5.0, help="見張りの間隔（秒）")
    p.set_defaults(func=cmd_inbox)

    p = sub.add_parser("export-map", help="つまずきマップ付き手順書をMarkdownで書き出す")
    p.add_argument("procedure", help="業務ID（例：P-OPEN）")
    p.add_argument("-o", "--output", help="出力先ファイル（省略時は画面に表示）")
    p.set_defaults(func=cmd_export_map)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
