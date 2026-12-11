"""閲覧アプリの「AIと対話」（Claude Code CLI の呼び出し）の自動テスト。

本物の Claude Code は呼ばない。stream-json を出力する偽の claude を OJT_KIT_CLAUDE_BIN で差し替える。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT_ROOT))

from kitlib import claude_cli  # noqa: E402

DRAFT = json.loads((KIT_ROOT / "examples" / "ojt_record_draft.example.json").read_text(encoding="utf-8"))
SAMPLES = sorted((KIT_ROOT / "examples" / "hoshinami").glob("*.json"))


def fake_claude(tmp_path: Path, draft: dict | None = None) -> Path:
    """受け取った引数を args.json に残し、下書きを書き出したように振る舞う偽の claude。"""
    script = tmp_path / "fake_claude.py"
    script.write_text(
        f"#!{sys.executable}\n"
        + textwrap.dedent(f"""
        import json, os, sys
        from pathlib import Path
        args = sys.argv[1:]
        Path({str(tmp_path / "args.json")!r}).write_text(json.dumps(args, ensure_ascii=False), encoding="utf-8")
        draft = {json.dumps(draft, ensure_ascii=False)!r}
        sid = args[args.index("--session-id" if "--session-id" in args else "--resume") + 1]
        out = lambda d: print(json.dumps(d, ensure_ascii=False), flush=True)
        out({{"type": "system", "subtype": "init", "session_id": sid}})
        if draft != "null" and "--session-id" in args:  # 最初の発言でだけ書き出す
            path = Path(os.environ["OJT_KIT_WORKDIR"]) / "drafts" / "ojt_record_draft_test.json"
            path.write_text(draft, encoding="utf-8")
            out({{"type": "assistant", "message": {{"content": [
                {{"type": "tool_use", "name": "Write", "input": {{"file_path": str(path)}}}}]}}}})
        out({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "下書きを書き出しました"}}]}}}})
        out({{"type": "result", "subtype": "success", "is_error": False, "result": "下書きを書き出しました",
             "session_id": sid, "permission_denials": []}})
        """),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- コマンドの組み立て ---------------------------------------------------------

def test_command_limits_tools_and_registration():
    cmd = claude_cli.build_command("claude", "こんにちは", "abc", resume=False)
    assert cmd[-2:] == ["--", "こんにちは"]
    assert ["--session-id", "abc"] == cmd[cmd.index("--session-id"):cmd.index("--session-id") + 2]
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    allowed = claude_cli.allowed_tools(KIT_ROOT / "drafts", KIT_ROOT)
    assert "Write(./drafts/**)" in allowed
    assert not any("inbox" in r or " add" in r for r in allowed)
    assert "Bash(python tools/register.py inbox:*)" in claude_cli.disallowed_tools()

    resumed = claude_cli.build_command("claude", "続き", "abc", resume=True)
    assert "--resume" in resumed and "--session-id" not in resumed


def test_drafts_outside_kit_use_absolute_rule(tmp_path):
    [write, *_] = claude_cli.allowed_tools(tmp_path / "drafts", KIT_ROOT)
    assert write == f"Write(/{(tmp_path / 'drafts').resolve().as_posix()}/**)"


def test_append_prompt_redirects_to_drafts():
    prompt = claude_cli.append_prompt(KIT_ROOT / "drafts", KIT_ROOT)
    assert "drafts/" in prompt and "inbox` や `add` は実行しない" in prompt


# --- 出力の読み取り ------------------------------------------------------------

def test_parse_line():
    tool = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": "python tools/register.py list-steps"}}]}})
    [ev] = claude_cli.parse_line(tool)
    assert ev.kind == "tool" and "工程とつまずきの一覧" in ev.text
    [ev] = claude_cli.parse_line(json.dumps({"type": "result", "is_error": False, "result": "完了"}))
    assert ev.kind == "result" and ev.text == "完了"
    assert claude_cli.parse_line("Error: something")[0].kind == "log"
    assert claude_cli.parse_line(json.dumps({"type": "rate_limit_event"})) == []


def test_run_turn_with_fake_claude(tmp_path, monkeypatch):
    monkeypatch.setenv("OJT_KIT_WORKDIR", str(tmp_path))
    (tmp_path / "drafts").mkdir()
    events = list(claude_cli.run_turn(
        "記録したい", "sid-1", resume=False, claude=str(fake_claude(tmp_path, DRAFT)), drafts=tmp_path / "drafts",
    ))
    assert [e.kind for e in events] == ["init", "tool", "text", "result"]
    assert events[-1].text == "下書きを書き出しました"
    assert (tmp_path / "drafts" / "ojt_record_draft_test.json").exists()


# --- 画面（Streamlit AppTest） --------------------------------------------------

APP_SCRIPT = """
from streamlit.testing.v1 import AppTest
at = AppTest.from_file("app/streamlit_app.py", default_timeout=30).run()
at.sidebar.radio[0].set_value("AIと対話").run()
assert at.selectbox[0].value == "Codex CLI"
at.selectbox[0].set_value("Claude Code CLI").run()
at.chat_input[0].set_value("今日のOJTを記録したい").run()
assert not at.exception, at.exception
assert any("下書きを書き出しました" in m.value for m in at.markdown)
register = [b for b in at.button if b.label == "登録する"][0]
assert register.disabled  # 確認のチェックを入れるまで登録できない
at.checkbox[0].check().run()
[b for b in at.button if b.label == "登録する"][0].click().run()
assert not at.exception, at.exception
assert any(s.value.startswith("[登録] OJT記録") for s in at.success), [s.value for s in at.success]
assert at.session_state.cli_chats["Claude Code CLI"]["notices"]
at.chat_input[0].set_value("ありがとう").run()
assert not at.session_state.cli_chats["Claude Code CLI"]["notices"]  # 登録の結果は次の発言でAIに伝えた
print("OK")
"""


def test_chat_page_register_draft(tmp_path):
    env = {
        **os.environ,
        "OJT_KIT_DB": str(tmp_path / "app.sqlite3"),
        "OJT_KIT_WORKDIR": str(tmp_path),
        "OJT_KIT_CLAUDE_BIN": str(fake_claude(tmp_path, DRAFT)),
    }
    load = subprocess.run([sys.executable, str(KIT_ROOT / "tools" / "load_sample.py")], env=env,
                          capture_output=True, text=True, encoding="utf-8")
    assert load.returncode == 0, load.stdout + load.stderr

    result = subprocess.run([sys.executable, "-c", APP_SCRIPT], cwd=KIT_ROOT, env=env,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0 and "OK" in result.stdout, result.stdout + result.stderr
    assert not list((tmp_path / "drafts").glob("*.json"))
    assert len(list((tmp_path / "processed").glob("*.json"))) == 1
    args = json.loads((tmp_path / "args.json").read_text(encoding="utf-8"))
    assert "--resume" in args and args[-1].startswith("［画面からのお知らせ］")
