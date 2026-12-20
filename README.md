# Joint-Data-Analysis-Project

非公開の**Googleスプレッドシート**で価格データを共同編集し、Pythonが **Google Sheets API（読み取り専用）** から取得して、商品価格の推移グラフ・CSV・HTMLを生成します。入力データをGitHubへpushする必要はありません。

> 現時点で提供するのは**価格推移の分析**です。中国景気や不動産バブルの予測AIの有効性はまだ検証していません。

## データ管理の原則

- データの正本は**閲覧・編集権限を指定したGoogleスプレッドシート**です。コードだけGitHubで管理します。
- 最大20商品の固定ID（P001〜P020）を用意する「日次入力」と「商品マスタ」を正本とする入力方式に対応します。登録・有効な観測がある商品だけを分析し、旧10枠にも対応します。旧2タブ形式「価格履歴」「商品マスタ」も読み込めます。シートの契約と移行手順は[データ契約](docs/context/DATA_CONTRACT.md)を参照。**商品IDは文字列**（例：`001`）、価格は数値の**日本円**、確認日は日付で入力してください。
- 認証はGoogleのApplication Default Credentials（ADC）を使用し、`spreadsheets.readonly` 権限のみを要求します。スプレッドシートはサービスアカウントに「閲覧者」として共有します。
- **長期サービスアカウント鍵JSONを作成・配布せず**、ローカルではGoogle Cloud CLIでキーレスADC（サービスアカウントのなりすまし）を設定します。シートID、ADCファイル、実測データをGitHubへコミットしません。出力は`outputs/`に保存され、Git管理対象外です。
- **これまで追跡していた `product_prices.xlsx` は今回の移行PRで追跡対象から削除**しています。過去のGitコミット履歴からは消えない点に注意してください。

## アプリを起動（普段の利用）

最初の環境・認証設定が済んだ後は、リポジトリのフォルダを開き、次のファイルをダブルクリックします。

| OS | 起動ファイル |
|---|---|
| macOS | `Start_App.command` |
| Windows | `Start_App.cmd` |

初回のみGoogleスプレッドシートの共有URL（またはID）を入力すると、Git管理外の `data/local/sheet_id.txt` にIDだけを保存します。次回は設定済みの実データモードで起動します。Enterのみで架空デモを起動できます。既存環境変数 `GOOGLE_SHEET_ID` が設定済みならそちらを優先します。

ブラウザの `http://127.0.0.1:8501` を使用します。起動中はターミナルを閉じず、終了は Ctrl+C。Google認証に失敗した場合は [OS別手順](docs/context/OS_SETUP.md) を参照。ランチャーは認証の変更、Gitの自動更新、公開や課金を行いません。

コマンドによる起動・再設定も可能：

```bash
uv run --locked python scripts/launch_app.py
uv run --locked python scripts/launch_app.py --configure
uv run --locked python scripts/launch_app.py --demo
```

## 環境の初回設定・架空デモの確認

Python `3.12.11` と uv `0.13.5` を使用。詳細は[Windows/macOS別の操作手順](docs/context/OS_SETUP.md)。

```bash
uv python install 3.12.11
uv sync --locked
uv run --locked python scripts/run_demo.py
uv run --locked streamlit run src/price_viewer/app.py
```

直接Streamlitを起動した場合の画面 `http://127.0.0.1:8501` の初期選択は「架空デモデータ」です。3商品×5回の**架空価格**を分析でき、実在の取引情報は含みません。

## 非公開Googleスプレッドシートとの接続

1. [Google Cloudの初期設定](docs/context/GOOGLE_SHEETS_SETUP.md) に従い、Google Cloudプロジェクト、Google Sheets APIおよびIAM Service Account Credentials APIを用意。
2. 秘密鍵を持たないサービスアカウントを作成して、目的のGoogleスプレッドシートをそのアカウントへ**閲覧者**として共有。
3. 各開発者にサービスアカウント単位のToken Creator権限を付与し、[キーレス認証の手順](docs/context/KEYLESS_AUTH.md)でADCを設定します。
4. Streamlit画面の「非公開Googleスプレッドシート」を選ぶか、下記コマンドでHTML/CSVを出力。

```bash
uv run --locked python scripts/analyze_sheet.py
```

`GOOGLE_SHEET_ID` は共有シートのURL `https://docs.google.com/spreadsheets/d/<ここがID>/edit` のID部分です。ランチャーのGit管理外のローカル設定または環境変数で管理し、GitHubには書かないでください。

APIはシート構成の確認後、該当する2タブを `values.batchGet` で取得します。Streamlitは同一セッションの同一シートの取得結果を5分保持し、手動で更新できます。更新に失敗した場合は前回取得時刻を明示します。正常な観測だけを分析し、不正候補の修正箇所を表示します。シートへの書き込みはありません。

## できること

- 商品別・期間別に価格と前回比・変化率を算出し、折れ線グラフを表示。
- 日付不正・未登録ID・重複・不正価格を隔離し、修正すべきセルを表示。空欄を0円にせず、正常0件・1件でも案内します。
- CSV/HTMLと品質レポートの出力（ローカルのみ、実行単位の別ディレクトリ）。CLIのHTMLは同じrunフォルダの共有JSを使うため、フォルダごと保存してください。CSVは数式として解釈され得る文字列の先頭にアポストロフィを付けて出力します（元のデータは変更しません）。表計算ソフトでCSVを読み込むときは、商品ID列をテキスト型に指定して先頭のゼロを保持してください。価格の穴埋め・為替補正・中国景気予測は未実装。
- 架空データを使ったネットワーク不要の自動テスト。CIには実際のGoogle認証情報を登録しません。

## 開発・レビュー

```bash
uv run --locked python scripts/check_environment.py
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
```

[キーレス認証](docs/context/KEYLESS_AUTH.md)、[AGENTS.md](AGENTS.md)、[共通のデータ契約](docs/context/DATA_CONTRACT.md)、[アーキテクチャ](docs/context/ARCHITECTURE.md)、[反復開発・承認ゲート](docs/context/LOOP_ENGINEERING.md)、[現状](docs/context/CURRENT_STATUS.md)を参照。ChatGPT・Claude・ローカルLLMのチャット履歴に依存せず作業を再開できます。
