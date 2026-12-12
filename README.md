# 業務手順×つまずきマップ キット v1.0.0

小さな事業所の業務手順と、新人がつまずく箇所・その立て直し方を、AIとの対話で構造化して記録するキットです。記録はSQLiteに保存し、Streamlitの画面で「手順書＋つまずきマップ」として閲覧します。

**誰がつまずいたかは記録しません。** 記録の単位は「工程」と「つまずきポイント」だけです。人ごとの分類をしないので記録の手間が少なく、人事評価に流用されることもありません。

サンプルとして、架空の喫茶店「ほしなみ珈琲舎」の一日（8業務・34工程・つまずき36件・模擬OJT記録19件）が入っています。[ほしなみ珈琲舎のつまずきマップを読む](examples/hoshinami/full_day_map.md)

## できること

- **業務手順書を作る**：工程ごとの動作・判断の基準・完了の条件・AIに任せる作業を、JSONで定義する（業務のAIスキル化の土台）
- **つまずきマップを育てる**：工程ごとに、典型的なつまずき・先に聞く問い・先輩の声かけ・立て直しの手順を追加する
- **OJTを記録する**：1回のOJTで見られたつまずきと働きかけを残し、工程ごとの件数と、マップにないつまずき（新しい項目の候補）を見る
- **研修キットとして配る**：つまずきマップ付きの手順書をMarkdownで書き出す
- **画面だけで完結する**：閲覧アプリの「AIと対話」で Codex CLI または Claude Code CLI と話してJSONを作り、内容を確認して登録する（ターミナル操作は不要）

## しくみ

```
 事業者 ──対話── Claude Code（CLAUDE.md）     ──────┐
 事業者 ──画面── 「AIと対話」→ Codex CLI / Claude Code CLI ──────┤ JSON
 事業者 ──対話── ローカルLLM（prompts/）       ──────┤
                                                    ▼
          inbox/、drafts/（画面で確認して登録）、または「登録」画面への貼り付け
                                                    │
                                  tools/register.py（kitlib/registry.py）
                                  ・スキーマで検証　・参照先と重複を確認
                                  ・1ファイル＝1トランザクション
                                                    ▼
                                         SQLite（data/ojt_kit.sqlite3）
                                                    │
                             app/streamlit_app.py（つまずきマップ・OJT記録）
```

どのAIが作ったJSONでも、登録は必ず同じ検証を通ります。形式が違う・工程IDが存在しない・同じ内容が既にある、といったものはDBに入りません。

## フォルダ構成

```
ojt_tsumazuki_kit/
├── CLAUDE.md                  Claude Code 向けの指示（このフォルダで起動すると自動で読まれる）
├── prompts/local_llm_system_prompt.md   ローカルLLM 向けのシステムプロンプト
├── manual/ojt_manual.md       記述マニュアル（人とAIの共通の基準）
├── schema/                    JSON Schema（業務手順・つまずき・OJT記録の下書き／確定版）
├── db/schema.sql              SQLiteのテーブルとビュー
├── kitlib/                    共通モジュール（検証・登録・読み出し、対話用CLIの呼び出し）
├── tools/register.py          登録スクリプト
├── tools/load_sample.py       サンプルの読み込み
├── app/streamlit_app.py       閲覧アプリ
├── examples/                  ほしなみ珈琲舎のサンプル、OJT記録の下書きの例
├── tests/                     自動テスト（pytest）と、AIとの対話の受入テスト
├── .streamlit/config.toml     画面の設定（このPCからだけ開く・利用状況を送らない）
└── data/ inbox/ drafts/ processed/ failed/   実行時に作られる（配布物には含めない）
```

## セットアップ

Python 3.10以上が必要です。キットのフォルダで次を実行します。

```bash
# Mac
python3 -m venv .venv
source .venv/bin/activate

# Windows（PowerShell）
python -m venv .venv
.venv\Scripts\Activate.ps1

# 共通
pip install -r requirements.txt
python tools/register.py init          # DBとフォルダを作る
python tools/load_sample.py            # サンプルを読み込む（試すときだけ）
streamlit run app/streamlit_app.py     # 閲覧アプリを開く
```

