"""Data-quality cases are simulated in memory; no real Sheets/API data is used."""

import math

import pandas as pd
import pytest

from price_viewer.quality import (
    LEGACY_CAPACITY,
    MASTER_V2_COLUMNS,
    MASTER_V3_COLUMNS,
    MAX_PRODUCTS,
    RECORD_COLUMNS,
    SLOT_IDS,
    ValidationResult,
    validate_daily_rows,
    validate_legacy_rows,
)
from price_viewer.validation import WorkbookValidationError

LEGACY_HEADERS = ["確認日", "商品ID", "価格", "備考"]
MASTER_HEADERS = ["商品ID", "商品名"]


def daily_rows(*rows, slots=SLOT_IDS[:LEGACY_CAPACITY], capacity=LEGACY_CAPACITY):
    """Precede sparse fake data with the two fixed-layout header rows."""
    ids = list(slots) + [None] * (capacity - len(slots))
    return [
        ["商品ID（固定）", *ids, *ids, "自動判定"],
        ["確認日", *["架空商品"] * capacity, *["備考"] * capacity, "入力チェック"],
        *[list(row) for row in rows],
    ]


def v2_master(*registered, capacity=LEGACY_CAPACITY):
    names = {identifier: (name, stopped) for identifier, name, stopped in registered}
    return [
        list(MASTER_V2_COLUMNS if capacity == LEGACY_CAPACITY else MASTER_V3_COLUMNS),
        *[
            [identifier, name, stopped, "未登録" if name == "" else "使用中"]
            for identifier in SLOT_IDS[:capacity]
            for name, stopped in [names.get(identifier, ("", False))]
        ],
    ]


def sparse_row(day=None, prices=None, notes=None, derived=None, capacity=LEGACY_CAPACITY):
    """Create a row by 1-based product slot number, never by a real observation."""
    row = [day] + [None] * (2 * capacity + 1)
    for slot, price in (prices or {}).items():
        row[slot] = price
    for slot, note in (notes or {}).items():
        row[capacity + slot] = note
    row[2 * capacity + 1] = derived
    return row


def test_daily_direct_type_preservation_and_exact_source_cells():
    master = v2_master(("P001", "架空A", False), ("P002", "架空B", True))
    # Duplicate human-readable names or reordering master rows must not control
    # which observation belongs to which product: only the fixed ID matters.
    master[1:] = reversed(master[1:])
    result = validate_daily_rows(
        daily_rows(
            sparse_row("2026/2/2", {1: 90.5, 2: 80}, {2: "架空の備考"}),
            [],
            sparse_row("2026-02-01", {1: 100}),
        ),
        master,
    )
    assert isinstance(result, ValidationResult)
    assert result.layout == "daily"
    assert result.candidate_count == len(result.records) == 3
    assert result.quarantined_count == 0
    assert not result.issues
    assert list(result.records.columns) == list(RECORD_COLUMNS)
    assert result.records["product_id"].tolist() == ["P001", "P001", "P002"]
    assert result.records["product_name"].tolist() == ["架空A", "架空A", "架空B"]
    assert result.records["price_jpy"].tolist() == [100, 90.5, 80]
    assert result.records["note"].tolist() == ["", "", "架空の備考"]
    assert result.records["excel_row"].tolist() == [5, 3, 3]
    assert result.records["source_cell"].tolist() == ["日次入力!B5", "日次入力!B3", "日次入力!C3"]
    assert pd.api.types.is_datetime64_any_dtype(result.records["date"])


def test_current_daily_partial_id_header_and_legacy_master_work_before_migration():
    master = [MASTER_HEADERS, ["001", "架空商品A"], ["1", "架空商品B"]]
    result = validate_daily_rows(daily_rows(["2026-02-01", 10, 20], slots=("001", "1")), master)
    assert result.records["product_id"].tolist() == ["001", "1"]
    assert result.candidate_count == 2
    assert result.quarantined_count == 0
    assert not result.issues


