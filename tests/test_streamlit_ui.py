"""Exercise the local UI using fictional records and no Google credentials."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "price_viewer" / "app.py"
SHEET_A = "A" * 20
SHEET_B = "B" * 20


def _new_app():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(APP_PATH), default_timeout=30).run()


def _result(rows=(), issues=(), quarantined=0):
    from price_viewer.quality import ValidationResult

    records = pd.DataFrame(
        [
            {
                "date": pd.Timestamp(day),
                "product_id": product,
                "product_name": "架空商品テスト",
                "price_jpy": price,
                "note": "",
                "excel_row": i + 3,
            }
            for i, (day, product, price) in enumerate(rows)
        ],
        columns=["date", "product_id", "product_name", "price_jpy", "note", "excel_row"],
    )
    return ValidationResult(
        records=records,
        issues=list(issues),
        candidate_count=len(records) + quarantined,
        quarantined_count=quarantined,
        layout="daily",
    )


def _mock_loader(monkeypatch, *responses):
    from price_viewer import sheets

    pending = iter(responses)
    calls = []

    def fake_load(spreadsheet_id):
        calls.append(spreadsheet_id)
        response = next(pending)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setenv("GOOGLE_SHEET_ID", SHEET_A)
    monkeypatch.setattr(sheets, "load_price_sheet_result", fake_load)
    return calls


def _select_sheet(app):
    return app.radio[0].set_value("非公開Googleスプレッドシート").run()


def _refresh(app):
    return app.button[0].click().run()


def _metrics(app):
    return {item.label: item.value for item in app.metric}


def test_demo_mode_renders_without_exception():
    app = _new_app()
    assert not app.exception
    assert any("商品価格の推移分析" in title.value for title in app.title)
    metrics = _metrics(app)
    assert metrics["分析可能な観測"] == "15件"
    assert metrics["隔離された観測"] == "0件"
    assert metrics["期間内の変化率"] == "-12.00%"
    assert any("架空" in warning.value for warning in app.warning)


def test_partial_data_and_single_observation(monkeypatch):
    from price_viewer.quality import QualityIssue

    result = _result(
        [("2026-01-01", "T001", 1234.56)],
        [QualityIssue("日次入力", 11, "価格", "価格が不正です", "日次入力!D11")],
        quarantined=1,
    )
    calls = _mock_loader(monkeypatch, result)
    app = _select_sheet(_new_app())
    assert not app.exception
    assert calls == [SHEET_A]
    metrics = _metrics(app)
    assert metrics["取得した観測候補"] == "2件"
    assert metrics["分析可能な観測"] == "1件"
    assert metrics["隔離された観測"] == "1件"
    assert metrics["期間の最初の観測値"] == "¥1,234.56"
    assert metrics["期間内の変化率"] == "算出不可"
    assert any("D11" in str(table.value) for table in app.dataframe)
    assert any("取得日時" in caption.value for caption in app.caption)


def test_successful_empty_refresh_replaces_old_snapshot(monkeypatch):
    from price_viewer.sheets import SheetAccessError

    calls = _mock_loader(
        monkeypatch,
        _result([("2026-01-01", "T001", 100)]),
        _result(),
        SheetAccessError("テスト用の接続障害"),
    )
    app = _select_sheet(_new_app())
    assert _metrics(app)["分析可能な観測"] == "1件"
    app = _refresh(app)
    assert not app.exception
    assert _metrics(app)["分析可能な観測"] == "0件"
    assert not app.selectbox
    app = _refresh(app)
    assert not app.exception
    assert _metrics(app)["分析可能な観測"] == "0件"
    assert not app.selectbox
    assert any("前回取得データ" in warning.value for warning in app.warning)
    assert calls == [SHEET_A, SHEET_A, SHEET_A]


def test_sheet_snapshot_is_session_and_id_specific(monkeypatch):
    from price_viewer.sheets import SheetAccessError

    calls = _mock_loader(
        monkeypatch,
        _result([("2026-01-01", "T001", 100)]),
        SheetAccessError("テスト用の接続障害"),
        SheetAccessError("別シートの接続障害"),
    )
    app = _select_sheet(_new_app())
    initial_time = next(
        caption.value.split("（")[0] for caption in app.caption if "取得日時：" in caption.value
    )
    app = app.run()
    assert calls == [SHEET_A]  # No API request for rerenders inside five minutes.
    app = _refresh(app)
    assert not app.exception
    assert _metrics(app)["分析可能な観測"] == "1件"
    assert any("前回取得データ" in warning.value for warning in app.warning)
    assert any(
        caption.value.startswith(initial_time) and "前回取得" in caption.value
        for caption in app.caption
    )
    app = app.radio[0].set_value("架空デモデータ").run()
    assert _metrics(app)["分析可能な観測"] == "15件"
    assert not app.error
    monkeypatch.setenv("GOOGLE_SHEET_ID", SHEET_B)
    app = _select_sheet(app)
    assert not app.exception
    assert not app.metric
    assert not app.selectbox
    assert any("取得済みデータがありません" in info.value for info in app.info)
    assert calls == [SHEET_A, SHEET_A, SHEET_B]


def test_refresh_resets_outdated_date_bounds(monkeypatch):
    calls = _mock_loader(
        monkeypatch,
        _result([("2026-01-01", "T001", 100), ("2026-06-01", "T001", 110)]),
        _result([("2026-03-01", "T001", 120), ("2026-04-01", "T001", 130)]),
    )
    app = _select_sheet(_new_app())
    app = app.date_input[0].set_value(date(2026, 2, 1)).run()
    assert not app.exception
    app = _refresh(app)
    assert not app.exception
    assert app.date_input[0].value == date(2026, 3, 1)
    assert app.date_input[1].value == date(2026, 4, 1)
    assert calls == [SHEET_A, SHEET_A]


def test_structural_failure_reports_issues_without_analysis(monkeypatch):
    from price_viewer.validation import ValidationIssue, WorkbookValidationError

    _mock_loader(
        monkeypatch,
        WorkbookValidationError([ValidationIssue("日次入力", 1, "B1", "見出しが不正です")]),
    )
    app = _select_sheet(_new_app())
    assert not app.exception
    assert app.error
    assert any("B1" in str(table.value) for table in app.dataframe)
    assert not app.metric
    assert not app.selectbox


def test_two_sessions_do_not_share_snapshots(monkeypatch):
    from price_viewer.sheets import SheetAccessError

    calls = _mock_loader(
        monkeypatch,
        _result([("2026-01-01", "T001", 100)]),
        SheetAccessError("テスト用の接続障害"),
    )
    first = _select_sheet(_new_app())
    assert _metrics(first)["分析可能な観測"] == "1件"
    second = _select_sheet(_new_app())
    assert not second.exception
    assert not second.metric
    assert any("取得済みデータがありません" in info.value for info in second.info)
    assert calls == [SHEET_A, SHEET_A]


def test_fractional_figure_hover_preserves_amount():
    from price_viewer.charts import format_price_jpy, price_line_chart

    assert format_price_jpy(1000.125) == "¥1,000.125"
    assert format_price_jpy(1000.0) == "¥1,000"
    records = pd.DataFrame({"date": [pd.Timestamp("2026-01-01")], "price_jpy": [1000.125]})
    figure = price_line_chart(records, "架空データ")
    assert list(figure.data[0].text) == ["¥1,000.125"]
    assert list(figure.data[0].y) == [1000.125]


def test_twenty_products_select_last_and_only_observed_products(monkeypatch):
    rows = [("2026-01-01", f"P{i:03d}", i * 100) for i in range(1, 21)]
    calls = _mock_loader(monkeypatch, _result(rows), _result([rows[-1]]))
    app = _select_sheet(_new_app())
    assert not app.exception
    assert len(app.selectbox[0].options) == 20
    app = app.selectbox[0].set_value("P020").run()
    assert not app.exception
    assert _metrics(app)["期間の最初の観測値"] == "¥2,000"
    app = _refresh(app)
    assert not app.exception
    assert len(app.selectbox[0].options) == 1
    assert "P020" in app.selectbox[0].options[0]
    assert calls == [SHEET_A, SHEET_A]


def test_launcher_defaults_to_real_only_with_configured_sheet(monkeypatch):
    calls = _mock_loader(monkeypatch, _result([("2026-01-01", "P001", 100)]))
    monkeypatch.setenv("PRICE_VIEWER_DEFAULT_SOURCE", "sheet")
    app = _new_app()
    assert not app.exception
    assert app.radio[0].value == "非公開Googleスプレッドシート"
    assert _metrics(app)["分析可能な観測"] == "1件"
    assert calls == [SHEET_A]


def test_launcher_demo_does_not_connect_even_with_sheet_id(monkeypatch):
    calls = _mock_loader(monkeypatch)
    monkeypatch.setenv("PRICE_VIEWER_DEFAULT_SOURCE", "demo")
    app = _new_app()
    assert not app.exception
    assert app.radio[0].value == "架空デモデータ"
    assert calls == []
