"""Plotly charts for the dashboard.

Design rules (from the project's data-visualisation guide):

* Part-to-whole uses one segmented horizontal bar, not a donut: lengths are easier
  to compare than angles.
* Status colours are fixed per status and never carry meaning alone: every
  segment is named with its count in the legend and the tooltip.
* Rankings use one hue, sorted with the largest on top, values written at the bar
  end. More than ``limit`` rows fold into "Other" instead of inventing colours.
* Thin marks with 4 px rounded ends, a 2 px gap between segments, recessive axes.
* Labels can come from invoices (supplier names), so they are HTML-escaped:
  Plotly interprets tags such as ``<a href>`` in text.
"""

import html
from collections.abc import Mapping, Sequence

import plotly.graph_objects as go

from autoinvoice.pipeline import ProcessingStatus

INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
SURFACE = "#ffffff"
SERIES = "#257de0"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

STATUS_COLORS: dict[ProcessingStatus, str] = {
    ProcessingStatus.VALID: "#0aac23",
    ProcessingStatus.NEEDS_REVIEW: "#fbb315",
    ProcessingStatus.INVALID: "#dc3c3d",
    ProcessingStatus.FAILED: "#8c8c8c",
}
STATUS_LABELS: dict[ProcessingStatus, str] = {
    ProcessingStatus.VALID: "Valid",
    ProcessingStatus.NEEDS_REVIEW: "Needs review",
    ProcessingStatus.INVALID: "Invalid",
    ProcessingStatus.FAILED: "Failed",
}

_BAR_HEIGHT = 46
_CONFIG_MARGIN = {"l": 0, "r": 0, "t": 4, "b": 0}


def status_bar(status_counts: Mapping[ProcessingStatus, int]) -> go.Figure:
    """One stacked bar showing how the documents split across statuses."""
    total = sum(status_counts.values())
    figure = go.Figure()
    for status in ProcessingStatus:  # fixed order and colour, whatever is present
        count = status_counts.get(status, 0)
        if not count:
            continue
        label = STATUS_LABELS[status]
        figure.add_trace(
            go.Bar(
                x=[count],
                y=["documents"],
                orientation="h",
                name=f"{label} · {count}",
                marker={"color": STATUS_COLORS[status], "line": {"color": SURFACE, "width": 2}},
                hovertemplate=f"{label}: {count} of {total} documents<extra></extra>",
            )
        )
    figure.update_layout(
        **_base_layout(height=110),
        barmode="stack",
        showlegend=True,
        legend={
            "orientation": "h",
            "traceorder": "normal",
            "y": -0.25,
            "x": 0,
            "font": {"color": INK_SECONDARY},
        },
    )
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False)
    return figure


def horizontal_bars(
    pairs: Sequence[tuple[str, float]],
    *,
    limit: int = 6,
    value_suffix: str = "",
    decimals: int = 0,
) -> go.Figure:
    """Ranked single-series bars, largest on top, values written at the bar ends."""
    ranked = sorted(pairs, key=lambda pair: -pair[1])
    if len(ranked) > limit:
        rest = ranked[limit - 1 :]
        ranked = [*ranked[: limit - 1], (f"Other ({len(rest)})", sum(v for _, v in rest))]

    labels = [html.escape(label) for label, _ in ranked]
    values = [value for _, value in ranked]
    texts = [_format_number(value, decimals) + value_suffix for value in values]
    positions = list(range(len(ranked)))  # rows by position: equal names stay separate
    figure = go.Figure(
        go.Bar(
            x=values,
            y=positions,
            orientation="h",
            marker={"color": SERIES},
            text=texts,
            textposition="outside",
            textfont={"color": INK},
            cliponaxis=False,
            customdata=list(zip(labels, texts, strict=True)),
            hovertemplate="%{customdata[0]}: %{customdata[1]}<extra></extra>",
        )
    )
    figure.update_layout(
        **_base_layout(height=_BAR_HEIGHT * len(ranked) + 10),
        showlegend=False,
        bargap=0.6,
        # Meter-list layout: the name sits above its bar, so long supplier names do not
        # squeeze the bars in a narrow column.
        annotations=[
            {
                "x": 0,
                "y": position,
                "xref": "x",
                "yref": "y",
                "text": label,
                "showarrow": False,
                "xanchor": "left",
                "yanchor": "bottom",
                "yshift": 11,
                "font": {"color": INK_SECONDARY, "size": 12},
            }
            for position, label in zip(positions, labels, strict=True)
        ],
    )
    # Leave room right of the longest bar for its value label (about 6 % per character).
    headroom = 1.1 + 0.06 * max((len(text) for text in texts), default=1)
    figure.update_xaxes(visible=False, range=[0, max(values, default=1) * headroom])
    figure.update_yaxes(autorange="reversed", showticklabels=False)
    return figure


def _base_layout(*, height: int) -> dict:
    return {
        "height": height,
        "margin": _CONFIG_MARGIN,
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": FONT, "color": INK, "size": 13},
        "barcornerradius": 4,
        "hoverlabel": {"bgcolor": SURFACE, "font": {"color": INK}, "bordercolor": GRID},
    }


def _format_number(value: float, decimals: int) -> str:
    """German number format: 1.215,05."""
    english = f"{value:,.{decimals}f}"
    return english.translate(str.maketrans({",": ".", ".": ","}))
