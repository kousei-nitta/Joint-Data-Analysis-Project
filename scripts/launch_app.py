"""Local launcher for Streamlit; never stores credentials or accesses Google itself."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "data" / "local" / "sheet_id.txt"
ID_PATTERN = r"[A-Za-z0-9_-]{15,200}"
DEFAULT_SOURCE_ENV = "PRICE_VIEWER_DEFAULT_SOURCE"


def parse_sheet_id(value: str) -> str:
    """Accept a bare ID or a genuine Google Sheets URL; never echo user input."""
    value = value.strip()
    if re.fullmatch(ID_PATTERN, value):
        return value
    try:
        url = urlsplit(value)
    except ValueError:
        raise ValueError("GoogleスプレッドシートのURLまたはIDを確認してください。") from None
    if url.scheme == "https" and url.netloc == "docs.google.com":
        match = re.fullmatch(rf"/spreadsheets/d/({ID_PATTERN})(?:/.*)?", url.path)
        if match:
            return match.group(1)
    raise ValueError("GoogleスプレッドシートのURLまたはIDを確認してください。")


def save_sheet_id(path: Path, sheet_id: str) -> None:
    """Replace the ignored, local settings file atomically (0600 on Unix)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temp:
            temp_path = Path(temp.name)
            temp.write(sheet_id + "\n")
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def resolve_sheet_id(
    config: Path, environment: dict[str, str], *, configure: bool, demo: bool
) -> str | None:
    if demo:
        return None
    if not configure:
        if environment.get("GOOGLE_SHEET_ID", "").strip():
            return parse_sheet_id(environment["GOOGLE_SHEET_ID"])
        try:
            saved = config.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            saved = ""
        if saved:
            return parse_sheet_id(saved)

    print("初回設定：Googleスプレッドシートの共有URLまたはIDを入力してください。")
    print("このPCのGit管理外設定にIDのみ保存します。Enterのみで架空デモを起動します。")
    if configure and environment.get("GOOGLE_SHEET_ID", "").strip():
        print("注意：次回の通常起動では既存のGOOGLE_SHEET_ID環境変数が優先されます。")
    while True:
        try:
            value = input("URL / ID: ").strip()
        except EOFError:
            raise ValueError(
                "入力できませんでした。ターミナルから起動するか --demo を使用してください。"
            ) from None
        if not value:
            return None
        try:
            sheet_id = parse_sheet_id(value)
        except ValueError as error:
            print(error, file=sys.stderr)
            continue
        save_sheet_id(config, sheet_id)
        print("シートIDをこのPCに保存しました。認証情報の保存・変更はしていません。")
        return sheet_id


def launch(sheet_id: str | None, environment: dict[str, str]) -> int:
    child_env = environment.copy()
    if sheet_id:
        child_env["GOOGLE_SHEET_ID"] = sheet_id
        child_env[DEFAULT_SOURCE_ENV] = "sheet"
        print("非公開Googleスプレッドシートモードで起動します。")
    else:
        child_env.pop("GOOGLE_SHEET_ID", None)
        child_env[DEFAULT_SOURCE_ENV] = "demo"
        print("架空デモモードで起動します。")
    print("ブラウザで http://127.0.0.1:8501 を開きます。終了するには Ctrl+C。", flush=True)
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "src/price_viewer/app.py",
                "--server.address=127.0.0.1",
                "--server.port=8501",
                "--server.headless=false",
                "--server.showEmailPrompt=false",
                "--browser.gatherUsageStats=false",
            ],
            cwd=ROOT,
            env=child_env,
            check=False,
        )
    except KeyboardInterrupt:
        return 0
    if completed.returncode:
        print("起動に失敗しました。上のエラーを確認してください。", file=sys.stderr)
        print("8501番ポート使用中の場合は、既に起動したアプリを終了してください。", file=sys.stderr)
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="商品価格分析アプリをローカルで起動")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--configure", action="store_true", help="保存先のシートIDを再設定")
    mode.add_argument(
        "--demo", action="store_true", help="架空データで起動（保存設定は変更しない）"
    )
    args = parser.parse_args(argv)
    environment = dict(os.environ)
    try:
        sheet_id = resolve_sheet_id(CONFIG, environment, configure=args.configure, demo=args.demo)
        return launch(sheet_id, environment)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as error:
        # OSError may include paths. Avoid printing any input or private environment values.
        print(
            str(error)
            if isinstance(error, ValueError)
            else "設定ファイルまたは起動処理にアクセスできません。",
            file=sys.stderr,
        )
        print(
            "設定を変更するには --configure、架空デモには --demo を指定してください。",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
