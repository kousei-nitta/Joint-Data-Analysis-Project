"""Exportable local Plotly charts."""

from __future__ import annotations

from decimal import Decimal
from html import escape

import pandas as pd
import plotly.graph_objects as go


def format_price_jpy(value: float) -> str:
    """Display a yen amount without silently rounding fractional prices to integers."""
    formatted = format(Decimal(str(value)), ",f")
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return f"¥{formatted}"


def price_line_chart(frame: pd.DataFrame, title: str) -> go.Figure:
    """Plot one comparable product series, using actual observed dates."""
    if frame.empty:
        raise ValueError("グラフに表示できる記録がありません")
    ordered = frame.sort_values("date")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=ordered["date"],
            y=ordered["price_jpy"],
            mode="lines+markers",
            name="観測価格（円）",
            text=[format_price_jpy(price) for price in ordered["price_jpy"]],
            hovertemplate="%{x|%Y-%m-%d}<br>%{text}<extra></extra>",
        )
    )
    fig.update_layout(
        title=escape(title),
        xaxis_title="確認日",
        yaxis_title="価格（日本円）",
        yaxis_tickformat=",.2~f",
        hovermode="x unified",
    )
    return fig
