"""業務手順×つまずきマップ キット：閲覧アプリ（Streamlit）

起動（キットのフォルダで実行）：
    streamlit run app/streamlit_app.py

画面
- つまずきマップ：手順書の各工程に、つまずきと立て直し方を重ねて表示する
- OJT記録：工程ごとのつまずきの件数と、記録の一覧（誰のつまずきかは記録しない）
- AIと対話：Codex CLI または Claude Code CLI と対話してJSONの下書きを作り、内容を確認してから登録する
- 登録：inbox のJSONの登録、JSONの貼り付け登録
- 登録ログ：登録の成功・失敗の履歴

登録はすべて kitlib.registry を通る（登録スクリプトと同じ検証）。
"""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

KIT_ROOT = Path(__file__).resolve().parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

from kitlib import KIT_VERSION, claude_cli, codex_cli, hoshinami, queries  # noqa: E402
from kitlib.paths import DEFAULT_DRAFTS, DEFAULT_FOLDERS, default_db_path  # noqa: E402
from kitlib.registry import STATUS_LABELS, RegistrationError, parse_items, register_file, register_text  # noqa: E402
from kitlib.store import connect  # noqa: E402
from kitlib.validation import KIND_LABELS, validate_payload  # noqa: E402

st.set_page_config(page_title="つまずきマップ", page_icon="☕", layout="wide")

IMPACT_COLORS = {"品質": "blue", "衛生": "green", "金銭": "orange", "接客": "violet", "安全": "red", "その他": "gray"}
LEVEL_SHORT = {0: "0 進まなかった", 1: "1 示せば完了", 2: "2 自力・抜けあり", 3: "3 理由つきで自力"}
CHART_COLORS = ["#2a78d6", "#eb6834"]  # マップ登録済み／未登録（色覚の差でも見分けられる組み合わせ）


def badge(label: str, color: str = "gray") -> None:
    if hasattr(st, "badge"):
        st.badge(label, color=color)
    else:  # 古いStreamlitでは文字で表示する
        st.caption(f"［{label}］")


def show_results(results) -> None:
    for r in results:
        text = r.line()
        if r.status == "error":
            st.error(text)
        elif r.status == "duplicate":
            st.info(text)
        else:
            st.success(text)


DB_PATH = default_db_path()
conn = connect(DB_PATH)

# ---------------------------------------------------------------------------
# サイドバー
# ---------------------------------------------------------------------------
st.sidebar.title("☕ つまずきマップ")
page = st.sidebar.radio(
    "画面", ["つまずきマップ", "OJT記録", "AIと対話", "登録", "登録ログ"], label_visibility="collapsed"
)

procedures = queries.list_procedures(conn)
procedure_id = None
if procedures:
    options = {p["procedure_id"]: f"{p['name']}（{p['procedure_id']}・v{p['version']}）" for p in procedures}
    if all(pid in options for pid in hoshinami.HOSHINAMI_DAY):
        options = {**{pid: options[pid] for pid in hoshinami.HOSHINAMI_DAY}, **options}
        if page == "つまずきマップ":
            options = {"all_hoshinami": hoshinami.HOSHINAMI_TITLE, **options}
    procedure_id = st.sidebar.selectbox("業務", list(options), format_func=options.get)

c = queries.counts(conn)
st.sidebar.divider()
st.sidebar.caption(
    f"業務 {c['procedures']}・工程 {c['steps']}・つまずき {c['stumble_points']}・OJT記録 {c['ojt_records']}"
)
st.sidebar.caption(f"DB：{DB_PATH}")
st.sidebar.caption(f"キット v{KIT_VERSION}")


def need_procedure() -> bool:
    if procedure_id is None:
        st.info(
            "業務手順がまだ登録されていません。「登録」画面でJSONを貼り付けるか、"
            "`python tools/load_sample.py` でサンプルを読み込んでください。"
        )
        return False
    return True


