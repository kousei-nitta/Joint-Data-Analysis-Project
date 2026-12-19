"""Normalize Sheets API values while quarantining only invalid observations.

Layout/contract failures are deliberately fatal. The old strict validator remains
available for existing callers. Neither validator modifies the source workbook.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from math import isfinite
from numbers import Real

import pandas as pd

from price_viewer.validation import (
    HISTORY_COLUMNS,
    HISTORY_SHEET,
    PRODUCT_COLUMNS,
    PRODUCT_SHEET,
    ValidationIssue,
    WorkbookValidationError,
)

DAILY_SHEET = "日次入力"
LEGACY_CAPACITY = 10
MAX_PRODUCTS = 20
SLOT_IDS = tuple(f"P{i:03d}" for i in range(1, MAX_PRODUCTS + 1))
MASTER_V2_COLUMNS = (*PRODUCT_COLUMNS, "使用停止", "登録状態")
MASTER_V3_COLUMNS = (*PRODUCT_COLUMNS, "使用停止", "登録状態（20枠）")
RECORD_COLUMNS = (
    "date",
    "product_id",
    "product_name",
    "price_jpy",
    "note",
    "excel_row",
    "source_cell",
)
_FORMULA_ERRORS = frozenset(
    {"#ERROR!", "#N/A", "#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#NUM!", "#NULL!"}
)
_DATE_PATTERN = re.compile(r"^(\d{4})([-/])(\d{1,2})\2(\d{1,2})$")


@dataclass(frozen=True)
class QualityIssue(ValidationIssue):
    """An actionable issue without copying potentially private input values."""

    source_cell: str = ""

    def as_dict(self) -> dict[str, str | int | None]:
        return {**super().as_dict(), "セル": self.source_cell}


@dataclass(frozen=True)
class ValidationResult:
    """Validated records and diagnostics for one successful, structurally valid read.

    Candidate and quarantine counts refer to actual attempted price observations,
    not issue count: one observation can have multiple issues. Master/layout
    warnings can also exist without a corresponding observation.
    """

    records: pd.DataFrame
    issues: list[QualityIssue]
    candidate_count: int
    quarantined_count: int
    layout: str


@dataclass(frozen=True)
class _Candidate:
    sheet: str
    row: int
    date_col: int
    price_col: int
    id_col: int
    note_col: int | None
    raw_date: object
    raw_id: object
    raw_price: object
    raw_note: object

    @property
    def source_cell(self) -> str:
        return _cell(self.sheet, self.row, self.price_col)


def column_letter(column: int) -> str:
    """Convert a zero-based column to A1 notation (including AA and beyond)."""
    label = ""
    index = column + 1
    while index:
        index, remainder = divmod(index - 1, 26)
        label = chr(ord("A") + remainder) + label
    return label


def _cell(sheet: str, row: int, column: int) -> str:
    return f"{sheet}!{column_letter(column)}{row}"


def _issue(sheet: str, row: int, col: int, label: str, message: str) -> QualityIssue:
    return QualityIssue(sheet, row, label, message, _cell(sheet, row, col))


def _fatal(sheet: str, row: int, col: int, label: str, message: str) -> None:
    raise WorkbookValidationError([_issue(sheet, row, col, label, message)])


def _blank(value: object) -> bool:
    # The Sheets values API omits trailing blank values or returns empty strings.
    # Do not consider spaces, numeric zero or non-finite values to be blank.
    return value is None or (isinstance(value, str) and value == "")


def _formula_error(value: object) -> bool:
    return isinstance(value, str) and value.strip() in _FORMULA_ERRORS


def _text(value: object) -> str | None:
    if not isinstance(value, str) or _formula_error(value):
        return None
    return value.strip() or None


def _timestamp(value: object) -> pd.Timestamp | None:
    if not isinstance(value, str):
        return None
    match = _DATE_PATTERN.fullmatch(value.strip())
    if not match:
        return None
    year, _, month, day = match.groups()
    try:
        return pd.Timestamp(date(int(year), int(month), int(day)))
    except (ValueError, TypeError, OverflowError):
        return None


def _date_issue(sheet: str, row: int, col: int, value: object) -> QualityIssue:
    if _blank(value):
        message = "確認日が未入力です"
    elif _formula_error(value):
        message = "確認日セルの数式にエラーがあります"
    else:
        message = "有効な日付ではありません"
    return _issue(sheet, row, col, "確認日", message)


def _positive_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        amount = float(value)
        if not isfinite(amount) or amount <= 0:
            return None
        return amount
    except (ValueError, TypeError, OverflowError):
        return None


def _padded_rows(rows: list[list], sheet: str, max_width: int) -> list[list]:
    if not isinstance(rows, list):
        _fatal(sheet, 1, 0, "表", "表形式のデータを取得できませんでした")
    padded = []
    for row_num, row in enumerate(rows, start=1):
        if not isinstance(row, list) or len(row) > max_width:
            _fatal(sheet, row_num, 0, "表", "契約で定めた列数を超えているか、行形式が不正です")
        padded.append(row + [None] * (max_width - len(row)))
    return padded


def _headers(rows: list[list], sheet: str, required: tuple[str, ...], max_width: int) -> list[str]:
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], list):
        _fatal(sheet, 1, 0, "見出し", "見出しを取得できませんでした")
    headers = rows[0]
    if not headers or len(headers) > max_width or any(_text(v) is None for v in headers):
        _fatal(sheet, 1, 0, "見出し", "列数または空の見出しを確認してください")
    if len(headers) != len(set(headers)):
        _fatal(sheet, 1, 0, "見出し", "見出しが重複しています")
    for name in required:
        if name not in headers:
            _fatal(sheet, 1, 0, name, "必須の見出しがありません")
    return headers


def _master(rows: list[list]) -> tuple[dict[str, str], list[QualityIssue], int | None]:
    """Master identity/name are authoritative, not the derived status text."""
    columns = _headers(rows, PRODUCT_SHEET, PRODUCT_COLUMNS, 4)
    capacity = {MASTER_V2_COLUMNS: LEGACY_CAPACITY, MASTER_V3_COLUMNS: MAX_PRODUCTS}.get(
        tuple(columns)
    )
    slots = SLOT_IDS[:capacity] if capacity is not None else ()
    if len(columns) != 2 and capacity is None:
        _fatal(PRODUCT_SHEET, 1, 0, "見出し", "商品マスタの列構成が入力契約と一致しません")
    entries = _padded_rows(rows, PRODUCT_SHEET, len(columns))[1:]
    id_col, name_col = columns.index("商品ID"), columns.index("商品名")
    ids_by_row = {_row: _text(row[id_col]) for _row, row in enumerate(entries, start=2)}
    id_counts = Counter(identifier for identifier in ids_by_row.values() if identifier is not None)
    names: dict[str, str] = {}
    issues: list[QualityIssue] = []
    for row_num, row in enumerate(entries, start=2):
        if all(_blank(value) for value in row):
            continue
        identifier = ids_by_row[row_num]
        name = _text(row[name_col])
        invalid_id = False
        if identifier is None:
            issues.append(
                _issue(PRODUCT_SHEET, row_num, id_col, "商品ID", "文字列の商品IDを入力してください")
            )
            invalid_id = True
        elif capacity is not None and (identifier not in slots or identifier != row[id_col]):
            issues.append(
                _issue(PRODUCT_SHEET, row_num, id_col, "商品ID", "所定の固定商品IDと一致しません")
            )
            invalid_id = True
        elif id_counts[identifier] > 1:
            issues.append(
                _issue(
                    PRODUCT_SHEET, row_num, id_col, "商品ID", "商品マスタ内で商品IDが重複しています"
                )
            )
            invalid_id = True

        # Empty names are intentional reservation slots only in a fixed-slot master.
        reserved = capacity is not None and _blank(row[name_col])
        if name is None and not reserved:
            issues.append(
                _issue(PRODUCT_SHEET, row_num, name_col, "商品名", "有効な商品名がありません")
            )
        if capacity is not None:
            stopped = row[2]
            if (not _blank(stopped) and not isinstance(stopped, bool)) or (
                reserved and stopped is True
            ):
                issues.append(
                    _issue(
                        PRODUCT_SHEET,
                        row_num,
                        2,
                        "使用停止",
                        "使用停止のチェック欄を確認してください",
                    )
                )
            if _formula_error(row[3]):
                issues.append(
                    _issue(
                        PRODUCT_SHEET, row_num, 3, "登録状態", "登録状態の数式にエラーがあります"
                    )
                )
        # Usage stopping cannot invalidate historical observations. The status
        # is for controlling new input in the source sheet, and there is no stop date.
        if not invalid_id and identifier is not None and name is not None:
            names[identifier] = name
    if capacity is not None:
        missing_slots = sum(identifier not in id_counts for identifier in slots)
        if missing_slots:
            issues.append(
                _issue(
                    PRODUCT_SHEET,
                    1,
                    id_col,
                    "商品ID",
                    f"固定{capacity}枠のうち{missing_slots}枠がありません。商品IDを削除しないでください",
                )
            )
    return names, issues, capacity


def _legacy_candidates(rows: list[list]) -> list[_Candidate]:
    columns = _headers(rows, HISTORY_SHEET, HISTORY_COLUMNS, 4)
    entries = _padded_rows(rows, HISTORY_SHEET, len(columns))[1:]
    date_col = columns.index("確認日")
    id_col = columns.index("商品ID")
    price_col = columns.index("価格")
    note_col = columns.index("備考") if "備考" in columns else None
    return [
        _Candidate(
            HISTORY_SHEET,
            row_num,
            date_col,
            price_col,
            id_col,
            note_col,
            row[date_col],
            row[id_col],
            row[price_col],
            row[note_col] if note_col is not None else None,
        )
        for row_num, row in enumerate(entries, start=2)
        if not all(_blank(v) for v in row)
    ]


def _daily_candidates(
    rows: list[list], fixed_capacity: int | None
) -> tuple[list[_Candidate], list[QualityIssue]]:
    # Price and note vectors share fixed IDs, not the master row order. A mismatch
    # in the header can attach an old observation to the wrong product: fail closed.
    capacity = fixed_capacity or LEGACY_CAPACITY
    width = 2 * capacity + 2
    padded = _padded_rows(rows, DAILY_SHEET, width)
    if len(padded) < 2 or padded[0][0] != "商品ID（固定）" or padded[1][0] != "確認日":
        _fatal(DAILY_SHEET, 1, 0, "見出し", "固定商品ID行・確認日行を確認してください")
    fixed_ids = []
    for slot in range(capacity):
        price_col, note_col = slot + 1, slot + capacity + 1
        price_id, note_id = padded[0][price_col], padded[0][note_col]
        if _blank(price_id) and _blank(note_id):
            identifier = None
        elif (
            _text(price_id) is None
            or _text(note_id) is None
            or price_id != note_id
            or _text(price_id) != price_id
        ):
            _fatal(DAILY_SHEET, 1, price_col, "商品ID", "価格欄と備考欄の固定商品IDが一致しません")
        else:
            identifier = price_id
        if fixed_capacity is not None and identifier != SLOT_IDS[slot]:
            _fatal(DAILY_SHEET, 1, price_col, "商品ID", "固定商品IDが所定の列と一致しません")
        if identifier is not None and identifier in fixed_ids:
            _fatal(DAILY_SHEET, 1, price_col, "商品ID", "日次入力の固定商品IDが重複しています")
        fixed_ids.append(identifier)

    candidates: list[_Candidate] = []
    issues: list[QualityIssue] = []
    date_rows: dict[pd.Timestamp, list[int]] = defaultdict(list)
    for row_num, row in enumerate(padded[2:], start=3):
        # The final column is only an advisory derived status. A value there alone is not
        # a candidate, and any error in that formula cannot corrupt observations.
        if not _blank(row[0]):
            timestamp = _timestamp(row[0])
            if timestamp is None:
                issues.append(_date_issue(DAILY_SHEET, row_num, 0, row[0]))
            else:
                date_rows[timestamp].append(row_num)
        for slot, identifier in enumerate(fixed_ids):
            price_col, note_col = slot + 1, slot + capacity + 1
            if _blank(row[price_col]) and _blank(row[note_col]):
                continue  # Ordinary missing observation, not zero and not a failure.
            candidates.append(
                _Candidate(
                    DAILY_SHEET,
                    row_num,
                    0,
                    price_col,
                    price_col,
                    note_col,
                    row[0],
                    identifier,
                    row[price_col],
                    row[note_col],
                )
            )
    for repeated in date_rows.values():
        if len(repeated) > 1:
            for row_num in repeated:
                issues.append(
                    _issue(
                        DAILY_SHEET, row_num, 0, "確認日", "同じ日付の行が複数あります（1日1行）"
                    )
                )
    return candidates, issues


def _records_frame(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame.from_records(rows, columns=list(RECORD_COLUMNS))
    frame = frame.astype(
        {
            "date": "datetime64[us]",
            "product_id": "object",
            "product_name": "object",
            "price_jpy": "float64",
            "note": "object",
            "excel_row": "int64",
            "source_cell": "object",
        }
    )
    return frame.sort_values(["product_id", "date"]).reset_index(drop=True)


def _validate(
    candidates: list[_Candidate],
    names: dict[str, str],
    issues: list[QualityIssue],
    layout: str,
) -> ValidationResult:
    keys = [(_text(candidate.raw_id), _timestamp(candidate.raw_date)) for candidate in candidates]
    counts = Counter(key for key in keys if None not in key)
    rows: list[dict] = []
    for candidate, key in zip(candidates, keys):
        identifier, timestamp = key
        sheet, row = candidate.sheet, candidate.row
        valid = True
        if timestamp is None:
            issues.append(_date_issue(sheet, row, candidate.date_col, candidate.raw_date))
            valid = False
        if identifier not in names:
            label = (
                "未登録または商品マスタで不正な商品IDです" if identifier else "商品IDがありません"
            )
            # In the wide layout, the observation slot is the most useful input
            # coordinate (the immutable header ID may still be valid but reserved).
            issues.append(_issue(sheet, row, candidate.id_col, "商品ID", label))
            valid = False
        amount = _positive_number(candidate.raw_price)
        if amount is None:
            message = (
                "備考が入力されていますが、価格がありません"
                if _blank(candidate.raw_price) and not _blank(candidate.raw_note)
                else "0より大きい有限の数値（日本円）を入力してください"
            )
            if _formula_error(candidate.raw_price):
                message = "価格セルの数式にエラーがあります"
            issues.append(_issue(sheet, row, candidate.price_col, "価格", message))
            valid = False
        if _formula_error(candidate.raw_note):
            assert candidate.note_col is not None
            issues.append(
                _issue(sheet, row, candidate.note_col, "備考", "備考セルの数式にエラーがあります")
            )
            valid = False
        # Count competing attempts even if one of their prices is malformed. It
        # would be unsafe to silently choose the other observation.
        if counts[key] > 1:
            issues.append(
                _issue(
                    sheet,
                    row,
                    candidate.price_col,
                    "確認日・商品ID",
                    "同一商品・同日の観測が重複しています",
                )
            )
            valid = False
        if valid:
            rows.append(
                {
                    "date": timestamp,
                    "product_id": identifier,
                    "product_name": names[identifier],
                    "price_jpy": amount,
                    "note": "" if _blank(candidate.raw_note) else str(candidate.raw_note),
                    "excel_row": row,
                    "source_cell": candidate.source_cell,
                }
            )
    return ValidationResult(
        records=_records_frame(rows),
        issues=list(dict.fromkeys(issues)),
        candidate_count=len(candidates),
        quarantined_count=len(candidates) - len(rows),
        layout=layout,
    )


def validate_legacy_rows(history: list[list], master: list[list]) -> ValidationResult:
    """Validate the legacy vertical table (one candidate per nonblank input row)."""
    names, issues, _ = _master(master)
    return _validate(_legacy_candidates(history), names, issues, "legacy")


def validate_daily_rows(daily: list[list], master: list[list]) -> ValidationResult:
    """Validate daily values directly, independent of the generated history formula."""
    names, issues, capacity = _master(master)
    candidates, warnings = _daily_candidates(daily, capacity)
    return _validate(candidates, names, [*issues, *warnings], "daily")
