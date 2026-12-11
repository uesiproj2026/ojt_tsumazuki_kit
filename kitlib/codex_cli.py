"""Codex CLI との対話。検証済みの下書きだけをアプリ側で保存する。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from .claude_cli import Event
from .paths import DEFAULT_DRAFTS, KIT_ROOT
from .registry import RegistrationError, parse_items
from .validation import load_schema, validate_payload


def find_codex() -> str | None:
    return shutil.which(os.environ.get("OJT_KIT_CODEX_BIN") or "codex")


def run_turn(message: str, history: list[dict], catalog: list[dict], *, drafts: Path = DEFAULT_DRAFTS) -> Iterator[Event]:
    binary = find_codex()
    if not binary:
        raise FileNotFoundError("Codex CLI（codex）が見つかりません")
    prompt_dir = KIT_ROOT / "prompts"
    manual = (KIT_ROOT / "manual" / "ojt_manual.md").read_text(encoding="utf-8")
    schemas = [load_schema(kind) for kind in ("procedure", "stumble_point", "ojt_record_draft")]
    prompt = manual + """
# 閲覧アプリでの対話
不足する項目を一問ずつ聞き、全項目がそろったら要約して事業者に確定を求める。
既存業務の改訂では version を上げて工程IDを引き継ぐ。新規業務のIDは事業者と決める。
既存の工程とつまずきには選択中の業務のIDを使う。他業務の場合は画面での業務選択を案内する。
登録済み業務と会話履歴はアプリが次のJSONで渡す。空なら新規業務から始める。
利用者にコマンド実行や一覧の貼り付けを求めない。外部ツールやファイル操作は不要。
message に日本語の返答、draft_json に null を返す。事業者が内容を確認して確定したときのみ、
draft_json に確定した下書きのJSON文字列を入れる。画面で登録するまでは登録済みと伝えない。
""" + json.dumps({"下書きの形式": schemas, "選択中の業務": catalog, "会話履歴": history,
                  "今回の発言": message}, ensure_ascii=False)
    cmd = [binary, "exec", "--ephemeral", "--json", "--ignore-user-config", "--skip-git-repo-check",
           "--sandbox", "read-only", "--disable", "shell_tool", "--disable", "apps",
           "--disable", "plugins", "--disable", "hooks", "-c", 'web_search="disabled"',
           "--output-schema", str(prompt_dir / "codex_reply.schema.json")]
    model = os.environ.get("OJT_KIT_CODEX_MODEL")
    if model:
        cmd.extend(["--model", model])
    with TemporaryDirectory() as cwd:
        output = Path(cwd) / "reply.json"
        try:
            proc = subprocess.run([*cmd, "-o", str(output), "-"], cwd=cwd, input=prompt,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        except subprocess.TimeoutExpired:
            yield Event("result", "Codex CLI が180秒以内に応答しませんでした。", {"is_error": True})
            return
        if proc.returncode or not output.is_file():
            detail = ""
            for line in proc.stdout.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("type") == "turn.failed":
                    detail = event.get("error", {}).get("message", "")
            yield Event("result", detail or proc.stderr.strip()[-600:] or f"Codex CLI 終了コード {proc.returncode}",
                        {"is_error": True})
            return
        try:
            reply = json.loads(output.read_text(encoding="utf-8"))
            if not isinstance(reply, dict) or not isinstance(reply.get("message"), str):
                raise ValueError("返答の message 項目を読めません。")
            raw = reply["draft_json"]
            result = reply["message"]
            if raw is not None:
                if not isinstance(raw, str):
                    raise ValueError("下書きのJSONを読めません。")
                items = parse_items(raw)
                for item in items:
                    if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
                        raise ValueError("下書きの kind を確認してください。")
                    errors = validate_payload(item)
                    if errors:
                        raise ValueError(" ／ ".join(errors))
                    if item["kind"] == "ojt_record":
                        raise ValueError("OJT記録は ojt_record_draft で作成してください。")
                drafts.mkdir(parents=True, exist_ok=True)
                name = f"codex_{uuid4().hex}.json"
                with NamedTemporaryFile(dir=drafts, mode="w", encoding="utf-8", delete=False) as tmp:
                    json.dump(items[0] if len(items) == 1 else items, tmp, ensure_ascii=False, indent=2)
                Path(tmp.name).replace(drafts / name)
                result += f"\n\n下書き {name} を保存しました。内容を確認して登録してください。"
            yield Event("result", result, {"draft_json": raw})
        except (KeyError, ValueError, RegistrationError) as exc:
            yield Event("result", f"返答の形式を確認してください。{exc}", {"is_error": True})