# ---------------------------------------------------------------------------
# つまずきマップ
# ---------------------------------------------------------------------------
def page_map() -> None:
    if not need_procedure():
        return
    if procedure_id == "all_hoshinami":
        st.title(hoshinami.HOSHINAMI_TITLE)
        st.caption("架空のカフェの新人研修用マップです。各業務を開くと、工程・つまずき・声かけ・立て直し方を確認できます。")
        sections = [queries.map_markdown(conn, pid) for pid in hoshinami.HOSHINAMI_DAY]
        st.download_button("一日分のマップを保存", hoshinami.day_markdown(sections),
                           file_name="ほしなみ珈琲舎_つまずきマップ.md", mime="text/markdown")
        for pid, section in zip(hoshinami.HOSHINAMI_DAY, sections):
            with st.expander(options[pid]):
                st.markdown(section)
        return
    proc = queries.get_procedure(conn, procedure_id)
    stumbles = queries.stumbles_by_step(conn, procedure_id)
    unclassified = queries.unclassified_by_step(conn, procedure_id)

    st.title(f"{proc['name']}　手順書とつまずきマップ")
    st.write(proc["purpose"])
    if proc.get("timing"):
        st.caption(f"時間帯：{proc['timing']}")

    n_stumbles = sum(len(v) for v in stumbles.values())
    n_records = sum(sp["record_count"] for v in stumbles.values() for sp in v)
    n_uncl = sum(len(v) for v in unclassified.values())
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("工程", len(proc["steps"]))
    m2.metric("つまずきポイント", n_stumbles)
    m3.metric("ひも付いたOJT記録", n_records)
    m4.metric("マップ未登録のつまずき", n_uncl, help="OJT記録のうち、まだマップにないつまずき。新しいつまずきポイントの候補です。")

    with st.expander("使うもの・終わったときの状態"):
        left, right = st.columns(2)
        left.markdown("**使うもの**\n" + "\n".join(f"- {x}" for x in proc.get("inputs", [])))
        right.markdown("**終わったときの状態**\n" + "\n".join(f"- {x}" for x in proc["outputs"]))

    f1, f2, f3 = st.columns([1, 2, 1])
    show_stumbles = f1.toggle("つまずきを表示", value=True)
    impacts = f2.multiselect("影響で絞り込む", list(IMPACT_COLORS), placeholder="すべて")
    f3.download_button(
        "Markdownで書き出す",
        queries.map_markdown(conn, procedure_id),
        file_name=f"{procedure_id}_tsumazuki_map.md",
        mime="text/markdown",
        use_container_width=True,
    )

    for step in sorted(proc["steps"], key=lambda s: s["order"]):
        items = [sp for sp in stumbles.get(step["step_id"], []) if not impacts or sp["impact"] in impacts]
        with st.container(border=True):
            st.subheader(f"{step['order']}. {step['title']}")
            st.caption(step["step_id"])
            left, right = st.columns([2, 3], gap="large")

            with left:
                st.markdown("\n".join(f"{i}. {a}" for i, a in enumerate(step["actions"], start=1)))
                if step.get("decision_criteria"):
                    st.markdown("**判断の基準**\n" + "\n".join(f"- {x}" for x in step["decision_criteria"]))
                st.markdown(f"**完了の条件**：{step['done_criterion']}")
                for caution in step.get("cautions", []):
                    st.warning(caution, icon="⚠️")
                if step.get("ai_assist"):
                    a = step["ai_assist"]
                    st.info(
                        f"**AIに任せる作業**：{a['task']}\n\n"
                        f"入力：{a['input']}\n\n出力：{a['output']}\n\n"
                        f"**使う前に人が確認**：{a['human_check']}",
                        icon="🤖",
                    )

            with right:
                if not show_stumbles:
                    st.caption("（つまずきの表示はオフです）")
                elif not items:
                    st.caption("この工程に登録されたつまずきはありません。")
                for sp in items if show_stumbles else []:
                    with st.container(border=True):
                        st.markdown(f"**{sp['observed_behavior']}**")
                        b1, b2, b3 = st.columns([1, 2, 2])
                        with b1:
                            badge(sp["impact"], IMPACT_COLORS.get(sp["impact"], "gray"))
                        with b2:
                            badge(f"OJT記録 {sp['record_count']}件" if sp["record_count"] else "OJT記録なし", "gray")
                        with b3:
                            st.caption(sp["stumble_id"])
                        st.markdown(f"**先に聞く問い**：{sp['check_question']}")
                        st.markdown("**先輩の声かけ**：" + " ／ ".join(sp["mentor_prompts"]))
                        with st.expander("原因の仮説・立て直しの手順・乗り越えた目安"):
                            if sp["hypotheses"]:
                                st.markdown(
                                    "**想定される原因（仮説）**\n"
                                    + "\n".join(f"- {h}" for h in sp["hypotheses"])
                                )
                            st.markdown(
                                "**立て直しの手順**\n"
                                + "\n".join(f"{i}. {x}" for i, x in enumerate(sp["coaching_steps"], start=1))
                            )
                            st.markdown(f"**乗り越えた目安**：{sp['success_criterion']}")
                            if sp["levels"]:
                                st.markdown(f"**働きかけのあとの習熟度**：{queries.level_summary(sp['levels'])}")
                            st.caption(f"出どころ：{sp['source']}")

                uncl = unclassified.get(step["step_id"], [])
                if show_stumbles and uncl:
                    with st.expander(f"マップ未登録のつまずき {len(uncl)}件（新しいつまずきの候補）"):
                        for r in uncl:
                            st.markdown(f"- {r['record_date']}：{r['difficulty_point']}")
                        st.caption(
                            "マップに加えるときは、この内容をAIに渡して"
                            "「つまずきポイント」のJSONを作り、登録してください。"
                        )


