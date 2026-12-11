"""閲覧アプリから Claude Code CLI を呼び出し、事業者との対話でJSONの下書きを作る。

Claude Code はキットのフォルダで起動するので、CLAUDE.md がそのまま読まれる。
画面から使うときだけ、次の点を追加の指示（APPEND_PROMPT）で読み替える。
- JSONは inbox/ ではなく drafts/ に書き出す
- 登録はしない（事業者が画面で内容を確認し、登録ボタンで kitlib.registry を通す）

Claude Code に許すのは、ファイルの読み取り、drafts/ への書き込み、register.py の
list-steps と validate だけ（それ以外の書き込みやコマンドは許可を求めずに拒否される）。
会話は外部のAIで処理されるため、利用者が別に設定したMCP（メールなど）は読み込ませない。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .paths import DEFAULT_DRAFTS, KIT_ROOT

TOOLS = ["Read", "Glob", "Grep", "Bash", "Write", "Edit"]
REGISTER = "tools/register.py"


def _drafts_rule(drafts: Path, cwd: Path) -> str:
    """drafts/ の書き込み許可のパス表記（作業フォルダからの相対、外なら // で始まる絶対パス）。"""
    try:
        return "./" + drafts.resolve().relative_to(cwd.resolve()).as_posix() + "/**"
    except ValueError:
        return "/" + drafts.resolve().as_posix() + "/**"


def allowed_tools(drafts: Path = DEFAULT_DRAFTS, cwd: Path = KIT_ROOT) -> list[str]:
    rule = _drafts_rule(drafts, cwd)
    rules = [f"Write({rule})", f"Edit({rule})"]
    for py in ("python", "python3"):
        rules += [
            f"Bash({py} {REGISTER} list-steps)",
            f"Bash({py} {REGISTER} list-steps:*)",
            f"Bash({py} {REGISTER} validate:*)",
        ]
    return rules


def disallowed_tools() -> list[str]:
    return [f"Bash({py} {REGISTER} {cmd}:*)" for py in ("python", "python3") for cmd in ("inbox", "add", "init")]


def append_prompt(drafts: Path = DEFAULT_DRAFTS, cwd: Path = KIT_ROOT) -> str:
    try:
        where = drafts.resolve().relative_to(cwd.resolve()).as_posix() + "/"
    except ValueError:
        where = drafts.resolve().as_posix() + "/"
    return f"""\
# 閲覧アプリの「AIと対話」画面から使うときの読み替え

この会話は、閲覧アプリ（Streamlit）の画面を通して事業者と行っています。
CLAUDE.md の手順はそのまま守り、「JSONの書き出しと登録」だけを次のように読み替えてください。

1. 事業者が「確定」「登録して」などと承認したら、JSONを `inbox/` ではなく `{where}` に1つのファイルとして書き出す。
   ファイル名の決め方は CLAUDE.md と同じ（例：`{where}stumble_point_20261021-1530_yuon.json`）。
2. `python {REGISTER} validate {where}<ファイル名>` で形式を確かめ、エラーがあれば同じファイルを直す。
3. `python {REGISTER} inbox` や `add` は実行しない（許可されていません）。
   登録は、事業者が画面の「下書き」欄で内容を確認し、「登録する」ボタンで行う。
   書き出したら「画面の下書き欄で内容を確認し、登録してください」と伝える。
4. 事業者のメッセージの先頭に「［画面からのお知らせ］」がある場合は、画面で行った登録の結果です。
   `[エラー]` なら、メッセージに沿ってJSONを直し、`{where}` に新しいファイルとして書き出し直す。

事業者は画面の文字入力だけで会話しています。コマンドの実行やファイルの操作を事業者に頼まないでください。
返答は画面に表示されるので、Markdownの短い文章と箇条書きで書いてください。
"""


def find_claude() -> str | None:
    """Claude Code CLI の場所。環境変数 OJT_KIT_CLAUDE_BIN があればそちらを使う。"""
    return os.environ.get("OJT_KIT_CLAUDE_BIN") or shutil.which("claude")