@pytest.mark.parametrize("layout", ["legacy", "daily"])
def test_empty_data_has_normalized_columns_and_types(layout):
    if layout == "daily":
        result = validate_daily_rows(
            daily_rows([], ["2026-02-01"], sparse_row(derived="#REF!")),
            v2_master(),
        )
    else:
        result = validate_legacy_rows([LEGACY_HEADERS, ["", "", "", ""], []], [MASTER_HEADERS])
    assert result.candidate_count == result.quarantined_count == 0
    assert result.records.empty
    assert not result.issues
    assert list(result.records.columns) == list(RECORD_COLUMNS)
    assert pd.api.types.is_datetime64_any_dtype(result.records["date"])
    assert pd.api.types.is_numeric_dtype(result.records["price_jpy"])
    assert pd.api.types.is_integer_dtype(result.records["excel_row"])


@pytest.mark.parametrize(
    "bad_price", [0, -1, True, "1,000", " ", float("inf"), float("nan"), "#REF!"]
)
def test_daily_bad_price_is_not_missing_and_other_slot_survives(bad_price):
    result = validate_daily_rows(
        daily_rows(["2026-02-01", bad_price, 20]),
        v2_master(("P001", "架空A", False), ("P002", "架空B", False)),
    )
    assert result.candidate_count == 2
    assert result.quarantined_count == 1
    assert result.records["product_id"].tolist() == ["P002"]
    assert result.issues[0].source_cell == "日次入力!B3"
    assert result.issues[0].as_dict()["セル"] == "日次入力!B3"
    assert math.isfinite(result.records["price_jpy"].iloc[0])


def test_daily_missing_dates_notes_only_and_unassigned_slots_are_quarantined():
    result = validate_daily_rows(
        daily_rows(
            sparse_row(None, {1: 100}),
            sparse_row("2026-02-30", {1: 100}),
            sparse_row("2026/2/1", {2: 70}, {1: "備考だけ"}),
            sparse_row("2026/2/2", {1: 20}, {1: "#ERROR!"}),
            sparse_row("2026/2/3", {3: 10}),
            slots=("P001", "P002"),
        ),
        [MASTER_HEADERS, ["P001", "架空A"], ["P002", "架空B"]],
    )
    assert result.candidate_count == 6
    assert result.quarantined_count == 5
    assert result.records["source_cell"].tolist() == ["日次入力!C5"]
    assert {issue.source_cell for issue in result.issues} >= {
        "日次入力!A3",
        "日次入力!A4",
        "日次入力!B5",
        "日次入力!L6",
        "日次入力!D7",
    }


def test_daily_reservation_stop_and_duplicate_product_ids():
    master = v2_master(("P001", "架空A", True), ("P002", "架空B", False))
    # D is informational; its formula cannot make clean source prices invalid.
    master[1][3] = "#REF!"
    master[2][0] = "P001"
    result = validate_daily_rows(daily_rows(["2026-02-01", 10, 11, 12]), master)
    assert result.records.empty
    assert result.candidate_count == result.quarantined_count == 3
    assert {issue.source_cell for issue in result.issues} >= {
        "商品マスタ!A2",
        "商品マスタ!A3",
        "商品マスタ!D2",
        "日次入力!B3",
        "日次入力!C3",
        "日次入力!D3",
    }
    assert all("架空A" not in issue.message for issue in result.issues)


def test_daily_duplicate_attempts_on_same_date_quarantine_both_not_other_products():
    result = validate_daily_rows(
        daily_rows(["2026-02-01", 10, 20], ["2026/2/1", "bad"], ["2026/2/2", 30]),
        v2_master(("P001", "架空A", False), ("P002", "架空B", False)),
    )
    assert result.candidate_count == 4
    assert result.quarantined_count == 2
    assert result.records["price_jpy"].tolist() == [30, 20]
    duplicate_locations = {
        issue.source_cell for issue in result.issues if issue.column == "確認日・商品ID"
    }
    assert duplicate_locations == {"日次入力!B3", "日次入力!B4"}
    assert {issue.source_cell for issue in result.issues} >= {"日次入力!A3", "日次入力!A4"}