# ---------------------------------------------------------------------------
# OJT記録
# ---------------------------------------------------------------------------
def page_records() -> None:
    if not need_procedure():
        return
    st.title("OJT記録")
    st.caption("誰のつまずきかは記録していません。工程ごとに、どんなつまずきがどれだけ起きているかを見るための記録です。")

    per_step = queries.records_per_step(conn, procedure_id)
    df = pd.DataFrame(per_step)
    df["工程"] = df["step_order"].astype(str) + ". " + df["title"]
    df = df.rename(columns={"mapped": "マップ登録済み", "unmapped": "マップ未登録"})

    st.subheader("工程ごとのOJT記録の件数")
    if df[["マップ登録済み", "マップ未登録"]].to_numpy().sum() == 0:
        st.caption("OJT記録はまだありません。")
    else:
        labels = df["工程"].tolist()
        series = ["マップ登録済み", "マップ未登録"]
        long = df.melt(id_vars=["工程"], value_vars=series, var_name="区分", value_name="件数")
        long = long[long["件数"] > 0]
        long["並び"] = long["区分"].map(series.index)
        chart = (
            alt.Chart(long)
            .mark_bar(size=16, stroke="#ffffff", strokeWidth=2)
            .encode(
                y=alt.Y("工程:N", sort=labels, scale=alt.Scale(domain=labels), title=None,
                        axis=alt.Axis(labelLimit=320, labelFontSize=12)),
                x=alt.X("sum(件数):Q", title="件数", axis=alt.Axis(tickMinStep=1, format="d")),
                color=alt.Color("区分:N", scale=alt.Scale(domain=series, range=CHART_COLORS),
                                legend=alt.Legend(orient="top", title=None)),
                order=alt.Order("並び:Q"),
                tooltip=["工程", "区分", "件数"],
            )
            .properties(height=alt.Step(34))  # 1工程あたり34pxの高さ
        )
        st.altair_chart(chart, use_container_width=True)
        with st.expander("表で見る"):
            st.dataframe(df[["工程", "マップ登録済み", "マップ未登録"]], hide_index=True, use_container_width=True)

    st.subheader("記録の一覧")
    steps = queries.list_steps(conn, procedure_id)
    step_names = {"": "すべての工程", **{s["step_id"]: f"{s['step_order']}. {s['title']}" for s in steps}}
    step_id = st.selectbox("工程", list(step_names), format_func=step_names.get)
    records = queries.list_records(conn, procedure_id, step_id or None)
    if not records:
        st.caption("該当するOJT記録はありません。")
    for r in records:
        title = f"{r['record_date']}　{r['step_order']}. {r['step_title']}　習熟度 {LEVEL_SHORT[r['proficiency_level']]}"
        with st.expander(title):
            st.markdown(f"**つまずき**：{r['difficulty_point']}")
            st.markdown(
                "**先輩の働きかけ**\n"
                + "\n".join(f"{i}. {x}" for i, x in enumerate(r["coaching_steps"], start=1))
            )
            if r["improvement_signs"]:
                st.markdown("**改善の兆候**\n" + "\n".join(f"- {x}" for x in r["improvement_signs"]))
            st.markdown(
                f"**次回の確認**：{r['next_check']['task']}\n\n"
                f"**合格条件**：{r['next_check']['success_criterion']}"
            )
            st.caption(r["record_id"] + "・" + (r.get("stumble_id") or "マップ未登録"))
    st.caption(
        "習熟度（働きかけのあとの作業の状態）："
        + "　".join(f"{k}＝{v.split('：', 1)[1]}" for k, v in queries.PROFICIENCY_LABELS.items())
    )


