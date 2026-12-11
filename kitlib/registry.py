"""JSONをSQLiteへ登録する処理。

登録の流れ
1. ファイルを読み、JSONを取り出す（```json で囲まれていても可）
2. kind ごとのスキーマで検証する
3. 工程IDなどの参照先がDBにあるか、内容が重複していないかを確認する
4. 1ファイルを1トランザクションで登録する（1件でも失敗したら全件取り消す）
5. 結果を registration_log に残し、必要ならファイルを processed / failed へ移す

OJT記録は誰のつまずきかを記録しない。下書きには記録IDと日付だけを付けて確定版にする。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from .paths import Folders
from .store import content_hash, new_suffix, now_iso, to_json
from .validation import KIND_LABELS, validate_payload

STATUS_LABELS = {
    "registered": "登録",
    "updated": "更新",
    "duplicate": "登録済みのためスキップ",
    "error": "エラー",
}


class RegistrationError(Exception):
    """登録できない理由。メッセージはそのまま利用者に見せる。"""


@dataclass
class Result:
    status: str
    kind: str | None = None
    object_id: str | None = None
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status != "error"

    def line(self) -> str:
        label = KIND_LABELS.get(self.kind or "", self.kind or "-")
        oid = f" {self.object_id}" if self.object_id else ""
        msg = f"：{self.message}" if self.message else ""
        return f"[{STATUS_LABELS[self.status]}] {label}{oid}{msg}"


@dataclass
class FileReport:
    source: str
    results: list[Result] = field(default_factory=list)
    moved_to: Path | None = None

    @property
    def status(self) -> str:
        return "error" if any(r.status == "error" for r in self.results) else "ok"


# ---------------------------------------------------------------------------
# JSONの取り出し
# ---------------------------------------------------------------------------

def extract_json_text(text: str) -> str:
    """AIが ```json ～ ``` で囲んで出力した場合に、中身だけを取り出す。"""
    stripped = text.strip().lstrip("﻿")
    fence = re.match(r"^```[a-zA-Z]*\s*\n(.*)\n```$", stripped, re.DOTALL)
    return fence.group(1) if fence else stripped


def parse_items(text: str) -> list[Any]:
    try:
        data = json.loads(extract_json_text(text))
    except json.JSONDecodeError as exc:
        raise RegistrationError(
            f"JSONとして読めません（{exc.lineno}行目 {exc.colno}文字目：{exc.msg}）"
        ) from exc
    items = data if isinstance(data, list) else [data]
    if not items:
        raise RegistrationError("登録するデータが空です")
    return items


# ---------------------------------------------------------------------------
# 種類ごとの登録
# ---------------------------------------------------------------------------

def _require_step(conn: sqlite3.Connection, step_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM steps WHERE step_id = ?", (step_id,)).fetchone()
    if row is None:
        raise RegistrationError(
            f"工程 {step_id} は未登録です。`python tools/register.py list-steps` で工程IDを確認してください"
        )
    return row


def _register_procedure(conn: sqlite3.Connection, p: dict[str, Any]) -> Result:
    pid = p["procedure_id"]
    steps = p["steps"]
    ids = [s["step_id"] for s in steps]
    orders = [s["order"] for s in steps]

    wrong_prefix = [sid for sid in ids if not sid.startswith(f"{pid}-S")]
    if wrong_prefix:
        raise RegistrationError(
            f"工程IDは {pid}-S01 のように業務IDで始めてください：{', '.join(wrong_prefix)}"
        )
    if len(set(ids)) != len(ids):
        raise RegistrationError("同じ工程IDが2回以上使われています")
    if len(set(orders)) != len(orders):
        raise RegistrationError("同じ order（工程の順番）が2回以上使われています")

    h = content_hash(p)
    now = now_iso()
    row = conn.execute(
        "SELECT version, content_hash FROM procedures WHERE procedure_id = ?", (pid,)
    ).fetchone()

    if row is not None and row["content_hash"] == h:
        return Result("duplicate", "procedure", pid, "同じ内容が登録済みです")

    if row is not None and p["version"] <= row["version"]:
        raise RegistrationError(
            f"{pid} は v{row['version']} が登録済みです。"
            f"内容を変える場合は version を {row['version'] + 1} 以上にしてください"
        )

    if row is None:
        conn.execute(
            "INSERT INTO procedures (procedure_id, name, purpose, version, json, content_hash,"
            " registered_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, p["name"], p["purpose"], p["version"], to_json(p), h, now, now),
        )
        status = "registered"
    else:
        existing = {
            r["step_id"]
            for r in conn.execute("SELECT step_id FROM steps WHERE procedure_id = ?", (pid,))
        }
        for removed in sorted(existing - set(ids)):
            used = conn.execute(
                "SELECT (SELECT COUNT(*) FROM stumble_points WHERE step_id = ?)"
                " + (SELECT COUNT(*) FROM ojt_records WHERE step_id = ?)",
                (removed, removed),
            ).fetchone()[0]
            if used:
                raise RegistrationError(
                    f"工程 {removed} には、つまずきやOJT記録がひも付いているため削除できません。"
                    "工程IDを残したまま内容を書き換えてください"
                )
            conn.execute("DELETE FROM steps WHERE step_id = ?", (removed,))
        conn.execute(
            "UPDATE procedures SET name = ?, purpose = ?, version = ?, json = ?,"
            " content_hash = ?, updated_at = ? WHERE procedure_id = ?",
            (p["name"], p["purpose"], p["version"], to_json(p), h, now, pid),
        )
        status = "updated"

    for s in steps:
        conn.execute(
            "INSERT INTO steps (step_id, procedure_id, step_order, title, json)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(step_id) DO UPDATE SET step_order = excluded.step_order,"
            " title = excluded.title, json = excluded.json",
            (s["step_id"], pid, s["order"], s["title"], to_json(s)),
        )
    return Result(status, "procedure", pid, f"{p['name']}（v{p['version']}、{len(steps)}工程）")


def _normalize(text: str) -> str:
    return re.sub(r"[\s。、，．,.]", "", text)


def _register_stumble(conn: sqlite3.Connection, sp: dict[str, Any]) -> Result:
    _require_step(conn, sp["step_id"])
    body = {k: v for k, v in sp.items() if k != "stumble_id"}
    h = content_hash(body)
    now = now_iso()

    same = conn.execute(
        "SELECT stumble_id FROM stumble_points WHERE content_hash = ?", (h,)
    ).fetchone()
    if same is not None:
        return Result("duplicate", "stumble_point", same["stumble_id"], "同じ内容が登録済みです")

    sid = sp.get("stumble_id")
    exists = (
        conn.execute("SELECT 1 FROM stumble_points WHERE stumble_id = ?", (sid,)).fetchone()
        if sid
        else None
    )

    if not exists:
        # 同じ工程に、同じ記述のつまずきが別IDで既にないか（AIの出し直しによる二重登録を防ぐ）
        target = _normalize(sp["observed_behavior"])
        for r in conn.execute(
            "SELECT stumble_id, observed_behavior FROM stumble_points WHERE step_id = ?",
            (sp["step_id"],),
        ):
            if _normalize(r["observed_behavior"]) == target:
                raise RegistrationError(
                    f"同じ工程に同じ記述のつまずき（{r['stumble_id']}）があります。"
                    f"内容を更新する場合は \"stumble_id\": \"{r['stumble_id']}\" を加えてください"
                )

    if exists:
        old_step = conn.execute(
            "SELECT step_id FROM stumble_points WHERE stumble_id = ?", (sid,)
        ).fetchone()["step_id"]
        if old_step != sp["step_id"] and conn.execute(
            "SELECT 1 FROM ojt_records WHERE stumble_id = ?", (sid,)
        ).fetchone():
            raise RegistrationError(
                f"{sid} にはOJT記録がひも付いているため、工程（{old_step}）は変えられません。"
                "別の工程のつまずきとして新しく登録してください"
            )
        stored = {"stumble_id": sid, **body}
        conn.execute(
            "UPDATE stumble_points SET step_id = ?, observed_behavior = ?, impact = ?, source = ?,"
            " json = ?, content_hash = ?, updated_at = ? WHERE stumble_id = ?",
            (sp["step_id"], sp["observed_behavior"], sp["impact"], sp["source"],
             to_json(stored), h, now, sid),
        )
        return Result("updated", "stumble_point", sid, sp["observed_behavior"][:40])

    if not sid:
        while True:
            sid = f"SP-{new_suffix()}"
            if not conn.execute(
                "SELECT 1 FROM stumble_points WHERE stumble_id = ?", (sid,)
            ).fetchone():
                break
    stored = {"stumble_id": sid, **body}
    conn.execute(
        "INSERT INTO stumble_points (stumble_id, step_id, observed_behavior, impact, source, json,"
        " content_hash, registered_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, sp["step_id"], sp["observed_behavior"], sp["impact"], sp["source"],
         to_json(stored), h, now, now),
    )
    return Result("registered", "stumble_point", sid, sp["observed_behavior"][:40])


def _check_ojt_refs(conn: sqlite3.Connection, step_id: str, stumble_id: str | None) -> None:
    """OJT記録の工程IDと、つまずきIDが登録済みで、互いに合っているかを確認する。"""
    _require_step(conn, step_id)
    if not stumble_id:
        return
    sp = conn.execute(
        "SELECT step_id FROM stumble_points WHERE stumble_id = ?", (stumble_id,)
    ).fetchone()
    if sp is None:
        raise RegistrationError(
            f"つまずき {stumble_id} は未登録です。マップにないつまずきなら stumble_id を省いてください"
        )
    if sp["step_id"] != step_id:
        raise RegistrationError(
            f"つまずき {stumble_id} は工程 {sp['step_id']} のものです。step_id と合わせてください"
        )


def _register_ojt(conn: sqlite3.Connection, payload: dict[str, Any]) -> Result:
    if payload["kind"] == "ojt_record_draft":
        record_date = payload.get("record_date") or date.today().isoformat()
        body = {
            k: v for k, v in payload.items() if k not in ("kind", "schema_version", "record_date")
        }
        record = {
            "kind": "ojt_record",
            "schema_version": "1.0",
            "record_id": f"OJT-{record_date.replace('-', '')}-{new_suffix()}",
            "record_date": record_date,
            **body,
        }
    else:
        record = dict(payload)

    errors = validate_payload(record, "ojt_record")
    if errors:
        raise RegistrationError("確定版の形式に合いません：" + " / ".join(errors))
    if date.fromisoformat(record["record_date"]) > date.today():
        raise RegistrationError(f"未来の日付は登録できません（{record['record_date']}）")
    _check_ojt_refs(conn, record["step_id"], record.get("stumble_id"))

    h = content_hash({k: v for k, v in record.items() if k != "record_id"})
    dup = conn.execute("SELECT record_id FROM ojt_records WHERE content_hash = ?", (h,)).fetchone()
    if dup is not None:
        return Result("duplicate", "ojt_record", dup["record_id"], "同じ日に同じ内容が登録済みです")
    if conn.execute(
        "SELECT 1 FROM ojt_records WHERE record_id = ?", (record["record_id"],)
    ).fetchone():
        raise RegistrationError(f"記録ID {record['record_id']} は別の内容で登録済みです")

    conn.execute(
        "INSERT INTO ojt_records (record_id, record_date, step_id, stumble_id, proficiency_level,"
        " json, content_hash, registered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (record["record_id"], record["record_date"], record["step_id"], record.get("stumble_id"),
         record["proficiency_level"], to_json(record), h, now_iso()),
    )
    where = record.get("stumble_id") or "マップ未登録"
    return Result(
        "registered", "ojt_record", record["record_id"],
        f"{record['record_date']} / {record['step_id']} / {where}",
    )


def register_payload(conn: sqlite3.Connection, payload: Any) -> Result:
    """1件を検証して登録する。トランザクションの管理は呼び出し側が行う。"""
    errors = validate_payload(payload)
    if errors:
        kind = payload.get("kind") if isinstance(payload, dict) else None
        label = KIND_LABELS.get(kind) if isinstance(kind, str) else None
        prefix = f"{label}の検証に失敗：" if label else ""
        raise RegistrationError(prefix + " / ".join(errors))
    kind = payload["kind"]
    if kind == "procedure":
        return _register_procedure(conn, payload)
    if kind == "stumble_point":
        return _register_stumble(conn, payload)
    return _register_ojt(conn, payload)


# ---------------------------------------------------------------------------
# ファイル単位の登録
# ---------------------------------------------------------------------------

def _log(conn: sqlite3.Connection, source: str, results: Iterable[Result]) -> None:
    with conn:
        for r in results:
            conn.execute(
                "INSERT INTO registration_log (logged_at, source, kind, status, object_id, message)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (now_iso(), source, r.kind, r.status, r.object_id, r.message),
            )


def register_text(conn: sqlite3.Connection, text: str, *, source: str) -> list[Result]:
    """JSONテキスト（1件または配列）を1トランザクションで登録する。

    配列は先頭から順に登録するため、同じファイルの中で「業務手順 → つまずき → OJT記録」の
    順に並べれば、後の項目は前の項目を参照できる。
    """
    results: list[Result] = []
    try:
        items = parse_items(text)
        with conn:  # 成功ならコミット、例外なら全件ロールバック
            for index, item in enumerate(items, start=1):
                try:
                    results.append(register_payload(conn, item))
                except RegistrationError as exc:
                    prefix = f"{index}件目：" if len(items) > 1 else ""
                    raise RegistrationError(prefix + str(exc)) from exc
    except RegistrationError as exc:
        kind = None
        try:
            first = parse_items(text)[0]
            kind = first.get("kind") if isinstance(first, dict) else None
        except RegistrationError:
            pass
        results = [Result("error", kind, None, str(exc))]
    except sqlite3.DatabaseError as exc:
        results = [Result("error", None, None, f"データベースのエラー：{exc}")]

    _log(conn, source, results)
    return results


def _unique_destination(folder: Path, name: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"{stamp}_{name}"
    n = 2
    while dest.exists():
        dest = folder / f"{stamp}_{n}_{name}"
        n += 1
    return dest


def register_file(
    conn: sqlite3.Connection, path: Path, *, folders: Folders | None = None
) -> FileReport:
    """ファイルを登録する。folders を渡すと、結果に応じて processed / failed へ移動する。"""
    report = FileReport(source=path.name)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        report.results = [Result("error", None, None, f"ファイルを読めません：{exc}")]
        _log(conn, path.name, report.results)
    else:
        report.results = register_text(conn, text, source=path.name)

    if folders is not None:
        folders.ensure()
        target = folders.failed if report.status == "error" else folders.processed
        if path.resolve().parent != target.resolve():
            dest = _unique_destination(target, path.name)
            shutil.move(str(path), dest)
            report.moved_to = dest
            if report.status == "error":
                dest.with_suffix(dest.suffix + ".error.txt").write_text(
                    "\n".join(r.line() for r in report.results) + "\n", encoding="utf-8"
                )
    return report
