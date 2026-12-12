"""Tests for the dashboard charts."""

from autoinvoice.dashboard.charts import (
    STATUS_COLORS,
    STATUS_LABELS,
    horizontal_bars,
    status_bar,
)
from autoinvoice.pipeline import ProcessingStatus


def test_status_bar_has_one_segment_per_non_empty_status() -> None:
    figure = status_bar(
        {
            ProcessingStatus.VALID: 4,
            ProcessingStatus.NEEDS_REVIEW: 0,
            ProcessingStatus.INVALID: 1,
            ProcessingStatus.FAILED: 1,
        }
    )

    names = [trace.name for trace in figure.data]
    assert names == ["Valid · 4", "Invalid · 1", "Failed · 1"]  # label + count, not colour alone
    assert figure.data[0].marker.color == STATUS_COLORS[ProcessingStatus.VALID]
    assert figure.layout.barmode == "stack"
    assert figure.layout.showlegend


def test_status_colours_are_fixed_per_status() -> None:
    only_failed = status_bar({ProcessingStatus.FAILED: 2})
    assert only_failed.data[0].marker.color == STATUS_COLORS[ProcessingStatus.FAILED]
    assert set(STATUS_LABELS) == set(ProcessingStatus)


def test_horizontal_bars_sorted_with_largest_on_top() -> None:
    figure = horizontal_bars([("Totals", 1), ("VAT ID", 3), ("Dates", 2)])

    [trace] = figure.data
    assert _labels(figure) == ["VAT ID", "Dates", "Totals"]
    assert list(trace.x) == [3, 2, 1]
    assert figure.layout.yaxis.autorange == "reversed"
    assert not figure.layout.showlegend


def test_horizontal_bars_escape_untrusted_labels() -> None:
    figure = horizontal_bars([('<a href="javascript:alert(1)">Evil GmbH</a>', 5)])

    [label] = _labels(figure)
    assert "<a" not in label
    assert "&lt;a" in label


def test_horizontal_bars_value_format() -> None:
    figure = horizontal_bars([("Muster Handel GmbH", 1215.05)], value_suffix=" EUR", decimals=2)

    assert figure.data[0].text[0] == "1.215,05 EUR"


def test_horizontal_bars_fold_extra_rows_into_other() -> None:
    pairs = [(f"Supplier {i}", 10 - i) for i in range(8)]

    figure = horizontal_bars(pairs, limit=5)

    assert _labels(figure) == [
        "Supplier 0",
        "Supplier 1",
        "Supplier 2",
        "Supplier 3",
        "Other (4)",
    ]
    assert figure.data[0].x[-1] == 6 + 5 + 4 + 3


def test_horizontal_bars_keep_rows_with_the_same_name_apart() -> None:
    # Two suppliers can share a name (different VAT IDs); their bars must not merge.
    figure = horizontal_bars([("Muster GmbH", 2), ("Muster GmbH", 1)])

    assert len(set(figure.data[0].y)) == 2
    assert _labels(figure) == ["Muster GmbH", "Muster GmbH"]


def _labels(figure) -> list[str]:
    return [annotation.text for annotation in figure.layout.annotations]