# ---------------------------------------------------------------------------
# AIと対話（Codex CLI / Claude Code CLI）
# ---------------------------------------------------------------------------
CLAUDE_MODEL = os.environ.get("OJT_KIT_CLAUDE_MODEL") or None
CHAT_EXAMPLES = ["開店準備に新しいつまずきを追加したい", "今日のOJTを記録したい", "新しい業務の手順書を作りたい"]


def new_chat() -> dict:
    # notices：画面で行った登録・破棄の結果。次の発言に添えてAIに伝える
    return {"session_id": str(uuid.uuid4()), "started": False, "messages": [], "notices": []}


def bullets(items, numbered: bool = False) -> str:
    return "\n".join(f"{i}. {x}" if numbered else f"- {x}" for i, x in enumerate(items, start=1))


def send_to_ai(chat: dict, prompt: str, provider: str) -> None:
    message = prompt
    if chat["notices"]:
        message = "［画面からのお知らせ］\n" + "\n".join(chat["notices"]) + "\n\n［事業者の発言］\n" + prompt
    entry = {"role": "user", "content": prompt}
    if chat["notices"]:
        entry["notices"] = list(chat["notices"])
    chat["messages"].append(entry)
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        status = st.status("考えています…")
        tools, logs, texts, result = [], [], [], None
        try:
            if provider == "Codex CLI":
                catalog = [{"procedure": queries.get_procedure(conn, procedure_id),
                            "stumbles": queries.stumbles_by_step(conn, procedure_id)}] if procedure_id else []
                events = codex_cli.run_turn(message, chat["messages"][:-1], catalog)
            else:
                events = claude_cli.run_turn(message, chat["session_id"], resume=chat["started"], model=CLAUDE_MODEL)
            with closing(events):  # 画面の操作で途中で止まっても、Claude Code のプロセスを残さない
                for ev in events:
                    if ev.kind == "init":
                        chat["started"] = True
                    elif ev.kind == "tool":
                        tools.append(ev.text)
                        status.update(label=ev.text)
                        status.write(ev.text)
                    elif ev.kind == "text":
                        texts.append(ev.text)
                    elif ev.kind == "result":
                        result = ev
                    else:
                        logs.append(ev.text)
        except OSError as exc:
            logs.append(f"{provider} との対話を続けられません：{exc}")

        if result is not None and not result.data.get("is_error"):
            reply, ok = result.text or (texts[-1] if texts else "（返答がありませんでした）"), True
            for d in result.data.get("permission_denials", []):
                tools.append(f"許可されていない操作を止めました：{claude_cli.describe_tool(d.get('tool_name', ''), d.get('tool_input', {}))}")
            chat["notices"] = []
        else:
            detail = (result.text if result is not None else "") or "\n".join(logs[-5:]) or "不明なエラー"
            reply, ok = f"{provider} からの返答を受け取れませんでした。\n\n```\n{detail}\n```", False
        status.update(label=(f"作業 {len(tools)}件" if tools else "完了") if ok else "エラー",
                      state="complete" if ok else "error")
        st.markdown(reply)
    entry = {"role": "assistant", "content": reply, "tools": tools}
    if ok and result.data.get("draft_json"):
        entry["draft_json"] = result.data["draft_json"]
    chat["messages"].append(entry)


