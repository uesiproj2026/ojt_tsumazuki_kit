"""閲覧用の読み出し（Streamlitアプリと、登録スクリプトの list-steps / export-map が使う）。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

PROFICIENCY_LABELS = {
    0: "0：説明を受けても作業が進まなかった",
    1: "1：先輩が手順を示せば完了できた",
    2: "2：自分で完了したが抜け・確認漏れがあった",
    3: "3：理由を示しながら自分で完了できた",
}


def list_procedures(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT procedure_id, name, version, updated_at FROM procedures ORDER BY procedure_id"
    ).fetchall()
    return [dict(r) for r in rows]


def get_procedure(conn: sqlite3.Connection, procedure_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT json FROM procedures WHERE procedure_id = ?", (procedure_id,)).fetchone()
    return json.loads(row["json"]) if row else None


def list_steps(conn: sqlite3.Connection, procedure_id: str | None = None) -> list[dict[str, Any]]:
    sql = (
        "SELECT s.step_id, s.step_order, s.title, s.json, p.procedure_id, p.name AS procedure_name"
        " FROM steps s JOIN procedures p ON p.procedure_id = s.procedure_id"
    )
    params: tuple[Any, ...] = ()
    if procedure_id:
        sql += " WHERE p.procedure_id = ?"
        params = (procedure_id,)
    sql += " ORDER BY p.procedure_id, s.step_order"
    out = []
    for r in conn.execute(sql, params):
        d = dict(r)
        d["detail"] = json.loads(d.pop("json"))
        out.append(d)
    return out


def _level_counts(conn: sqlite3.Connection) -> dict[str, dict[int, int]]:
    """つまずきIDごとの、働きかけのあとの習熟度の件数。"""
    out: dict[str, dict[int, int]] = {}
    for r in conn.execute(
        "SELECT stumble_id, proficiency_level, COUNT(*) AS n FROM ojt_records"
        " WHERE stumble_id IS NOT NULL GROUP BY stumble_id, proficiency_level"
    ):
        out.setdefault(r["stumble_id"], {})[r["proficiency_level"]] = r["n"]
    return out


def level_summary(levels: dict[int, int]) -> str:
    """{1: 2, 3: 1} → 「1が2件・3が1件」"""
    return "・".join(f"{k}が{v}件" for k, v in sorted(levels.items()))


def stumbles_by_step(conn: sqlite3.Connection, procedure_id: str) -> dict[str, list[dict[str, Any]]]:
    """工程IDごとの、つまずきポイント（OJT記録の件数・習熟度の内訳つき）。"""
    rows = conn.execute(
        "SELECT m.step_id, m.stumble_id, m.record_count, m.last_seen, sp.json"
        " FROM v_stumble_map m JOIN stumble_points sp ON sp.stumble_id = m.stumble_id"
        " WHERE m.procedure_id = ?"
        " ORDER BY m.step_order, m.record_count DESC, m.stumble_id",
        (procedure_id,),
    ).fetchall()
    levels = _level_counts(conn)
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        item = json.loads(r["json"])
        item.update(
            record_count=r["record_count"],
            last_seen=r["last_seen"],
            levels=levels.get(r["stumble_id"], {}),
        )
        out.setdefault(r["step_id"], []).append(item)
    return out


def unclassified_by_step(conn: sqlite3.Connection, procedure_id: str) -> dict[str, list[dict[str, Any]]]:
    """マップに未登録のつまずき（OJT記録のうち stumble_id がないもの）。"""
    rows = conn.execute(
        "SELECT u.step_id, u.json FROM v_unclassified_records u"
        " JOIN steps s ON s.step_id = u.step_id WHERE s.procedure_id = ?"
        " ORDER BY u.record_date DESC",
        (procedure_id,),
    ).fetchall()
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["step_id"], []).append(json.loads(r["json"]))
    return out


def list_records(
    conn: sqlite3.Connection, procedure_id: str, step_id: str | None = None
) -> list[dict[str, Any]]:
    """OJT記録の一覧（新しい順）。誰の記録かは持たない。"""
    sql = (
        "SELECT r.json, s.title AS step_title, s.step_order FROM ojt_records r"
        " JOIN steps s ON s.step_id = r.step_id WHERE s.procedure_id = ?"
    )
    params: list[Any] = [procedure_id]
    if step_id:
        sql += " AND r.step_id = ?"
        params.append(step_id)
    sql += " ORDER BY r.record_date DESC, r.registered_at DESC"
    out = []
    for r in conn.execute(sql, params):
        d = json.loads(r["json"])
        d["step_title"] = r["step_title"]
        d["step_order"] = r["step_order"]
        out.append(d)
    return out


def records_per_step(conn: sqlite3.Connection, procedure_id: str) -> list[dict[str, Any]]:
    """工程ごとのOJT記録の件数（マップ登録済み・未登録の内訳）。"""
    rows = conn.execute(
        "SELECT s.step_order, s.title,"
        " SUM(CASE WHEN r.stumble_id IS NOT NULL THEN 1 ELSE 0 END) AS mapped,"
        " SUM(CASE WHEN r.record_id IS NOT NULL AND r.stumble_id IS NULL THEN 1 ELSE 0 END) AS unmapped"
        " FROM steps s LEFT JOIN ojt_records r ON r.step_id = s.step_id"
        " WHERE s.procedure_id = ? GROUP BY s.step_id ORDER BY s.step_order",
        (procedure_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def registration_log(conn: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT logged_at, source, kind, status, object_id, message FROM registration_log"
        " ORDER BY log_id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("procedures", "steps", "stumble_points", "ojt_records")
    }


def map_markdown(conn: sqlite3.Connection, procedure_id: str) -> str:
    """つまずきマップ付きの手順書をMarkdownで作る（新人研修キットとして配布・印刷する用）。"""
    proc = get_procedure(conn, procedure_id)
    if proc is None:
        raise KeyError(procedure_id)
    stumbles = stumbles_by_step(conn, procedure_id)

    lines = [f"# {proc['name']}　手順書とつまずきマップ（v{proc['version']}）", ""]
    lines.append(f"**目的**：{proc['purpose']}  ")
    if proc.get("timing"):
        lines.append(f"**時間帯**：{proc['timing']}  ")
    if proc.get("inputs"):
        lines.append(f"**使うもの**：{'、'.join(proc['inputs'])}  ")
    lines.append(f"**終わったときの状態**：{'、'.join(proc['outputs'])}")
    lines.append("")

    for step in sorted(proc["steps"], key=lambda s: s["order"]):
        lines.append(f"## {step['order']}. {step['title']}（{step['step_id']}）")
        lines.append("")
        for i, action in enumerate(step["actions"], start=1):
            lines.append(f"{i}. {action}")
        lines.append("")
        if step.get("decision_criteria"):
            lines.append("**判断の基準**")
            lines += [f"- {c}" for c in step["decision_criteria"]]
            lines.append("")
        lines.append(f"**完了の条件**：{step['done_criterion']}")
        lines.append("")
        if step.get("cautions"):
            lines.append("**注意**")
            lines += [f"- {c}" for c in step["cautions"]]
            lines.append("")
        if step.get("ai_assist"):
            a = step["ai_assist"]
            lines.append(f"**AIに任せる作業**：{a['task']}（入力：{a['input']} → 出力：{a['output']}）  ")
            lines.append(f"**使う前に人が確認すること**：{a['human_check']}")
            lines.append("")
        for sp in stumbles.get(step["step_id"], []):
            seen = f"、OJT記録{sp['record_count']}件" if sp["record_count"] else ""
            lines.append(f"### つまずき：{sp['observed_behavior']}")
            lines.append(f"（{sp['stumble_id']}・影響：{sp['impact']}{seen}）")
            lines.append("")
            lines.append(f"- **先に聞く問い**：{sp['check_question']}")
            if sp["hypotheses"]:
                lines.append(f"- **想定される原因（仮説）**：{' ／ '.join(sp['hypotheses'])}")
            lines.append(f"- **先輩の声かけ**：{' ／ '.join(sp['mentor_prompts'])}")
            lines.append("- **立て直しの手順**")
            lines += [f"    {i}. {c}" for i, c in enumerate(sp["coaching_steps"], start=1)]
            lines.append(f"- **乗り越えた目安**：{sp['success_criterion']}")
            if sp["levels"]:
                lines.append(f"- **働きかけのあとの習熟度**：{level_summary(sp['levels'])}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