def test_legacy_bad_record_missing_price_leading_zero_and_source_locations():
    result = validate_legacy_rows(
        [
            LEGACY_HEADERS,
            ["2026/2/1", "001", 100, "架空"],
            [],
            ["2026-02-01", "1", 75],
            ["2026-02-02", "001", 0],
            ["2026-02-03", "001"],
            ["2026-02-04", 1, 80],
        ],
        [MASTER_HEADERS, ["001", "架空A"], ["1", "架空B"]],
    )
    assert result.layout == "legacy"
    assert result.candidate_count == 5 and result.quarantined_count == 3
    assert result.records["product_id"].tolist() == ["001", "1"]
    assert result.records["source_cell"].tolist() == ["価格履歴!C2", "価格履歴!C4"]
    assert {issue.source_cell for issue in result.issues} == {
        "価格履歴!C5",
        "価格履歴!C6",
        "価格履歴!B7",
    }


def test_legacy_duplicate_master_and_observation_attempts_are_not_first_wins():
    result = validate_legacy_rows(
        [
            LEGACY_HEADERS,
            ["2026/2/1", "001", 10],
            ["2026-02-01", "001", 0],
            ["2026-02-02", "002", 30],
        ],
        [MASTER_HEADERS, ["001", "架空A"], ["002", "架空B"], ["002", "架空C"]],
    )
    assert result.records.empty
    assert result.quarantined_count == result.candidate_count == 3
    assert {issue.source_cell for issue in result.issues} >= {
        "価格履歴!C2",
        "価格履歴!C3",
        "価格履歴!B4",
        "商品マスタ!A3",
        "商品マスタ!A4",
    }


def test_legacy_blank_name_is_not_a_valid_reservation():
    result = validate_legacy_rows(
        [LEGACY_HEADERS, ["2026/2/1", "001", 100]],
        [MASTER_HEADERS, ["001", ""]],
    )
    assert result.quarantined_count == 1
    assert {issue.source_cell for issue in result.issues} == {"商品マスタ!B2", "価格履歴!B2"}


@pytest.mark.parametrize(
    "damage",
    [
        "id-row",
        "date-row",
        "mismatch",
        "duplicate",
        "numeric",
        "swapped",
        "missing-slot",
        "extra-column",
    ],
)
def test_daily_header_failures_are_structural_not_partial(damage):
    rows = daily_rows(["2026/2/1", 10])
    if damage == "id-row":
        rows[0][0] = "名前"
    elif damage == "date-row":
        rows[1][0] = "誤った見出し"
    elif damage == "mismatch":
        rows[0][11] = "P010"
    elif damage == "duplicate":
        rows[0][2] = rows[0][12] = "P001"
    elif damage == "numeric":
        rows[0][1] = rows[0][11] = 1
    elif damage == "swapped":
        rows[0][1], rows[0][2] = rows[0][2], rows[0][1]
        rows[0][11], rows[0][12] = rows[0][12], rows[0][11]
    elif damage == "missing-slot":
        rows[0][1] = rows[0][11] = None
    else:
        rows[2] = [None] * 23
    with pytest.raises(WorkbookValidationError):
        validate_daily_rows(rows, v2_master(("P001", "架空A", False)))


@pytest.mark.parametrize(
    "broken_headers",
    [
        [],
        [["確認日", "商品ID"]],
        [["確認日", "商品ID", "価格", "価格"]],
        [["確認日", "商品ID", "価格", ""]],
    ],
)
def test_legacy_bad_headers_are_structural(broken_headers):
    with pytest.raises(WorkbookValidationError):
        validate_legacy_rows(broken_headers, [MASTER_HEADERS])