サンプルを消して実データで始めるときは、`data/ojt_kit.sqlite3` を削除してから `python tools/register.py init` を実行します。

「つまずきマップ」の業務欄で「ほしなみ珈琲舎の一日（模擬完全版）」を選ぶと、開店準備、納品・仕込み、注文、抽出・盛り付け、配膳、会計、閉店作業、戸締まりを順に閲覧できます。「一日分のマップを保存」で全工程をMarkdownに書き出せます。業務を個別に選ぶと、影響別の絞り込みや習熟度の内訳も確認できます。

## 日々の使い方

### A. Claude Code で追加する

1. このフォルダで Claude Code を起動する（`CLAUDE.md` が自動で読まれる）。
2. 「開店準備に新しいつまずきを追加したい」「今日のOJTを記録したい」などと話しかける。
3. Claude Code が1問ずつ質問し、一覧で確認したあと、JSONを `inbox/` に書き出して `register.py` で登録する。
4. 閲覧アプリを再読み込みすると、マップに反映されている。

Claude Code との会話は外部のAIで処理されます。氏名などの個人情報は話さないでください（話しても記録には入りません）。

### 閲覧アプリの「AIと対話」で追加する

1. 使用するCLIをインストールしてログインします。Codex CLIは `codex login`、Claude Code CLIは `claude` で認証できます。
2. 「AIと対話」を開き、「対話に使うCLI」を選びます。初期値はCodex CLIです。業務の選択欄で対象を指定し、「今日のOJTを記録したい」などと入力します。
3. 項目を確認して「確定」と伝えます。右の「下書き」で内容を確認し、「内容を確認しました」にチェックして「登録する」を押します。登録結果は次の発言とともにAIに渡ります。
4. 同じ画面でCLIを切り替え、元のCLIに戻るとその会話を再開できます。「新しい会話を始める」で選択中のCLIの履歴をリセットできます。下書きは共通の `drafts/` に保存されます。

Codex CLIには選択中の業務の手順・つまずき、現在の会話と登録結果を送ります。CLIは読み取り専用で起動し、アプリが回答から下書きを検証・保存します。Claude Code CLIはキットのファイルと工程一覧を参照し、下書きを書き出します。どちらの会話も外部AIで処理されるため、個人情報は入力しないでください。

| 環境変数 | 内容 |
| --- | --- |
| `OJT_KIT_CODEX_BIN` / `OJT_KIT_CLAUDE_BIN` | 各CLIの実行ファイルの場所 |
| `OJT_KIT_CODEX_MODEL` / `OJT_KIT_CLAUDE_MODEL` | 各CLIのモデル。省略時はCLIの既定 |

### B. ローカルLLM で追加する

1. `prompts/local_llm_system_prompt.md` をシステムプロンプトに設定する。
2. 会話の最初に `python tools/register.py list-steps` の出力を貼り付ける（工程IDとつまずきIDの一覧）。
3. 対話のあと出力されたJSONを、閲覧アプリの「登録」画面に貼り付けて登録する。

ローカルLLMを使えば、会話の内容もPCの外に出ません。

### C. inbox を見張って自動で登録する

```bash
python tools/register.py inbox --watch
```

`inbox/` に置かれたJSONを5秒ごとに登録し、成功したものは `processed/`、失敗したものは `failed/`（エラー内容の `.error.txt` 付き）へ移します。閲覧アプリの「登録」画面のボタンでも、同じ処理を1回ずつ実行できます。

### 研修キットとして配る

閲覧アプリの「Markdownで書き出す」ボタン、または次のコマンドで、つまずきマップ付きの手順書を書き出せます。

```bash
python tools/register.py export-map P-OPEN -o 開店準備_つまずきマップ.md
```

## 登録スクリプトのコマンド

