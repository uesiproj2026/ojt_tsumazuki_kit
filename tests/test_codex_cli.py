"""Codex CLI の下書きと、CLI切り替え後の会話の継続を確認する。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kitlib import codex_cli
from kitlib.paths import KIT_ROOT


@pytest.mark.parametrize("bad_reply", ["not json", '{"message":"確認中","draft_json":"{}"}'])
def test_invalid_output_leaves_no_draft(tmp_path, monkeypatch, bad_reply):
    def fake(cmd, **kwargs):
        assert cmd[cmd.index("--sandbox") + 1] == "read-only"
        Path(cmd[cmd.index("-o") + 1]).write_text(bad_reply, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(codex_cli, "find_codex", lambda: "codex")
    monkeypatch.setattr(subprocess, "run", fake)
    [result] = codex_cli.run_turn("確定", [], [], drafts=tmp_path)
    assert result.data["is_error"]
    assert not list(tmp_path.iterdir())


def test_codex_switch_and_register(tmp_path):
    binary = tmp_path / "codex"
    draft = json.loads((KIT_ROOT / "examples/ojt_record_draft.example.json").read_text())
    binary.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
request = sys.stdin.read()
assert "P-OPEN-S03" in request
if '"今回の発言": "確定"' in request:
    assert "どの工程ですか" in request
    reply = dict(message="下書きを作りました", draft_json={json.dumps(draft, ensure_ascii=False)!r})
else:
    reply = dict(message="どの工程ですか", draft_json=None)
Path(sys.argv[sys.argv.index("-o") + 1]).write_text(json.dumps(reply))
""", encoding="utf-8")
    binary.chmod(0o755)
    env = {**os.environ, "OJT_KIT_CODEX_BIN": str(binary), "OJT_KIT_WORKDIR": str(tmp_path),
           "OJT_KIT_DB": str(tmp_path / "test.db")}
    subprocess.run([sys.executable, "tools/load_sample.py"], cwd=KIT_ROOT, env=env, check=True, capture_output=True)
    script = """
from streamlit.testing.v1 import AppTest
from kitlib.store import connect
at = AppTest.from_file("app/streamlit_app.py", default_timeout=20).run()
assert "模擬完全版" in at.title[0].value and len(at.expander) == 8
at.sidebar.radio[0].set_value("AIと対話").run()
assert at.selectbox[0].value == "Codex CLI"
at.chat_input[0].set_value("今日の記録").run()
assert any("どの工程ですか" in m.value for m in at.markdown)
at.selectbox[0].set_value("Claude Code CLI").run()
assert not at.chat_message
at.selectbox[0].set_value("Codex CLI").run()
assert any("どの工程ですか" in m.value for m in at.markdown)
at.chat_input[0].set_value("確定").run()
assert not at.exception, at.exception
assert next(b for b in at.button if b.label == "登録する").disabled
assert connect().execute("SELECT COUNT(*) FROM ojt_records").fetchone()[0] == 19
at.checkbox[0].check().run()
next(b for b in at.button if b.label == "登録する").click().run()
assert not at.exception, at.exception
assert connect().execute("SELECT COUNT(*) FROM ojt_records").fetchone()[0] == 20
"""
    result = subprocess.run([sys.executable, "-c", script], env=env, cwd=KIT_ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
