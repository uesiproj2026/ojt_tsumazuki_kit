-- 業務手順×つまずきマップ キット：SQLiteスキーマ v1.0
-- 各テーブルは、検索用の列と、登録時のJSON全文（json列）の両方を持つ。
-- OJT記録は誰のつまずきかを記録しない。集計は工程とつまずきポイントの単位で行う。

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- 業務手順書（1業務1行。改訂すると version が上がり、内容が置き換わる）
CREATE TABLE IF NOT EXISTS procedures (
    procedure_id  TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    purpose       TEXT NOT NULL,
    version       INTEGER NOT NULL CHECK (version >= 1),
    json          TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- 工程（手順書の各ステップ）。つまずきとOJT記録はここにひも付く
CREATE TABLE IF NOT EXISTS steps (
    step_id      TEXT PRIMARY KEY,
    procedure_id TEXT NOT NULL REFERENCES procedures(procedure_id),
    step_order   INTEGER NOT NULL,
    title        TEXT NOT NULL,
    json         TEXT NOT NULL
);

-- つまずきポイント（つまずきマップの項目）
CREATE TABLE IF NOT EXISTS stumble_points (
    stumble_id        TEXT PRIMARY KEY,
    step_id           TEXT NOT NULL REFERENCES steps(step_id),
    observed_behavior TEXT NOT NULL,
    impact            TEXT NOT NULL,
    source            TEXT NOT NULL,
    json              TEXT NOT NULL,
    content_hash      TEXT NOT NULL UNIQUE,
    registered_at     TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

-- OJT記録（確定版）。誰のつまずきかは記録しない
CREATE TABLE IF NOT EXISTS ojt_records (
    record_id         TEXT PRIMARY KEY,
    record_date       TEXT NOT NULL,
    step_id           TEXT NOT NULL REFERENCES steps(step_id),
    stumble_id        TEXT REFERENCES stumble_points(stumble_id),
    proficiency_level INTEGER NOT NULL CHECK (proficiency_level BETWEEN 0 AND 3),
    json              TEXT NOT NULL,
    content_hash      TEXT NOT NULL UNIQUE,
    registered_at     TEXT NOT NULL
);

-- 登録の履歴（成功・重複・失敗をすべて残す）
CREATE TABLE IF NOT EXISTS registration_log (
    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at  TEXT NOT NULL,
    source     TEXT NOT NULL,
    kind       TEXT,
    status     TEXT NOT NULL,
    object_id  TEXT,
    message    TEXT
);

CREATE INDEX IF NOT EXISTS idx_steps_procedure ON steps(procedure_id, step_order);
CREATE INDEX IF NOT EXISTS idx_stumble_step ON stumble_points(step_id);
CREATE INDEX IF NOT EXISTS idx_records_step ON ojt_records(step_id, record_date);
CREATE INDEX IF NOT EXISTS idx_records_stumble ON ojt_records(stumble_id);

-- つまずきマップ：工程ごとのつまずきと、OJT記録の件数
CREATE VIEW IF NOT EXISTS v_stumble_map AS
SELECT
    p.procedure_id,
    p.name                 AS procedure_name,
    s.step_id,
    s.step_order,
    s.title                AS step_title,
    sp.stumble_id,
    sp.observed_behavior,
    sp.impact,
    COUNT(r.record_id)     AS record_count,
    MAX(r.record_date)     AS last_seen
FROM steps s
JOIN procedures p          ON p.procedure_id = s.procedure_id
LEFT JOIN stumble_points sp ON sp.step_id = s.step_id
LEFT JOIN ojt_records r     ON r.stumble_id = sp.stumble_id
GROUP BY p.procedure_id, s.step_id, sp.stumble_id;

-- マップ未登録のつまずき（新しいつまずきポイントの候補）
CREATE VIEW IF NOT EXISTS v_unclassified_records AS
SELECT r.record_id, r.record_date, r.step_id, s.title AS step_title,
       r.proficiency_level, r.json
FROM ojt_records r
JOIN steps s ON s.step_id = r.step_id
WHERE r.stumble_id IS NULL;

INSERT OR IGNORE INTO meta (key, value) VALUES ('db_schema_version', '1.0');
