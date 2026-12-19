"""Read a private Google Sheet using only the read-only Sheets API."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Mapping
from typing import Any

import pandas as pd
from google.auth.exceptions import RefreshError

from price_viewer.quality import (
    DAILY_SHEET,
    LEGACY_CAPACITY,
    MASTER_V2_COLUMNS,
    MASTER_V3_COLUMNS,
    MAX_PRODUCTS,
    ValidationResult,
    column_letter,
    validate_daily_rows,
    validate_legacy_rows,
)
from price_viewer.validation import (
    HISTORY_SHEET,
    PRODUCT_SHEET,
    ValidationIssue,
    WorkbookValidationError,
    validate_frames,
)

READ_ONLY_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
API_ENDPOINT = "https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values:batchGet"
RANGES = ("'価格履歴'!A:D", "'商品マスタ'!A:B")
METADATA_ENDPOINT = "https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}"
MAX_RETRIES = 2
RETRYABLE = {429, 500, 502, 503, 504}


class SheetAccessError(RuntimeError):
    """Configuration, authentication, permissions or remote API failure."""


def _authorized_session() -> Any:
    """Use Application Default Credentials; secrets never enter the source tree."""
    try:
        import google.auth
        from google.auth.exceptions import DefaultCredentialsError
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
    except ImportError as error:
        raise SheetAccessError(
            "google-authが不足しています。uv sync --lockedを実行してください"
        ) from error

    try:
        credentials, _ = google.auth.default(scopes=[READ_ONLY_SCOPE])
    except DefaultCredentialsError as error:
        raise SheetAccessError(
            "Google認証情報がありません。Google Cloud CLIでサービスアカウントのなりすまし（ADC）を設定してください。docs/context/KEYLESS_AUTH.md参照"
        ) from error
    if isinstance(credentials, service_account.Credentials):
        raise SheetAccessError(
            "長期有効なサービスアカウント秘密鍵JSONは使用できません。"
            "Google Cloud CLIのキーレスADC（なりすまし）に切り替えてください。"
            " docs/context/KEYLESS_AUTH.md参照"
        )
    return AuthorizedSession(credentials)


def _rows_to_frame(payload: Mapping[str, Any], sheet: str) -> pd.DataFrame:
    rows = payload.get("values", [])
    if not isinstance(rows, list) or not rows:
        raise WorkbookValidationError([ValidationIssue(sheet, 1, "見出し", "シートが空です")])
    if not isinstance(rows[0], list):
        raise WorkbookValidationError(
            [ValidationIssue(sheet, 1, "見出し", "表形式を確認してください")]
        )
    headers = rows[0]
    if any(not isinstance(name, str) or not name.strip() for name in headers):
        raise WorkbookValidationError([ValidationIssue(sheet, 1, "見出し", "列名が空です")])
    if len(headers) != len(set(headers)):
        raise WorkbookValidationError([ValidationIssue(sheet, 1, "見出し", "列名が重複しています")])
    if any(not isinstance(row, list) or len(row) > len(headers) for row in rows[1:]):
        raise WorkbookValidationError(
            [ValidationIssue(sheet, None, "行", "見出しと行の列数が一致しません")]
        )
    # Preserve the original 1-based spreadsheet row through DataFrame indices.
    padded = [row + [None] * (len(headers) - len(row)) for row in rows[1:]]
    return pd.DataFrame(padded, columns=headers, dtype=object)


def parse_batch_values(payload: Mapping[str, Any]) -> pd.DataFrame:
    """Validate two batchGet ranges; keep numeric prices and string IDs unchanged."""
    ranges = payload.get("valueRanges")
    if not isinstance(ranges, list) or len(ranges) != 2:
        raise SheetAccessError("Google Sheets APIから2つのシートの値を取得できませんでした")
    history = _rows_to_frame(ranges[0], HISTORY_SHEET)
    products = _rows_to_frame(ranges[1], PRODUCT_SHEET)
    return validate_frames(history, products)


def _spreadsheet_id(spreadsheet_id: str | None) -> str:
    sheet_id = (spreadsheet_id or os.getenv("GOOGLE_SHEET_ID", "")).strip()
    if not sheet_id:
        raise SheetAccessError(
            "GOOGLE_SHEET_IDが未設定です。共有シートのURLからIDを確認してください"
        )
    if not re.fullmatch(r"[A-Za-z0-9_-]{15,200}", sheet_id):
        raise SheetAccessError("GOOGLE_SHEET_IDの形式が不正です（URLではなくIDのみ指定）")
    return sheet_id


def _batch_params(ranges: tuple[str, str]) -> list[tuple[str, str]]:
    return [
        ("ranges", ranges[0]),
        ("ranges", ranges[1]),
        ("majorDimension", "ROWS"),
        ("valueRenderOption", "UNFORMATTED_VALUE"),
        ("dateTimeRenderOption", "FORMATTED_STRING"),
    ]


def _read_json(
    client: Any,
    url: str,
    params: list[tuple[str, str]],
    sleep: Callable[[float], None],
) -> Mapping[str, Any]:
    """Bounded retries for one GET; never expose credentials or response bodies."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.get(url, params=params, timeout=20)
        except RefreshError as error:
            raise SheetAccessError(
                "Googleの認証を更新できません。IAM Service Account Credentials APIの有効化、"
                "サービスアカウント単位のToken Creator権限、ADC再ログインを確認してください。"
            ) from error
        except Exception as error:
            # Do not include a secret-bearing exception's request headers/body.
            raise SheetAccessError(
                "Google Sheets APIへの接続に失敗しました。ネットワークを確認してください"
            ) from error
        status = response.status_code
        if status == 200:
            try:
                payload = response.json()
            except ValueError as error:
                raise SheetAccessError("Google Sheets APIの応答がJSONではありません") from error
            if not isinstance(payload, dict):
                raise SheetAccessError("Google Sheets APIの応答形式が不正です")
            return payload
        if status in RETRYABLE and attempt < MAX_RETRIES:
            sleep(2**attempt)
            continue
        if status in (401, 403):
            raise SheetAccessError(
                "Google認証または閲覧権限が不足しています。サービスアカウントの閲覧者共有とキーレスADCの設定を確認してください"
            )
        if status == 404:
            raise SheetAccessError(
                "スプレッドシートが見つかりません。IDと閲覧権限を確認してください"
            )
        if status == 400:
            raise SheetAccessError(
                "Google Sheets APIがシート名・範囲を認識できません。『日次入力』『価格履歴』『商品マスタ』を確認してください"
            )
        if status == 429:
            raise SheetAccessError(
                "Google Sheets APIの読み取り上限に達しました。時間をおいて実行してください"
            )
        raise SheetAccessError(f"Google Sheets APIがエラーを返しました（HTTP {status}）")
    raise AssertionError("unreachable")


