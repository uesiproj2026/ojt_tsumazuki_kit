"""登録処理の自動テスト。キットのフォルダで `python -m pytest` を実行する。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

KIT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT_ROOT))

from kitlib import hoshinami, queries  # noqa: E402
from kitlib.paths import Folders  # noqa: E402
from kitlib.registry import register_file, register_text  # noqa: E402
from kitlib.store import connect  # noqa: E402
from kitlib.validation import validate_payload  # noqa: E402

SAMPLES = sorted((KIT_ROOT / "examples" / "hoshinami").glob("*.json"))
DRAFT = json.loads((KIT_ROOT / "examples" / "ojt_record_draft.example.json").read_text(encoding="utf-8"))
STUMBLES = json.loads((KIT_ROOT / "examples" / "hoshinami" / "02_stumble_points.json").read_text(encoding="utf-8"))
PROCEDURE = json.loads((KIT_ROOT / "examples" / "hoshinami" / "01_procedure_open.json").read_text(encoding="utf-8"))


def reg(conn, obj, source="test"):
    return register_text(conn, json.dumps(obj, ensure_ascii=False), source=source)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "test.sqlite3")
    yield c
    c.close()


@pytest.fixture
def loaded(conn):
    for path in SAMPLES:
        report = register_file(conn, path)
        assert report.status == "ok", [r.line() for r in report.results]
    return conn


# --- サンプル ---------------------------------------------------------------

def test_samples_load(loaded):
    assert queries.counts(loaded) == {"procedures": 8, "steps": 34, "stumble_points": 36, "ojt_records": 19}


def test_full_cafe_map_covers_every_step(loaded):
    assert {p["procedure_id"] for p in queries.list_procedures(loaded)} == set(hoshinami.HOSHINAMI_DAY)
    for pid in hoshinami.HOSHINAMI_DAY:
        steps = queries.list_steps(loaded, pid)
        points = queries.stumbles_by_step(loaded, pid)
        assert set(points) == {s["step_id"] for s in steps}
        assert queries.list_records(loaded, pid)
    assert not loaded.execute("PRAGMA foreign_key_check").fetchall()


def test_reregistering_samples_is_skipped(loaded):
    for path in SAMPLES:
        report = register_file(loaded, path)
        assert {r.status for r in report.results} == {"duplicate"}
    assert queries.counts(loaded)["ojt_records"] == 19


def test_ojt_records_have_no_person_field(loaded):
    columns = {r["name"] for r in loaded.execute("PRAGMA table_info(ojt_records)")}
    assert not any("trainee" in c for c in columns)
    tables = {r["name"] for r in loaded.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "trainees" not in tables


# --- OJT記録 ----------------------------------------------------------------

def test_draft_gets_id_and_today(loaded):
    [result] = reg(loaded, DRAFT)
    assert result.status == "registered"
    assert re.match(r"^OJT-\d{8}-[A-Z0-9]{6}$", result.object_id)
    row = loaded.execute("SELECT * FROM ojt_records WHERE record_id = ?", (result.object_id,)).fetchone()
    assert row["record_date"] == date.today().isoformat()
    assert row["stumble_id"] == "SP-Q6PL5V"
    stored = json.loads(row["json"])
    assert stored["kind"] == "ojt_record"
    assert validate_payload(stored) == []


def test_draft_with_record_date(loaded):
    [result] = reg(loaded, {**DRAFT, "record_date": "2026-10-19"})
    assert result.status == "registered"
    assert result.object_id.startswith("OJT-20261019-")


def test_future_date_is_rejected(loaded):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    [result] = reg(loaded, {**DRAFT, "record_date": tomorrow})
    assert result.status == "error" and "未来" in result.message


def test_person_field_is_rejected(loaded):
    [result] = reg(loaded, {**DRAFT, "trainee_name": "山田"})
    assert result.status == "error" and "定義にない項目" in result.message


def test_unknown_step_is_rejected(loaded):
    draft = {k: v for k, v in DRAFT.items() if k != "stumble_id"}
    [result] = reg(loaded, {**draft, "step_id": "P-OPEN-S99"})
    assert result.status == "error" and "list-steps" in result.message


def test_stumble_must_match_step(loaded):
    [result] = reg(loaded, {**DRAFT, "step_id": "P-OPEN-S03"})  # SP-Q6PL5V は S04 のつまずき
    assert result.status == "error" and "P-OPEN-S04" in result.message


def test_unmapped_record_appears_as_candidate(loaded):
    uncl = queries.unclassified_by_step(loaded, "P-OPEN")
    assert len(uncl["P-OPEN-S07"]) == 1


# --- つまずきポイント --------------------------------------------------------

def test_new_stumble_gets_id(loaded):
    new = {
        "kind": "stumble_point", "schema_version": "1.0", "step_id": "P-OPEN-S08",
        "observed_behavior": "お手洗いのハンドソープの残量を見ずに、営業中の札を出していた。",
        "impact": "衛生", "hypotheses": [], "check_question": "札を出す前に、お手洗いで何を見る？",
        "mentor_prompts": ["ハンドソープ、あと何回分ありそう？"],
        "coaching_steps": ["チェック表のお手洗いの欄を読んでもらう。", "残量を見て、少なければ補充してもらう。"],
        "success_criterion": "札を出す前に、ハンドソープとペーパーの残量を確かめられる。",
        "source": "事業者の聞き取り",
    }
    [result] = reg(loaded, new)
    assert result.status == "registered" and re.match(r"^SP-[A-Z0-9]{6}$", result.object_id)


def test_same_behavior_without_id_is_blocked(loaded):
    copy = {k: v for k, v in STUMBLES[1].items() if k != "stumble_id"}
    copy["mentor_prompts"] = ["温度計、どこにあったっけ？"]
    [result] = reg(loaded, copy)
    assert result.status == "error" and "SP-K7RM2Q" in result.message


def test_update_stumble_with_id(loaded):
    updated = {**STUMBLES[1], "mentor_prompts": ["温度計、どこにあったっけ？"]}
    [result] = reg(loaded, updated)
    assert result.status == "updated"
    sp = queries.stumbles_by_step(loaded, "P-OPEN")["P-OPEN-S03"]
    assert any(s["mentor_prompts"] == ["温度計、どこにあったっけ？"] for s in sp)


# --- 業務手順 ----------------------------------------------------------------

def test_procedure_change_needs_new_version(loaded):
    changed = json.loads(json.dumps(PROCEDURE))
    changed["purpose"] = "変更した目的"
    [result] = reg(loaded, changed)
    assert result.status == "error" and "version" in result.message
    changed["version"] = 2
    [result] = reg(loaded, changed)
    assert result.status == "updated"


def test_cannot_remove_step_in_use(loaded):
    changed = json.loads(json.dumps(PROCEDURE))
    changed["version"] = 2
    changed["steps"] = [s for s in changed["steps"] if s["step_id"] != "P-OPEN-S03"]
    [result] = reg(loaded, changed)
    assert result.status == "error" and "P-OPEN-S03" in result.message


def test_step_id_must_start_with_procedure_id(conn):
    bad = json.loads(json.dumps(PROCEDURE))
    bad["steps"][0]["step_id"] = "P-OTHER-S01"
    [result] = reg(conn, bad)
    assert result.status == "error" and "業務ID" in result.message


# --- ファイル単位 -------------------------------------------------------------

def test_array_is_all_or_nothing(loaded):
    good = {**DRAFT, "record_date": "2026-10-18"}
    bad = {**DRAFT, "proficiency_level": 5}
    [result] = register_text(loaded, json.dumps([good, bad], ensure_ascii=False), source="t")
    assert result.status == "error" and result.message.startswith("2件目")
    assert queries.counts(loaded)["ojt_records"] == 19


def test_code_fence_and_bom_are_accepted(loaded):
    text = "﻿```json\n" + json.dumps(DRAFT, ensure_ascii=False) + "\n```"
    [result] = register_text(loaded, text, source="t")
    assert result.status == "registered"


def test_japanese_error_messages():
    errors = validate_payload({"kind": "ojt_record_draft", "schema_version": "1.0"})
    assert any("必須項目がありません" in e for e in errors)


def test_files_are_moved(loaded, tmp_path):
    folders = Folders.under(tmp_path / "work")
    folders.ensure()
    ok = folders.inbox / "ok.json"
    ok.write_text(json.dumps(DRAFT, ensure_ascii=False), encoding="utf-8")
    ng = folders.inbox / "ng.json"
    ng.write_text("{ not json", encoding="utf-8")
    assert register_file(loaded, ok, folders=folders).moved_to.parent == folders.processed
    report = register_file(loaded, ng, folders=folders)
    assert report.moved_to.parent == folders.failed
    assert list(folders.failed.glob("*.error.txt"))


def test_map_markdown(loaded):
    md = queries.map_markdown(loaded, "P-OPEN")
    assert "## 3. ドリップ用のお湯と器具の準備" in md
    assert "働きかけのあとの習熟度**：1が2件・2が1件・3が1件" in md


# --- 登録スクリプト（CLI） ------------------------------------------------------

def test_cli_inbox(tmp_path):
    env = {**os.environ, "OJT_KIT_DB": str(tmp_path / "cli.sqlite3"), "OJT_KIT_WORKDIR": str(tmp_path)}
    script = str(KIT_ROOT / "tools" / "register.py")
    run = lambda *a: subprocess.run([sys.executable, script, *a], env=env, capture_output=True, text=True, encoding="utf-8")  # noqa: E731

    assert run("init").returncode == 0
    inbox = tmp_path / "inbox"
    for path in SAMPLES:
        (inbox / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    result = run("inbox")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[登録] 業務手順 P-OPEN" in result.stdout
    assert not list(inbox.glob("*.json"))
    assert len(list((tmp_path / "processed").glob("*.json"))) == len(SAMPLES)

    (inbox / "bad.json").write_text(json.dumps({**DRAFT, "step_id": "P-OPEN-S99"}), encoding="utf-8")
    result = run("inbox")
    assert result.returncode == 1 and "[エラー]" in result.stdout

    listing = run("list-steps")
    assert "P-OPEN-S03" in listing.stdout and "SP-K7RM2Q" in listing.stdout
