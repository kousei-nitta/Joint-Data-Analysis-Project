"""Offline export and quality-report regressions using fictional observations."""

import json
import sys

import pandas as pd
import pytest

from price_viewer.demo_data import make_demo_records
from price_viewer.quality import QualityIssue, ValidationResult
from price_viewer.sheets import SheetAccessError
from price_viewer.validation import ValidationIssue, WorkbookValidationError
from scripts import analyze_sheet as cli


def _report(run_dir):
    return json.loads((run_dir / cli.REPORT_NAME).read_text(encoding="utf-8"))


def _mock_result(monkeypatch, records, issues=(), quarantined=0):
    result = ValidationResult(
        records=records,
        issues=list(issues),
        candidate_count=len(records) + quarantined,
        quarantined_count=quarantined,
        layout="daily",
    )
    monkeypatch.setattr(cli, "load_price_sheet_result", lambda _: result)


def test_single_observation_and_partial_export(monkeypatch, tmp_path, capsys):
    records = make_demo_records().iloc[:1]
    issue = QualityIssue("日次入力", 8, "価格", "価格は正の数値で入力してください", "日次入力!C8")
    _mock_result(monkeypatch, records, [issue], quarantined=1)
    paths = cli.analyze_sheet(None, tmp_path)

    assert len(paths) == 2 and {path.suffix for path in paths} == {".csv", ".html"}
    run_dir = paths[0].parent
    assert all(path.parent == run_dir for path in paths)
    assert "Plotly.newPlot" in next(path for path in paths if path.suffix == ".html").read_text(
        encoding="utf-8"
    )
    csv = pd.read_csv(next(path for path in paths if path.suffix == ".csv"))
    assert len(csv) == 1
    assert csv.iloc[0]["price_jpy"] == records.iloc[0]["price_jpy"]
    report = _report(run_dir)
    assert report["status"] == "partial"
    assert report["candidate_count"] == 2
    assert report["accepted_count"] == 1
    assert report["quarantined_count"] == 1
    assert report["issues"] == [issue.as_dict()]
    assert set(report["artifacts"]) == {path.name for path in paths} | {"plotly.min.js"}
    assert (run_dir / "plotly.min.js").exists()
    captured = capsys.readouterr()
    assert "算出不可" in captured.out
    assert "入力警告" in captured.err


def test_zero_records_report_is_separate_from_previous_export(monkeypatch, tmp_path, capsys):
    records = make_demo_records().iloc[:1]
    old_flat_file = tmp_path / "product_old.csv"
    old_flat_file.write_text("old fictional data", encoding="utf-8")
    _mock_result(monkeypatch, records)
    paths = cli.analyze_sheet(None, tmp_path)
    first_run = paths[0].parent
    assert _report(first_run)["status"] == "completed"

    _mock_result(monkeypatch, records.iloc[:0])
    assert cli.analyze_sheet(None, tmp_path) == []
    (second_run,) = set(tmp_path.glob("run_*")) - {first_run}
    report = _report(second_run)
    assert report["status"] == "empty" and report["candidate_count"] == 0
    assert report["artifacts"] == []
    assert not list(second_run.glob("*.html")) and not list(second_run.glob("*.csv"))
    assert all(path.exists() for path in paths)
    assert old_flat_file.read_text(encoding="utf-8") == "old fictional data"
    assert str(second_run / cli.REPORT_NAME) in capsys.readouterr().out


def test_all_quarantined_is_distinct_from_empty(monkeypatch, tmp_path):
    issue = QualityIssue("日次入力", 3, "価格", "価格は正の数値で入力してください", "日次入力!B3")
    _mock_result(monkeypatch, make_demo_records().iloc[:0], [issue], quarantined=1)
    assert cli.analyze_sheet(None, tmp_path) == []
    (run_dir,) = tmp_path.glob("run_*")
    report = _report(run_dir)
    assert report["status"] == "no_valid_records"
    assert report["accepted_count"] == 0
    assert report["quarantined_count"] == 1
    assert report["artifacts"] == []


@pytest.mark.parametrize(
    ("failure", "status", "description"),
    [
        (SheetAccessError("PRIVATE_AUTH_FIXTURE"), "access_failed", "接続エラー"),
        (
            WorkbookValidationError(
                [ValidationIssue("商品マスタ", 1, "見出し", "PRIVATE_RAW_FIXTURE")]
            ),
            "structure_failed",
            "シート構造エラー",
        ),
    ],
)
def test_failure_report_and_cli_status_without_sensitive_values(
    monkeypatch, tmp_path, capsys, failure, status, description
):
    def fail(_):
        raise failure

    monkeypatch.setattr(cli, "load_price_sheet_result", fail)
    monkeypatch.setattr(sys, "argv", ["analyze_sheet.py", "--output-dir", str(tmp_path)])
    assert cli.main() == 1
    (run_dir,) = tmp_path.glob("run_*")
    report = _report(run_dir)
    assert report["status"] == status
    assert report["candidate_count"] is None
    assert report["accepted_count"] is None
    assert report["artifacts"] == []
    captured = capsys.readouterr()
    assert description in captured.err
    assert "PRIVATE_" not in captured.out + captured.err
    assert "PRIVATE_" not in (run_dir / cli.REPORT_NAME).read_text(encoding="utf-8")


def test_failed_export_cannot_look_completed(monkeypatch, tmp_path, capsys):
    _mock_result(monkeypatch, make_demo_records().iloc[:1])

    def fail(*_args, **_kwargs):
        raise OSError("PRIVATE_PATH_FIXTURE")

    monkeypatch.setattr(cli, "price_line_chart", fail)
    monkeypatch.setattr(sys, "argv", ["analyze_sheet.py", "--output-dir", str(tmp_path)])
    assert cli.main() == 1
    (run_dir,) = tmp_path.glob("run_*")
    report = _report(run_dir)
    assert report["status"] == "export_failed"
    assert report["artifacts"] == []
    assert "PRIVATE_" not in capsys.readouterr().err


def test_twenty_products_share_one_local_js(monkeypatch, tmp_path):
    sample = make_demo_records().iloc[[0]].copy()
    records = pd.concat(
        [sample.assign(product_id=f"P{i:03d}", product_name=f"架空{i}") for i in range(1, 21)],
        ignore_index=True,
    )
    _mock_result(monkeypatch, records)
    paths = cli.analyze_sheet(None, tmp_path)
    assert len(paths) == 40
    run_dir = paths[0].parent
    assert len(list(run_dir.glob("*.js"))) == 1
    assert len(_report(run_dir)["artifacts"]) == 41
    for html in run_dir.glob("*.html"):
        assert 'src="plotly.min.js"' in html.read_text(encoding="utf-8")
