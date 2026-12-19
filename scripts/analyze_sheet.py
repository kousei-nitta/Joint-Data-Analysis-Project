"""Export validated price charts from a private Google Sheet, without writing to it."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from price_viewer.analysis import filter_prices, summarize_prices, with_price_changes  # noqa: E402
from price_viewer.charts import price_line_chart  # noqa: E402
from price_viewer.exports import spreadsheet_safe_csv  # noqa: E402
from price_viewer.quality import QualityIssue  # noqa: E402
from price_viewer.sheets import SheetAccessError, load_price_sheet_result  # noqa: E402
from price_viewer.validation import WorkbookValidationError  # noqa: E402

REPORT_NAME = "quality_report.json"


class ExportError(RuntimeError):
    """The analysis could not be completely saved to disk."""


def _write_report(run_dir: Path, report: dict) -> None:
    """Replace the manifest atomically so an incomplete report is not published."""
    temporary = run_dir / f"{REPORT_NAME}.tmp"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(run_dir / REPORT_NAME)


def analyze_sheet(spreadsheet_id: str | None, output_dir: Path) -> list[Path]:
    """Export valid records only; every invocation has a separate directory and report.

    Older chart/CSV files are never deleted or reused. Even access and structure
    failures get an explicit report (when the output directory is writable).
    A run with status other than completed/partial has no complete analysis.
    """
    started = datetime.now(UTC)
    output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix=f"run_{started:%Y%m%dT%H%M%SZ}_", dir=output_dir))
    report: dict = {
        "started_at_utc": started.isoformat(),
        "status": "running",
        "layout": None,
        "candidate_count": None,
        "accepted_count": None,
        "quarantined_count": None,
        "issues": [],
        "artifacts": [],
    }

    def finish(status: str) -> None:
        report["status"] = status
        report["finished_at_utc"] = datetime.now(UTC).isoformat()
        _write_report(run_dir, report)
        print(f"今回の品質レポート: {run_dir / REPORT_NAME} （{status}）")

    _write_report(run_dir, report)
    try:
        result = load_price_sheet_result(spreadsheet_id)
    except SheetAccessError:
        finish("access_failed")
        raise
    except WorkbookValidationError as error:
        # Structure failures do not have trusted row counts. Do not include raw
        # exception text or offending values in the report.
        report["issues"] = [
            issue.as_dict()
            if isinstance(issue, QualityIssue)
            else {"シート": issue.sheet, "Excel行": issue.row, "列": issue.column}
            for issue in error.issues
        ]
        finish("structure_failed")
        raise

    records = result.records
    report.update(
        layout=result.layout,
        candidate_count=result.candidate_count,
        accepted_count=len(records),
        quarantined_count=result.quarantined_count,
        # QualityIssue.messages contain reasons and locations, not raw bad values.
        issues=[issue.as_dict() for issue in result.issues],
    )
    print(
        f"観測候補 {result.candidate_count}件 / 採用 {len(records)}件 / "
        f"隔離 {result.quarantined_count}件"
    )

    if result.issues or result.quarantined_count:
        print(
            f"入力警告: {len(result.issues)}件。採用データのみ分析します。"
            "修正箇所・理由は品質レポートを確認してください。",
            file=sys.stderr,
        )

    if records.empty:
        print("有効な観測データがないため、グラフとCSVは生成しません。")
        finish("no_valid_records" if result.issues or result.quarantined_count else "empty")
        return []

    created: list[Path] = []
    try:
        for product_id in sorted(records["product_id"].unique()):
            rows = filter_prices(records, product_id)
            summary = summarize_prices(rows)
            if summary is None:
                continue
            safe_id = sha256(product_id.encode("utf-8")).hexdigest()[:12]
            stem = f"product_{safe_id}"
            graph = price_line_chart(
                rows,
                f"{summary.product_name}（ID: {product_id}） — 実測 / 全体の隔離 {result.quarantined_count}件",
            )
            html = run_dir / f"{stem}.html"
            csv = run_dir / f"{stem}.csv"
            # A single shared local Plotly JS file avoids duplicating ~5 MB per
            # product while keeping the entire run folder usable offline.
            graph.write_html(html, include_plotlyjs="directory", full_html=True)
            csv.write_text(spreadsheet_safe_csv(with_price_changes(rows)), encoding="utf-8-sig")
            created.extend((html, csv))
            rate = "算出不可" if summary.change_pct is None else f"{summary.change_pct:+.2f}%"
            print(f"{product_id}: {summary.observations}件、変化率={rate}")
    except Exception:
        # The report (rather than presence of a file) defines whether a folder
        # represents a complete export. Do not print third-party exception data.
        finish("export_failed")
        raise ExportError(
            "分析ファイルの生成に失敗しました。今回のフォルダは不完全です。"
        ) from None

    report["artifacts"] = [path.name for path in created] + ["plotly.min.js"]
    finish("partial" if result.issues or result.quarantined_count else "completed")
    return created


def main() -> int:
    parser = argparse.ArgumentParser(
        description="非公開Googleスプレッドシートから価格推移HTMLとCSVを作成"
    )
    parser.add_argument("--spreadsheet-id", default=None, help="省略時は環境変数GOOGLE_SHEET_ID")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / "analysis")
    args = parser.parse_args()
    try:
        paths = analyze_sheet(args.spreadsheet_id, args.output_dir)
    except SheetAccessError:
        # Do not echo any exception details that might contain credentials.
        print(
            "接続エラー: Google認証・シートID・閲覧権限・ネットワークを確認してください。",
            file=sys.stderr,
        )
        return 1
    except WorkbookValidationError:
        print(
            "シート構造エラー: 品質レポートに記載の見出し・列構成を確認してください。",
            file=sys.stderr,
        )
        return 1
    except (ExportError, OSError):
        print("出力エラー: 保存先と今回の品質レポートを確認してください。", file=sys.stderr)
        return 1
    print(f"{len(paths)}個のグラフ/CSVを生成しました。今回の品質レポートと一緒に確認してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