def build_command(
    claude: str,
    message: str,
    session_id: str,
    *,
    resume: bool,
    model: str | None = None,
    drafts: Path = DEFAULT_DRAFTS,
    cwd: Path = KIT_ROOT,
) -> list[str]:
    cmd = [
        claude, "-p",
        "--output-format", "stream-json", "--verbose",
        "--resume" if resume else "--session-id", session_id,
        "--permission-mode", "dontAsk",
        "--strict-mcp-config",
        "--tools", *TOOLS,
        "--allowedTools", *allowed_tools(drafts, cwd),
        "--disallowedTools", *disallowed_tools(),
        "--append-system-prompt", append_prompt(drafts, cwd),
    ]
    if model:
        cmd += ["--model", model]
    # 可変長の引数の後に置くとメッセージがツール名として読まれるため、-- で区切る
    return cmd + ["--", message]


def build_env() -> dict[str, str]:
    """Claude Code が実行する `python` が、このアプリと同じPython（venv）になるようにする。"""
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    return env


# ---------------------------------------------------------------------------
# 出力（stream-json）の読み取り
# ---------------------------------------------------------------------------

@dataclass
class Event:
    """Claude Code の出力1行を、画面に出す単位にまとめたもの。

    kind: "init"（会話が始まった） / "tool"（作業中の表示） / "text"（途中の返答）
          / "result"（1回の返答の終わり） / "log"（JSONでない出力。エラーの説明に使う）
    """

    kind: str
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


def describe_tool(name: str, tool_input: dict[str, Any]) -> str:
    """ツールの呼び出しを、事業者に見せる「作業中」の一言にする。"""
    path = tool_input.get("file_path") or tool_input.get("path") or ""
    shown = Path(path).name if path else ""
    if name == "Bash":
        command = tool_input.get("command", "")
        if "list-steps" in command:
            return "登録済みの工程とつまずきの一覧を確認しています"
        if "validate" in command:
            return "下書きの形式を確かめています"
        return f"コマンドを実行しています：{command[:60]}"
    if name in ("Write", "Edit"):
        return f"下書きを書き出しています：{shown}"
    if name == "Read":
        return f"資料を読んでいます：{shown}"
    if name in ("Glob", "Grep"):
        return "資料を探しています"
    return f"{name} を使っています"


def parse_line(line: str) -> list[Event]:
    line = line.strip()
    if not line:
        return []
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        return [Event("log", line)]
    if not isinstance(d, dict):
        return []
    t = d.get("type")
    if t == "system" and d.get("subtype") == "init":
        return [Event("init", data=d)]
    if t == "assistant":
        events = []
        for block in d.get("message", {}).get("content", []):
            if block.get("type") == "tool_use":
                events.append(Event("tool", describe_tool(block.get("name", ""), block.get("input", {})), block))
            elif block.get("type") == "text" and block.get("text", "").strip():
                events.append(Event("text", block["text"]))
        return events
    if t == "result":
        return [Event("result", d.get("result") or "", d)]
    return []


def run_turn(
    message: str,
    session_id: str,
    *,
    resume: bool,
    claude: str | None = None,
    model: str | None = None,
    cwd: Path = KIT_ROOT,
    drafts: Path = DEFAULT_DRAFTS,
) -> Iterator[Event]:
    """1回の発言を Claude Code に渡し、出力を順に返す。

    呼び出し側が途中で止めた場合（画面の再読み込みなど）も、プロセスは必ず終了させる。
    """
    claude = claude or find_claude()
    if not claude:
        raise FileNotFoundError("Claude Code CLI（claude）が見つかりません")
    drafts.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        build_command(claude, message, session_id, resume=resume, model=model, drafts=drafts, cwd=cwd),
        cwd=cwd,
        env=build_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            yield from parse_line(line)
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