def load_price_sheet(
    spreadsheet_id: str | None = None,
    *,
    session: Any | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> pd.DataFrame:
    """Legacy strict API; retained for existing callers and regression tests."""
    sheet_id = _spreadsheet_id(spreadsheet_id)
    client = session if session is not None else _authorized_session()
    payload = _read_json(
        client, API_ENDPOINT.format(spreadsheet_id=sheet_id), _batch_params(RANGES), sleep
    )
    return parse_batch_values(payload)


def _sheet_properties(payload: Mapping[str, Any]) -> dict[str, dict]:
    sheets = payload.get("sheets")
    if not isinstance(sheets, list) or not sheets:
        raise SheetAccessError("Google Sheets APIからシート構成を取得できませんでした")
    titles: dict[str, dict] = {}
    for sheet in sheets:
        if not isinstance(sheet, dict) or not isinstance(sheet.get("properties"), dict):
            raise SheetAccessError("Google Sheets APIのシート構成が不正です")
        title = sheet["properties"].get("title")
        if not isinstance(title, str) or not title or title in titles:
            raise SheetAccessError("Google Sheets APIのシート名が不正です")
        titles[title] = sheet["properties"]
    return titles


def _batch_rows(payload: Mapping[str, Any]) -> tuple[list[list], list[list]]:
    ranges = payload.get("valueRanges")
    if not isinstance(ranges, list) or len(ranges) != 2:
        raise SheetAccessError("Google Sheets APIから2つのシートの値を取得できませんでした")
    result = []
    for value_range in ranges:
        if not isinstance(value_range, dict):
            raise SheetAccessError("Google Sheets APIの読み取り範囲の形式が不正です")
        rows = value_range.get("values", [])
        if not isinstance(rows, list) or any(not isinstance(row, list) for row in rows):
            raise SheetAccessError("Google Sheets APIのセルの形式が不正です")
        result.append(rows)
    return result[0], result[1]


def load_price_sheet_result(
    spreadsheet_id: str | None = None,
    *,
    session: Any | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> ValidationResult:
    """Read the canonical input and isolate invalid observations.

    Discover sheet titles (one small metadata GET), then batch the two data ranges
    in a single GET. Presence of 日次入力 selects the daily layout; an invalid
    daily layout must fail explicitly, never fall back to an old derived history.
    """
    sheet_id = _spreadsheet_id(spreadsheet_id)
    client = session if session is not None else _authorized_session()
    titles = _sheet_properties(
        _read_json(
            client,
            METADATA_ENDPOINT.format(spreadsheet_id=sheet_id),
            [("fields", "sheets(properties(title,gridProperties(columnCount)))")],
            sleep,
        )
    )
    if PRODUCT_SHEET not in titles:
        raise WorkbookValidationError(
            [ValidationIssue(PRODUCT_SHEET, None, "シート", "商品マスタ シートがありません")]
        )
    daily = DAILY_SHEET in titles
    if not daily and HISTORY_SHEET not in titles:
        raise WorkbookValidationError(
            [
                ValidationIssue(
                    HISTORY_SHEET, None, "シート", "日次入力 または 価格履歴 シートが必要です"
                )
            ]
        )

    def grid_range(sheet: str, minimum: int, maximum: int) -> str:
        # Old sheets may have physically fewer columns. Requesting AP or D
        # unconditionally could exceed their grid limits.
        grid = titles[sheet].get("gridProperties", {})
        column_count = grid.get("columnCount") if isinstance(grid, dict) else None
        if type(column_count) is not int or column_count < minimum:
            raise WorkbookValidationError(
                [ValidationIssue(sheet, 1, "列", f"{sheet}の列数を確認してください")]
            )
        last_col = column_letter(min(column_count, maximum) - 1)
        return f"'{sheet}'!A:{last_col}"

    source_range = (
        grid_range(DAILY_SHEET, 2 * LEGACY_CAPACITY + 2, 2 * MAX_PRODUCTS + 2)
        if daily
        else grid_range(HISTORY_SHEET, 3, 4)
    )
    ranges = (source_range, grid_range(PRODUCT_SHEET, 2, 4))
    history, master = _batch_rows(
        _read_json(
            client, API_ENDPOINT.format(spreadsheet_id=sheet_id), _batch_params(ranges), sleep
        )
    )
    # A v2/v3 master marks the daily-input contract. If its source tab has been
    # renamed/deleted, do not misinterpret the generated price history as input.
    if (
        not daily
        and master
        and any(
            header in (MASTER_V2_COLUMNS[2], MASTER_V2_COLUMNS[3], MASTER_V3_COLUMNS[3])
            for header in master[0]
        )
    ):
        raise WorkbookValidationError(
            [
                ValidationIssue(
                    DAILY_SHEET,
                    None,
                    "シート",
                    "日次入力が見つかりません。タブ名を確認してください",
                )
            ]
        )
    return validate_daily_rows(history, master) if daily else validate_legacy_rows(history, master)