def test_master_header_damage_is_structural():
    with pytest.raises(WorkbookValidationError):
        validate_daily_rows(daily_rows(), [["商品ID", "商品名", "使用停止"]])


def test_missing_master_slot_and_advisory_formula_error_do_not_discard_valid_data():
    master = v2_master(("P001", "架空A", True), ("P002", "架空B", False))
    master[1][3] = "#REF!"
    master.pop()  # Remove a reservation row without any observations.
    result = validate_daily_rows(daily_rows(["2026-02-01", 10]), master)
    assert result.candidate_count == 1
    assert result.quarantined_count == 0
    assert result.records["product_id"].tolist() == ["P001"]
    assert {issue.source_cell for issue in result.issues} == {"商品マスタ!A1", "商品マスタ!D2"}


def test_invalid_date_is_reported_once_even_with_multiple_product_attempts():
    result = validate_daily_rows(
        daily_rows(["#REF!", 10, 20]),
        v2_master(("P001", "架空A", False), ("P002", "架空B", False)),
    )
    assert result.candidate_count == result.quarantined_count == 2
    assert len(result.issues) == 1
    assert result.issues[0].source_cell == "日次入力!A3"
    assert "数式" in result.issues[0].message


def daily20(*rows):
    return daily_rows(*rows, slots=SLOT_IDS, capacity=MAX_PRODUCTS)


def master20(*registered):
    return v2_master(*registered, capacity=MAX_PRODUCTS)


def test_twenty_slots_all_registered_one_year():
    master = master20(*[(identifier, f"架空{i}", False) for i, identifier in enumerate(SLOT_IDS)])
    dates = pd.date_range("2025-01-01", periods=365)
    result = validate_daily_rows(
        daily20(
            *[
                sparse_row(
                    day.strftime("%Y-%m-%d"),
                    {i: 100 + i for i in range(1, 21)},
                    {20: "架空備考"},
                    capacity=20,
                )
                for day in dates
            ]
        ),
        master,
    )
    assert result.candidate_count == len(result.records) == 7300
    assert result.quarantined_count == 0 and not result.issues
    assert result.records.product_id.nunique() == 20
    last = result.records[result.records.product_id == "P020"].iloc[-1]
    assert last.source_cell == "日次入力!U367" and last.note == "架空備考"


def test_twenty_slots_empty_and_sparse_registration():
    empty = validate_daily_rows(daily20(), master20())
    assert empty.records.empty and empty.candidate_count == 0 and not empty.issues
    result = validate_daily_rows(
        daily20(
            sparse_row("2026-02-01", {1: 100, 20: 200}, {20: "備考"}, capacity=20),
            sparse_row("2026-02-02", {20: 200}, {20: "#REF!"}, capacity=20),
        ),
        master20(("P020", "架空商品", True)),
    )
    assert result.candidate_count == 3 and result.quarantined_count == 2
    assert result.records.product_id.tolist() == ["P020"]
    assert {issue.source_cell for issue in result.issues} == {"日次入力!B3", "日次入力!AO4"}


def test_twenty_slots_reject_extra_product_and_broken_layout():
    master = master20(("P020", "架空商品", False))
    master.append(["P021", "対象外", False, "使用中"])
    result = validate_daily_rows(daily20(sparse_row("2026-02-01", {20: 100}, capacity=20)), master)
    assert result.records.product_id.tolist() == ["P020"]
    assert {issue.source_cell for issue in result.issues} == {"商品マスタ!A22"}
    with pytest.raises(WorkbookValidationError):
        validate_daily_rows(daily_rows(), master)
    with pytest.raises(WorkbookValidationError):
        validate_daily_rows(daily20(), v2_master())
    rows = daily20()
    rows[0][40] = None
    with pytest.raises(WorkbookValidationError):
        validate_daily_rows(rows, master)