| コマンド | 内容 |
| --- | --- |
| `init` | DBとフォルダを用意する |
| `list-steps [業務ID]` | 工程ID・つまずきIDの一覧（AIに渡す用） |
| `validate FILE...` | 形式の検証だけを行う（DBは変えない） |
| `inbox [--watch] [--interval 秒]` | inbox/ のJSONを登録し、processed/ か failed/ へ移す |
| `add FILE...` | 指定したファイルを登録する（ファイルは動かさない） |
| `export-map 業務ID [-o FILE]` | つまずきマップ付き手順書をMarkdownで書き出す |

DBの場所は `--db`（サブコマンドの前に書く）か、環境変数 `OJT_KIT_DB` で変えられます。終了コードは、0＝成功（スキップを含む）、1＝登録エラーあり、2＝使い方の誤りです。

## 登録のルール

- 1つのファイルは1トランザクションで登録します。配列の途中で1件でも失敗すると、そのファイルの登録はすべて取り消されます。
- 配列は先頭から順に登録されます。同じファイルで、業務手順 → つまずき → OJT記録の順に並べられます。
- 業務手順を変えるときは `version` を上げます。つまずきやOJT記録がひも付いた工程は削除できません。
- つまずきを直すときは、その `stumble_id` を付けて登録します。付けずに同じ記述を登録すると、二重登録として止まります。
- OJT記録には、記録IDと日付が自動で付きます（日付は、下書きに `record_date` があればその日、なければ登録した日）。未来の日付は登録できません。
- 「マップ未登録のつまずき」を新しいつまずきとしてマップに加えても、元のOJT記録は書き換えず、未登録のまま残します。

## データの扱い

- 記録しないもの：誰のつまずきかが分かる情報、個人情報、お客様の情報、態度・性格の評価（スキーマに項目がないため、AIが出力しても登録で止まります）
- DBと閲覧アプリは、このPCの中だけで動きます（`.streamlit/config.toml` で localhost に限定し、利用状況の送信も止めています）
- 個人情報の入力を誤って防ぐ運用ルールは、`manual/ojt_manual.md` の「記録してよいこと・いけないこと」にまとめています

## テスト

```bash
pip install -r requirements-dev.txt
python -m pytest
```

登録処理（検証・重複・トランザクション・ファイル移動・コマンド）を自動で確かめます。AIとの対話は、`tests/acceptance_tests.md` の表に沿って手で確認します。

## 事業者に導入するときのチェックリスト

- [ ] 業務を1つ選び、聞き取りで業務手順のJSONを作って登録した
- [ ] 事業者から聞いた典型的なつまずきを、3件以上登録した
- [ ] 閲覧アプリをこのPCで開けることを、事業者と一緒に確認した
- [ ] Claude Code またはローカルLLMで、事業者が自分でつまずきを1件追加できた
- [ ] 誰のつまずきかは記録しない運用を、事業者と確認した
- [ ] DBファイル（`data/`）のバックアップの取り方を決めた

## 変更管理

スキーマは `schema_version: 1.0` で固定します。項目の追加が必要になっても、その場で書き換えず、変更案と事例を記録し、版を上げるかどうかをまとめて判断します。

## ライセンス

| 対象 | ライセンス |
| --- | --- |
| アプリ、ライブラリ、登録ツール、テストコード、SQLスキーマ、JSON Schema（`schema/` と `prompts/codex_reply.schema.json`） | [MIT License](LICENSE) |
| 模擬データ・記入例（`examples/`）、プロンプト（`prompts/local_llm_system_prompt.md`、`CLAUDE.md`、および `kitlib/codex_cli.py` と `kitlib/claude_cli.py` 内のプロンプト本文）、記述マニュアル（`manual/`） | [CC BY 4.0](LICENSE-CC-BY-4.0.md) |

CC BY 4.0の資料を再配布する場合は、UESIプロジェクトへのクレジット、ライセンスへのリンク、変更した場合はその旨を表示してください。利用者や導入先が登録する実データ・社内資料に、上記のライセンスによる利用許諾は及びません。