def step_names() -> dict[str, str]:
    return {s["step_id"]: f"{s['step_order']}. {s['title']}（{s['procedure_name']}）" for s in queries.list_steps(conn)}


def render_item(item: dict, steps: dict[str, str]) -> None:
    """下書きの1件を、事業者が確認しやすい形で表示する。"""
    kind = item.get("kind")
    step = steps.get(item.get("step_id", ""), item.get("step_id", "（工程なし）"))
    if kind == "procedure":
        st.markdown(f"**業務手順：{item.get('name')}**（{item.get('procedure_id')}・v{item.get('version')}）")
        st.markdown(item.get("purpose", ""))
        if item.get("timing"):
            st.caption(f"いつ：{item['timing']}")
        st.markdown("**使うもの**\n" + bullets(item.get("inputs", [])))
        st.markdown("**終わったときの状態**\n" + bullets(item.get("outputs", [])))
        for s in sorted(item.get("steps", []), key=lambda s: s.get("order", 0)):
            lines = [f"**{s.get('order')}. {s.get('title')}**（{s.get('step_id')}）", bullets(s.get("actions", []), True)]
            if s.get("decision_criteria"):
                lines.append("判断の基準：" + " ／ ".join(s["decision_criteria"]))
            lines.append(f"完了の条件：{s.get('done_criterion', '')}")
            if s.get("cautions"):
                lines.append("注意：" + " ／ ".join(s["cautions"]))
            if s.get("ai_assist"):
                lines.append(f"AIに任せる作業：{s['ai_assist'].get('task')}（人が確認：{s['ai_assist'].get('human_check')}）")
            st.markdown("\n\n".join(lines))
    elif kind == "stumble_point":
        sid = item.get("stumble_id")
        st.markdown(f"**つまずきポイント**（{f'{sid} を更新' if sid else '新規'}）　工程：{step}")
        st.markdown(f"**{item.get('observed_behavior')}**")
        st.markdown(
            f"影響：{item.get('impact')}\n\n"
            + ("**想定される原因（仮説）**\n" + bullets(item["hypotheses"]) + "\n\n" if item.get("hypotheses") else "")
            + f"**先に聞く問い**：{item.get('check_question')}\n\n"
            + "**先輩の声かけ**：" + " ／ ".join(item.get("mentor_prompts", [])) + "\n\n"
            + "**立て直しの手順**\n" + bullets(item.get("coaching_steps", []), True) + "\n\n"
            + f"**乗り越えた目安**：{item.get('success_criterion')}"
        )
        st.caption(f"出どころ：{item.get('source')}")
    elif kind == "ojt_record_draft":
        level = item.get("proficiency_level")
        st.markdown(
            f"**OJT記録**（{item.get('record_date') or '日付は登録した日'}）　工程：{step}　"
            f"つまずき：{item.get('stumble_id') or 'マップ未登録'}"
        )
        nxt = item.get("next_check", {})
        st.markdown(
            f"**つまずき**：{item.get('difficulty_point')}\n\n"
            "**先輩の働きかけ**\n" + bullets(item.get("coaching_steps", []), True) + "\n\n"
            f"**習熟度**：{queries.PROFICIENCY_LABELS.get(level, level)}\n\n"
            "**改善の兆候**：" + (" ／ ".join(item.get("improvement_signs", [])) or "なし") + "\n\n"
            f"**次回の確認**：{nxt.get('task')}\n\n**合格条件**：{nxt.get('success_criterion')}"
        )
    else:
        st.markdown(f"**{KIND_LABELS.get(kind, kind)}**")


