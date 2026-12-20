# ADR 0007: ローカル起動の簡略化

- Status: Proposed (PR承認待ち)
- Date: 2026-12-20

## Decision

MacとWindowsで別々の薄いダブルクリック起動ファイル、共通Pythonスクリプトを使用する。従来のuvロック、Pythonバージョン、読み取り専用ADCを維持。初回のURL/ID入力からIDのみを既存Git除外ディレクトリ `data/local/sheet_id.txt` に保存。既存環境変数が優先される。明示的なデモ起動・再設定が可能。設定済みのランチャー利用時のみ実データを初期選択する。直接Streamlit起動の初期画面はデモのまま。

## Security and trade-offs

認証情報は保存・変更しない。起動元は127.0.0.1固定。自動git pull・権限変更・公開・課金・他プロセス強制停止なし。初回依存関係同期にはネットワークが必要なことがある。IDは認証情報ではないが非公開なのでGit除外を維持。環境変数の優先順位はREADME・OS手順に記載。Mac/Windows実機での起動は別途確認する。

## Verification

架空IDでURL検証、設定保存、再設定・デモ、子プロセス環境分離、ローカルbind、UIの実データ初期選択、異常終了を自動テスト。Finder/エクスプローラーでの起動と実機ADCは未検証。
