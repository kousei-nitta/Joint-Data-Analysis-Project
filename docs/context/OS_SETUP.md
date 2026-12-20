# ローカル手順：Windows（PowerShell） / macOS（zsh）

共通：GitHubで管理するのはPythonコードと設計書だけ。価格の入力は権限が付いた**非公開Googleスプレッドシート**で行う。初期設定と料金説明は [GOOGLE_SHEETS_SETUP.md](GOOGLE_SHEETS_SETUP.md)。Python `3.12.11` / uv `0.13.5`を使用。

## 普段の起動方法（初回環境・ADC設定後）

- macOS：Finderでリポジトリを開いて `Start_App.command` をダブルクリック。
- Windows：エクスプローラーでリポジトリを開いて `Start_App.cmd` をダブルクリック。
- 初回に共有スプレッドシートのURLかIDを入力すると、このPCにだけ保存されます。Enterのみで架空デモを起動します。
- 次回以降は保存されたID（または既存の `GOOGLE_SHEET_ID` 環境変数）を使い、実データモードで起動します。認証情報は従来のADCを使います。
- ブラウザが自動で開かない場合は `http://127.0.0.1:8501` を開いてください。起動ターミナルは開いたまま使用し、終了は Ctrl+C。
- 別のシートに変える場合、ターミナルでリポジトリを開き `uv run --locked python scripts/launch_app.py --configure`。既存の環境変数が残っている場合は通常起動でそちらが優先されるため、Windowsでは `Remove-Item Env:GOOGLE_SHEET_ID`、macOSでは `unset GOOGLE_SHEET_ID` を必要に応じて実行します。
- 架空デモだけを起動するには `uv run --locked python scripts/launch_app.py --demo`。保存設定は変更されません。
- Macで実行権限が失われた場合のみ、リポジトリ内で `chmod +x Start_App.command` を実行してください。
- 8501番ポートの競合は、先に起動したアプリを終了してから再実行。アプリは他プロセスを強制停止しません。
- uv未インストール・バージョン違い・依存関係の不備があれば、以下の初回環境設定を確認してください。ランチャーはgit pullや認証設定変更を自動実行しません。

IDのみをGit管理外の `data/local/sheet_id.txt` に保存します。Google認証情報・秘密鍵・トークンは保存しません。CLIを使う場合の環境変数の設定方法は以下のとおりです。

## Windows（PowerShell）

```powershell
# clone済みリポジトリで実行。実際の保存先に合わせて修正
Set-Location "$HOME\Documents\Joint-Data-Analysis-Project"
git switch main
git pull --ff-only
uv python install 3.12.11
uv sync --locked
uv run --locked pytest -q
uv run --locked python scripts/run_demo.py
```

Google Cloud CLIを[公式手順](https://cloud.google.com/sdk/docs/install)でインストールし、各開発者本人のGoogleアカウントで以下を実行。事前に管理者がSheets API / IAM Credentials APIを有効にし、サービスアカウント単位のToken Creator権限を付与します。秘密鍵JSONは**作成しません**。

```powershell
Remove-Item Env:GOOGLE_APPLICATION_CREDENTIALS -ErrorAction SilentlyContinue
gcloud auth login
gcloud config set project YOUR_PROJECT_ID
gcloud auth application-default login --impersonate-service-account=sheet-price-reader@YOUR_PROJECT_ID.iam.gserviceaccount.com
$env:GOOGLE_SHEET_ID = "スプレッドシートURLのID部分"
uv run --locked python scripts/analyze_sheet.py
uv run --locked streamlit run src/price_viewer/app.py
```

ブラウザ `http://127.0.0.1:8501` →「非公開Googleスプレッドシート」を選択。CLIを直接使う場合、新しいPowerShellを開いた際は `GOOGLE_SHEET_ID` を再設定してください。ランチャーは保存したIDを再利用できます。**Google認証の秘密鍵JSONを使用したり、環境変数に鍵ファイルのパスを設定したりする必要はありません。** ADCのログイン情報はローカルのGoogle Cloud CLI管理場所へ保存されます。

VS Codeインタープリター：`.venv\Scripts\python.exe`（Ctrl+Shift+P → Python: Select Interpreter）。

## macOS（ターミナル / zsh）

```bash
# clone済みリポジトリで実行。実際の保存先に合わせて修正
cd ~/Joint-Data-Analysis-Project
git switch main
git pull --ff-only
uv python install 3.12.11
uv sync --locked
uv run --locked pytest -q
uv run --locked python scripts/run_demo.py
```

Google Cloud CLIを[公式手順](https://cloud.google.com/sdk/docs/install)でインストールし、各開発者本人のGoogleアカウントで以下を実行。事前に管理者がSheets API / IAM Credentials APIを有効にし、サービスアカウント単位のToken Creator権限を付与します。

```bash
unset GOOGLE_APPLICATION_CREDENTIALS
gcloud auth login
gcloud config set project YOUR_PROJECT_ID
gcloud auth application-default login --impersonate-service-account=sheet-price-reader@YOUR_PROJECT_ID.iam.gserviceaccount.com
export GOOGLE_SHEET_ID="スプレッドシートURLのID部分"
uv run --locked python scripts/analyze_sheet.py
uv run --locked streamlit run src/price_viewer/app.py
```

VS Codeインタープリター：`.venv/bin/python`（Cmd+Shift+P → Python: Select Interpreter）。CLIを直接使う別ターミナルではexportを再実行してください。ランチャーは保存したIDを再利用できます。

## 共通の操作とトラブル

- `uv run --locked python scripts/run_demo.py` は**Googleへのアクセスなし**に架空データのHTML/CSVを作成します。
- `uv run --locked python scripts/analyze_sheet.py` は非公開シートを読み取り、`outputs/analysis/` の実行ごとのディレクトリに品質レポートと、正常な商品別HTML/CSVを保存します。
- Streamlit直接起動はデフォルトで架空デモ。ランチャーはID設定済みならデフォルトで実データ。必要に応じて入力元を切替。取得結果は各セッションで5分保持（「最新のデータを再取得」で即時更新）。更新障害時は前回取得日時・警告を確認し、正常データがない場合と区別します。
- 商品IDはSheetsの列を「書式なしテキスト」にして入力し、`001`を保持。価格は数値、日本円で記録。確認日は有効な日付。
- 長期鍵JSONは作成せず、ローカルADCファイルやトークンを他人に送らず、GitHub・PR・Issueに添付しない。サービスアカウントには**閲覧者**権限のみ与えます。
- 403は権限、404はID/共有状態、400はタブ名、入力エラーは指定した行/列を確認。Pythonやuvが認識されない場合は個別インストールを確認。