def drafts_panel(chat: dict) -> None:
    st.subheader("下書き")
    st.caption("AIが書き出したJSONです。内容を確認してから登録してください。登録するまでDBには入りません。")
    if last := st.session_state.pop("draft_results", None):
        name, results = last
        st.markdown(f"**{name}** の登録結果")
        show_results(results)

    DEFAULT_DRAFTS.mkdir(parents=True, exist_ok=True)
    files = sorted(DEFAULT_DRAFTS.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        st.caption("まだ下書きはありません。AIと項目を確認し「確定」と伝えると、ここに表示されます。")
    steps = step_names()
    for f in files:
        stamp = f.stat().st_mtime_ns  # AIが書き直したら、確認のチェックを外すためにキーへ含める
        with st.container(border=True):
            st.markdown(f"**{f.name}**")
            st.caption(f"書き出し：{datetime.fromtimestamp(stamp / 1e9):%Y-%m-%d %H:%M:%S}")
            text = f.read_text(encoding="utf-8-sig")
            ok = True
            try:
                items = parse_items(text)
            except RegistrationError as exc:
                st.error(str(exc))
                items, ok = [], False
            for i, item in enumerate(items, start=1):
                if len(items) > 1:
                    st.caption(f"{i}件目")
                errors = validate_payload(item)
                if not errors:
                    render_item(item, steps)
                if errors:
                    ok = False
                    st.error("形式のエラー：\n" + bullets(errors))
                if i < len(items):
                    st.divider()
            with st.expander("JSONを見る"):
                st.code(text, language="json")
            if not ok:
                st.caption("形式にエラーがあるため登録できません。AIに「下書きのエラーを直して」と伝えてください。")
            confirmed = st.checkbox("内容を確認しました", key=f"confirm_{f.name}_{stamp}", disabled=not ok)
            c1, c2 = st.columns(2)
            if c1.button("登録する", type="primary", key=f"register_{f.name}_{stamp}",
                         disabled=not confirmed, use_container_width=True):
                report = register_file(conn, f, folders=DEFAULT_FOLDERS)
                st.session_state.draft_results = (f.name, report.results)
                chat["notices"].append(f"- {f.name} の登録結果：" + " / ".join(r.line() for r in report.results))
                st.rerun()
            if c2.button("破棄する", key=f"discard_{f.name}_{stamp}", use_container_width=True):
                f.unlink(missing_ok=True)
                chat["notices"].append(f"- {f.name} は事業者が破棄しました（登録していません）")
                st.rerun()


def page_chat() -> None:
    st.title("AIと対話")
    choices = ["Codex CLI", "Claude Code CLI"]
    if "cli_choice" not in st.session_state:
        st.session_state.cli_choice = st.session_state.get("last_cli", choices[0])
    provider = st.selectbox("対話に使うCLI", choices, key="cli_choice")
    st.session_state.last_cli = provider
    st.caption(
        f"{provider} と対話して、業務手順・つまずき・OJT記録の下書きを作ります。"
        "会話は外部のAIで処理されます。氏名などの個人情報は入力しないでください。"
    )
    chats = st.session_state.setdefault("cli_chats", {})
    chat = chats.setdefault(provider, new_chat())
    if provider == "Codex CLI":
        binary, variable = codex_cli.find_codex(), "OJT_KIT_CODEX_BIN"
        st.caption("選択中の業務の手順・つまずきと、この会話の履歴をCodexに送ります。")
    else:
        binary, variable = claude_cli.find_claude(), "OJT_KIT_CLAUDE_BIN"
    if not binary:
        st.error(f"{provider} が見つかりません。インストールしてログインするか、別のCLIを選んでください。"
                 f"実行ファイルの場所は環境変数 {variable} でも指定できます。")

    left, right = st.columns([3, 2], gap="large")
    with left:
        if st.button("新しい会話を始める", disabled=not chat["messages"]):
            chats[provider] = new_chat()
            st.rerun()
        history = st.container(height=600, border=True)
        if chat["notices"]:
            st.caption("画面で行った登録・破棄の結果は、次のメッセージと一緒にAIへ伝えます。")
        prompt = st.chat_input("メッセージを入力（例：" + CHAT_EXAMPLES[0] + "）", disabled=not binary)
        with history:
            if not chat["messages"]:
                st.caption("話しかけ方の例：\n" + bullets(CHAT_EXAMPLES))
            for m in chat["messages"]:
                with st.chat_message(m["role"]):
                    if m.get("tools"):
                        with st.expander(f"作業 {len(m['tools'])}件"):
                            st.markdown(bullets(m["tools"]))
                    st.markdown(m["content"])
            if prompt:
                send_to_ai(chat, prompt, provider)
    with right:
        drafts_panel(chat)


# ---------------------------------------------------------------------------
# 登録
# ---------------------------------------------------------------------------
def page_register() -> None:
    st.title("登録")
    st.caption("ここで行う登録は、登録スクリプト（tools/register.py）と同じ検証を通ります。")

    folders = DEFAULT_FOLDERS
    folders.ensure()

    inbox_files = sorted(folders.inbox.glob("*.json"))
    with st.container(border=True):
        st.subheader("inbox のJSON")
        st.write(f"inbox/ に {len(inbox_files)} 件のJSONがあります。")
        if inbox_files and st.button("inboxのJSONをまとめて登録する", type="primary"):
            for f in inbox_files:
                report = register_file(conn, f, folders=folders)
                st.markdown(f"**{f.name}**")
                show_results(report.results)

    with st.container(border=True):
        st.subheader("JSONを貼り付けて登録")
        st.caption("ローカルLLMなどが出力したJSONを、そのまま貼り付けられます（```json で囲まれていても可）。")
        text = st.text_area("JSON", height=240, placeholder='{"kind": "stumble_point", ...}')
        c1, c2 = st.columns(2)
        if c1.button("登録する", type="primary", disabled=not text.strip(), use_container_width=True):
            show_results(register_text(conn, text, source="画面から貼り付け"))
        if c2.button("形式だけ確認する", disabled=not text.strip(), use_container_width=True):
            try:
                for i, item in enumerate(parse_items(text), start=1):
                    errors = validate_payload(item)
                    if errors:
                        st.error(f"{i}件目：" + " / ".join(errors))
                    else:
                        st.success(f"{i}件目：{KIND_LABELS[item['kind']]}として形式は正しいです")
            except RegistrationError as exc:
                st.error(str(exc))


# ---------------------------------------------------------------------------
# 登録ログ
# ---------------------------------------------------------------------------
def page_log() -> None:
    st.title("登録ログ")
    rows = queries.registration_log(conn)
    if not rows:
        st.caption("まだ登録の履歴はありません。")
    else:
        df = pd.DataFrame(rows)
        df["status"] = df["status"].map(STATUS_LABELS)
        df["kind"] = df["kind"].map(lambda k: KIND_LABELS.get(k, k))
        df.columns = ["日時", "ファイル", "種類", "結果", "ID", "メッセージ"]
        st.dataframe(df, use_container_width=True, hide_index=True)

    failed = sorted(DEFAULT_FOLDERS.failed.glob("*.error.txt"), reverse=True)
    if failed:
        st.subheader(f"failed/ のエラー内容（{len(failed)}件）")
        for f in failed[:20]:
            with st.expander(f.name.removesuffix(".error.txt")):
                st.code(f.read_text(encoding="utf-8"), language=None)


PAGES = {
    "つまずきマップ": page_map, "OJT記録": page_records, "AIと対話": page_chat,
    "登録": page_register, "登録ログ": page_log,
}
PAGES[page]()
conn.close()
