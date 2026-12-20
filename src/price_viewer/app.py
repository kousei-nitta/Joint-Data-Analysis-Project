"""Local Streamlit viewer for private Google Sheets price observations."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from time import monotonic

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from price_viewer.analysis import filter_prices, summarize_prices, with_price_changes  # noqa: E402
from price_viewer.charts import format_price_jpy, price_line_chart  # noqa: E402
from price_viewer.demo_data import make_demo_records  # noqa: E402
from price_viewer.exports import spreadsheet_safe_csv  # noqa: E402
from price_viewer.quality import ValidationResult  # noqa: E402
from price_viewer.sheets import SheetAccessError, load_price_sheet_result  # noqa: E402
from price_viewer.validation import (  # noqa: E402
    ValidationIssue,
    WorkbookValidationError,
)

JST = timezone(timedelta(hours=9))
REFRESH_INTERVAL_SECONDS = 300


def _issue_table(issues: Sequence[ValidationIssue], title: str) -> None:
    if issues:
        with st.expander(title, expanded=True):
            st.dataframe(
                pd.DataFrame([issue.as_dict() for issue in issues]),
                width="stretch",
                hide_index=True,
            )


def _sheet_result(
    spreadsheet_id: str, refresh: bool
) -> tuple[ValidationResult | None, datetime | None, bool]:
    """Keep a five-minute cache and last successful read in this session only.

    Never reuse any previous sheet's data when the configured ID changes.
    A successful empty result also replaces the snapshot.
    """
    state = st.session_state.get("_sheet_snapshot")
    if state is None or state["spreadsheet_id"] != spreadsheet_id:
        state = {
            "spreadsheet_id": spreadsheet_id,
            "result": None,
            "fetched_at": None,
            "attempted_at": None,
            "error": None,
        }
        st.session_state["_sheet_snapshot"] = state

    attempted_at = state["attempted_at"]
    if refresh or attempted_at is None or monotonic() - attempted_at >= REFRESH_INTERVAL_SECONDS:
        state["attempted_at"] = monotonic()
        try:
            with st.spinner("Google Sheetsからデータを取得中..."):
                result = load_price_sheet_result(spreadsheet_id)
        except WorkbookValidationError as error:
            state["error"] = (
                "シートの構成に問題があり、最新データを取得できませんでした。",
                list(error.issues),
            )
        except SheetAccessError as error:
            state["error"] = (f"最新データの取得に失敗しました。{error}", [])
        else:
            state["result"] = result
            state["fetched_at"] = datetime.now(JST)
            state["error"] = None

    error = state["error"]
    if error is not None:
        message, issues = error
        st.error(message)
        _issue_table(issues, "シート構成の修正箇所")
        if state["result"] is None:
            st.info("表示できる取得済みデータがありません。問題を修正して再取得してください。")
        else:
            st.warning("更新に失敗したため、以下はこのセッションの前回取得データです。")

    return state["result"], state["fetched_at"], error is not None


def _overview(
    records: pd.DataFrame,
    candidate_count: int,
    quarantined_count: int,
    issues: Sequence[ValidationIssue],
) -> None:
    candidates, valid, quarantined = st.columns(3)
    candidates.metric("取得した観測候補", f"{candidate_count:,}件")
    valid.metric("分析可能な観測", f"{len(records):,}件")
    quarantined.metric("隔離された観測", f"{quarantined_count:,}件")
    if not records.empty:
        last_date = records["date"].max().date()
        st.caption(f"正常データの最終観測日：{last_date}")
    if issues:
        st.warning("入力に不備があります。検証を通過した正常な観測のみ分析します。")
        _issue_table(issues, f"修正箇所と指摘内容（{len(issues)}件）")
        st.caption("指摘内容の件数は隔離された観測件数と一致しない場合があります。")


def _show_analysis(records: pd.DataFrame, source_key: str, source_label: str, suffix: str) -> None:
    if records.empty:
        st.info("分析できる正常な観測データがありません。入力状況を確認してください。")
        return

    st.subheader("商品・分析期間")
    choices = records[["product_id", "product_name"]].drop_duplicates().sort_values("product_id")
    labels = {
        str(row.product_id): f"{row.product_name}（ID: {row.product_id}）"
        for row in choices.itertuples(index=False)
    }
    product_key = f"product_{source_key}"
    if st.session_state.get(product_key) not in labels:
        st.session_state.pop(product_key, None)
    selected_id = st.selectbox(
        "商品を選択", list(labels), format_func=lambda key: labels[key], key=product_key
    )
    product_records = filter_prices(records, selected_id)
    lower = product_records["date"].min().date()
    upper = product_records["date"].max().date()

    if lower == upper:
        start = end = lower
        st.caption(f"確認日：{lower}（観測日が1日のため期間選択は不要です）")
    else:
        # The bounds can shift after refreshing the sheet, even for the same product.
        # Reset the widget identity when either bound, source or product changes.
        period_key = f"{source_key}_{selected_id}_{lower}_{upper}"
        left, right = st.columns(2)
        with left:
            start = st.date_input(
                "開始日", value=lower, min_value=lower, max_value=upper, key=f"start_{period_key}"
            )
        with right:
            end = st.date_input(
                "終了日", value=upper, min_value=lower, max_value=upper, key=f"end_{period_key}"
            )
        if start > end:
            st.warning("開始日は終了日以前にしてください。")
            return

    selected = filter_prices(records, selected_id, start, end)
    summary = summarize_prices(selected)
    if summary is None:
        st.info("指定期間に観測データがありません。期間を変更してください。")
        return

    st.subheader("価格推移")
    first, last, change = st.columns(3)
    first.metric("期間の最初の観測値", format_price_jpy(summary.first_price_jpy))
    last.metric("期間の最後の観測値", format_price_jpy(summary.last_price_jpy))
    change.metric(
        "期間内の変化率",
        "算出不可" if summary.change_pct is None else f"{summary.change_pct:+.2f}%",
    )
    st.caption(
        f"観測 {summary.observations}件 / 実際の観測期間：{summary.start_date}〜{summary.end_date}。"
        " 欠測日は補完しません。線は観測点同士を結んだもので、"
        "前回観測比は指定期間内の前回観測との比較で、前日比とは限りません。"
    )
    figure = price_line_chart(selected, f"{labels[selected_id]} — {source_label}")
    st.plotly_chart(figure, width="stretch")
    table = with_price_changes(selected)[
        ["date", "product_id", "product_name", "price_jpy", "change_jpy", "change_pct", "note"]
    ].rename(
        columns={
            "date": "確認日",
            "product_id": "商品ID",
            "product_name": "商品名",
            "price_jpy": "価格（円）",
            "change_jpy": "前回観測比（円）",
            "change_pct": "前回観測比（%）",
            "note": "備考",
        }
    )
    st.subheader("集計に使用した観測データ")
    st.dataframe(table, width="stretch", hide_index=True)
    st.caption(f"保存対象：{source_label}。正常な観測のみ含まれます。")
    product_stamp = sha256(selected_id.encode("utf-8")).hexdigest()[:12]
    suffix = f"{suffix}_{product_stamp}_{start:%Y%m%d}_{end:%Y%m%d}"
    html, csv = st.columns(2)
    html.download_button(
        "グラフをHTMLで保存",
        data=figure.to_html(full_html=True, include_plotlyjs=True).encode("utf-8"),
        file_name=f"price_chart{suffix}.html",
        mime="text/html",
    )
    csv.download_button(
        "数表をCSVで保存",
        data=spreadsheet_safe_csv(table).encode("utf-8-sig"),
        file_name=f"prices{suffix}.csv",
        mime="text/csv",
    )


def main() -> None:
    st.set_page_config(page_title="商品価格分析", page_icon="📈", layout="wide")
    st.title("商品価格の推移分析")
    st.caption("価格は日本円。中国景気との因果性・先行性は未検証です。")

    # Only the explicit local launcher opts into the real data source by default.
    # A direct Streamlit invocation still starts in the offline demo.
    default_sheet = os.getenv("PRICE_VIEWER_DEFAULT_SOURCE") == "sheet" and bool(
        os.getenv("GOOGLE_SHEET_ID", "").strip()
    )
    source = st.radio(
        "入力元",
        ["架空デモデータ", "非公開Googleスプレッドシート"],
        index=int(default_sheet),
        horizontal=True,
    )
    if source == "架空デモデータ":
        st.warning("ここに表示する商品・価格はすべて架空です。実際の買取相場ではありません。")
        records = make_demo_records()
        _overview(records, len(records), 0, [])
        _show_analysis(records, "demo", "架空デモデータ", "_demo")
    else:
        spreadsheet_id = os.getenv("GOOGLE_SHEET_ID", "").strip()
        st.caption("非公開Googleスプレッドシートを読み取り専用で取得します。")
        refresh = st.button("最新のデータを再取得")
        result, fetched_at, stale = _sheet_result(spreadsheet_id, refresh)
        if result is not None:
            fetched_label = fetched_at.strftime("%Y-%m-%d %H:%M:%S JST")
            st.caption(f"取得日時：{fetched_label}（{'前回取得' if stale else '取得成功'}）")
            _overview(
                result.records, result.candidate_count, result.quarantined_count, result.issues
            )
            source_key = "sheet_" + sha256(spreadsheet_id.encode("utf-8")).hexdigest()[:16]
            freshness = "前回取得データ" if stale else "取得データ"
            stamp = fetched_at.strftime("%Y%m%d_%H%M%S")
            _show_analysis(
                result.records,
                source_key,
                f"実測・{freshness}（{fetched_label} / 隔離 {result.quarantined_count}件）",
                f"_{'snapshot_' if stale else ''}{stamp}",
            )
    st.caption("ローカル専用。外部公開前に出典と商用利用条件を確認してください。")


if __name__ == "__main__":
    main()
