import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import (
    InstrumentInfo,
    NodeInfo,
    ObservationAggregate,
    StreamDefinition,
)

TREND_WINDOW = timedelta(days=30)
MAX_TREND_BUCKETS = 480
TREND_BUCKET_SECONDS = math.ceil(TREND_WINDOW.total_seconds() / MAX_TREND_BUCKETS)
CHART_WIDTH = 960
CHART_HEIGHT = 320
PLOT_LEFT = 64
PLOT_RIGHT = 20
PLOT_TOP = 20
PLOT_BOTTOM = 44
SERIES_COLORS = ("#2563eb", "#ea580c")


@dataclass(frozen=True)
class TrendOption:
    value: str
    instrument_id: str
    stream_key: str
    label: str
    unit: str
    canonical_unit: str
    display_scale: float
    display_offset: float


@dataclass(frozen=True)
class TrendSeries:
    label: str
    unit: str
    color: str
    points: tuple[ObservationAggregate, ...]
    segments: tuple[str, ...]
    isolated_points: tuple[tuple[float, float], ...]
    sample_count: int


@dataclass(frozen=True)
class TrendTableRow:
    observed_at: datetime
    values: tuple[float | None, ...]


@dataclass(frozen=True)
class TrendView:
    options: tuple[TrendOption, ...]
    compare_options: tuple[TrendOption, ...]
    selected: str | None
    compared: str | None
    series: tuple[TrendSeries, ...]
    mode: str
    table_rows: tuple[TrendTableRow, ...]
    page: int
    page_count: int
    comparison_delta: str | None
    comparison_at: datetime | None
    minimum_label: str
    maximum_label: str
    start_label: str
    end_label: str
    selection_error: str | None


class TrendAssembler:
    def __init__(self, reader: RecordReader) -> None:
        self._reader = reader

    def assemble(
        self,
        selected: str | None,
        compared: str | None,
        streams: tuple[StreamDefinition, ...],
        instruments: tuple[InstrumentInfo, ...],
        nodes: tuple[NodeInfo, ...],
        mode: str = "chart",
        page: int = 1,
        now: datetime | None = None,
    ) -> TrendView:
        current_time = now or datetime.now(timezone.utc)
        since = current_time - TREND_WINDOW
        instruments_by_id = {item.instrument_id: item for item in instruments}
        nodes_by_id = {item.node_id: item for item in nodes}
        options = tuple(
            sorted(
                (
                    TrendOption(
                        value=_option_value(stream.instrument_id, stream.stream_key),
                        instrument_id=stream.instrument_id,
                        stream_key=stream.stream_key,
                        label=_option_label(
                            stream.instrument_id,
                            stream.stream_key,
                            stream.metadata,
                            instruments_by_id,
                            nodes_by_id,
                        ),
                        unit=_display_unit(stream.unit, stream.metadata),
                        canonical_unit=stream.unit,
                        display_scale=_numeric_metadata(
                            stream.metadata, "display_scale", 1
                        ),
                        display_offset=_numeric_metadata(
                            stream.metadata, "display_offset", 0
                        ),
                    )
                    for stream in streams
                    if stream.value_type == "number"
                ),
                key=lambda option: option.label.casefold(),
            )
        )
        selected_option = next((option for option in options if option.value == selected), None)
        selection_error = None
        if selected is not None and selected_option is None:
            selection_error = "That trend is not available."
        elif selected_option is None and selected is None and options:
            selected_option = options[0]
        elif selected_option is None and options:
            selected_option = options[0]

        compare_options = (
            tuple(
                option
                for option in options
                if selected_option is not None
                and option.value != selected_option.value
                and option.canonical_unit == selected_option.canonical_unit
                and option.unit == selected_option.unit
                and option.display_scale == selected_option.display_scale
                and option.display_offset == selected_option.display_offset
            )
            if selected_option is not None
            else ()
        )
        compared_option = next(
            (option for option in compare_options if option.value == compared), None
        )
        if compared is not None and compared_option is None:
            selection_error = "Choose a trend with the same unit to compare."

        selected_options = tuple(
            option for option in (selected_option, compared_option) if option is not None
        )
        aggregates = {
            option.value: self._reader.aggregate_observations(
                option.instrument_id,
                option.stream_key,
                since=since,
                until=current_time,
                bucket_seconds=TREND_BUCKET_SECONDS,
                limit=MAX_TREND_BUCKETS,
            )
            for option in selected_options
        }
        aggregates = {
            option.value: [
                point.model_copy(
                    update={
                        "value": point.value * option.display_scale
                        + option.display_offset
                    }
                )
                for point in aggregates[option.value]
            ]
            for option in selected_options
        }
        series = _build_series(selected_options, aggregates, since, current_time)
        table_rows, actual_page, page_count = _table_page(series, page)
        comparison_delta, comparison_at = _latest_delta(series)
        values = [point.value for item in series for point in item.points]
        minimum = min(values) if values else None
        maximum = max(values) if values else None
        if minimum is not None and minimum == maximum:
            padding = max(abs(minimum) * 0.05, 1)
            minimum -= padding
            maximum += padding
        return TrendView(
            options=options,
            compare_options=compare_options,
            selected=selected_option.value if selected_option else None,
            compared=compared_option.value if compared_option else None,
            series=series,
            mode=mode,
            table_rows=table_rows,
            page=actual_page,
            page_count=page_count,
            comparison_delta=comparison_delta,
            comparison_at=comparison_at,
            minimum_label=_format_axis(minimum),
            maximum_label=_format_axis(maximum),
            start_label=since.astimezone().strftime("%b %d"),
            end_label=current_time.astimezone().strftime("%b %d"),
            selection_error=selection_error,
        )


def _option_value(instrument_id: str, stream_key: str) -> str:
    return json.dumps([instrument_id, stream_key], separators=(",", ":"))


def _option_label(
    instrument_id: str,
    stream_key: str,
    metadata: Mapping[str, object],
    instruments: dict[str, InstrumentInfo],
    nodes: dict[str, NodeInfo],
) -> str:
    instrument = instruments[instrument_id]
    node = nodes.get(instrument.node_id)
    instrument_label = instrument.display_name or instrument_id
    node_label = (node.display_name if node is not None else None) or instrument.node_id
    stream_label = metadata.get("label")
    label = stream_label if isinstance(stream_label, str) else stream_key
    return f"{node_label} · {instrument_label} · {label}"


def _display_unit(unit: str, metadata: Mapping[str, object]) -> str:
    display_unit = metadata.get("display_unit")
    return display_unit if isinstance(display_unit, str) else unit


def _numeric_metadata(
    metadata: Mapping[str, object], key: str, default: float
) -> float:
    value = metadata.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _build_series(
    options: tuple[TrendOption, ...],
    aggregates: dict[str, list[ObservationAggregate]],
    since: datetime,
    until: datetime,
) -> tuple[TrendSeries, ...]:
    all_points = [point for values in aggregates.values() for point in values]
    if not all_points:
        return tuple(
            TrendSeries(
                label=option.label,
                unit=option.unit,
                color=SERIES_COLORS[index],
                points=(),
                segments=(),
                isolated_points=(),
                sample_count=0,
            )
            for index, option in enumerate(options)
        )

    minimum = min(point.value for point in all_points)
    maximum = max(point.value for point in all_points)
    if minimum == maximum:
        padding = max(abs(minimum) * 0.05, 1)
        minimum -= padding
        maximum += padding

    plot_width = CHART_WIDTH - PLOT_LEFT - PLOT_RIGHT
    plot_height = CHART_HEIGHT - PLOT_TOP - PLOT_BOTTOM
    time_span = max((until - since).total_seconds(), 1)
    result: list[TrendSeries] = []
    for index, option in enumerate(options):
        points = tuple(aggregates[option.value])
        coordinates = tuple(
            (
                PLOT_LEFT
                + ((point.observed_at - since).total_seconds() / time_span) * plot_width,
                PLOT_TOP + ((maximum - point.value) / (maximum - minimum)) * plot_height,
            )
            for point in points
        )
        groups: list[list[tuple[float, float]]] = []
        previous_at: datetime | None = None
        for point, coordinate in zip(points, coordinates):
            if (
                previous_at is not None
                and (point.observed_at - previous_at).total_seconds()
                > TREND_BUCKET_SECONDS * 1.5
            ):
                groups.append([])
            if not groups:
                groups.append([])
            groups[-1].append(coordinate)
            previous_at = point.observed_at
        result.append(
            TrendSeries(
                label=option.label,
                unit=option.unit,
                color=SERIES_COLORS[index],
                points=points,
                segments=tuple(
                    " ".join(f"{x:.1f},{y:.1f}" for x, y in group)
                    for group in groups
                    if len(group) > 1
                ),
                isolated_points=tuple(
                    group[0] for group in groups if len(group) == 1
                ),
                sample_count=sum(point.count for point in points),
            )
        )
    return tuple(result)


def _format_axis(value: float | None) -> str:
    return f"{value:g}" if value is not None else "—"


def _table_page(
    series: tuple[TrendSeries, ...], page: int
) -> tuple[tuple[TrendTableRow, ...], int, int]:
    values_by_time: dict[datetime, list[float | None]] = {}
    for series_index, item in enumerate(series):
        for point in item.points:
            values = values_by_time.setdefault(
                point.observed_at, [None] * len(series)
            )
            values[series_index] = point.value
    rows = sorted(
        (
            TrendTableRow(observed_at=observed_at, values=tuple(values))
            for observed_at, values in values_by_time.items()
        ),
        key=lambda row: row.observed_at,
        reverse=True,
    )
    page_size = 25
    page_count = max(math.ceil(len(rows) / page_size), 1)
    actual_page = min(page, page_count)
    start = (actual_page - 1) * page_size
    return tuple(rows[start : start + page_size]), actual_page, page_count


def _latest_delta(
    series: tuple[TrendSeries, ...]
) -> tuple[str | None, datetime | None]:
    if len(series) != 2:
        return None, None
    selected = {point.observed_at: point.value for point in series[0].points}
    compared = {point.observed_at: point.value for point in series[1].points}
    common_times = selected.keys() & compared.keys()
    if not common_times:
        return None, None
    observed_at = max(common_times)
    return f"{compared[observed_at] - selected[observed_at]:g}", observed_at
