import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from data_acquisition.shared.contracts import RecordReader
from data_acquisition.shared.records import (
    InstrumentInfo,
    NodeInfo,
    ObservationAggregate,
    StreamDefinition,
)

MAX_TREND_DAYS = 30
MAX_TREND_BUCKETS = 1440
CHART_WIDTH = 960
CHART_HEIGHT = 320
PLOT_LEFT = 64
PLOT_RIGHT = 20
PLOT_TOP = 20
PLOT_BOTTOM = 44
COMPARISON_COLOR = "#2563eb"
MIN_Y_TICKS = 4
MAX_Y_TICKS = 6
MAX_X_TICKS = 6
MAX_X_LABELS_ON_NARROW = 4
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
X_TICK_STEPS = (
    MINUTE,
    2 * MINUTE,
    5 * MINUTE,
    10 * MINUTE,
    15 * MINUTE,
    30 * MINUTE,
    HOUR,
    3 * HOUR,
    6 * HOUR,
    12 * HOUR,
    DAY,
    2 * DAY,
    5 * DAY,
    7 * DAY,
)
RANGE_PRESETS = (
    ("24h", "Last 24 hours", 1),
    ("7d", "Last 7 days", 7),
    ("30d", "Last 30 days", 30),
)


@dataclass(frozen=True)
class TrendRangeOption:
    value: str
    label: str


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
class YTick:
    label: str
    y: float


@dataclass(frozen=True)
class XTick:
    label: str
    x: float
    hidden_on_narrow: bool


@dataclass(frozen=True)
class TrendSeries:
    label: str
    unit: str
    is_comparison: bool
    color: str
    points: tuple[ObservationAggregate, ...]
    area: tuple[str, ...]
    segments: tuple[str, ...]
    isolated_points: tuple[tuple[float, float], ...]
    sample_count: int


@dataclass(frozen=True)
class TrendTableRow:
    observed_at: datetime
    values: tuple[float | None, ...]
    delta: float | None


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
    range_key: str
    range_label: str
    range_options: tuple[TrendRangeOption, ...]
    custom_start_date: str
    custom_end_date: str
    minimum_date: str
    maximum_date: str
    comparison_delta: str | None
    comparison_at: datetime | None
    y_ticks: tuple[YTick, ...]
    x_ticks: tuple[XTick, ...]
    chart_description: str
    selection_error: str | None
    range_error: str | None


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
        range_key: str | None = None,
        custom_start_date: str | None = None,
        custom_end_date: str | None = None,
        retention_days: int = 30,
        now: datetime | None = None,
    ) -> TrendView:
        current_time = now or datetime.now(timezone.utc)
        range_options = _range_options(retention_days)
        range_key, since, until, range_error = _resolve_range(
            range_key,
            custom_start_date,
            custom_end_date,
            retention_days,
            current_time,
        )
        range_option = next(
            option for option in range_options if option.value == range_key
        )
        maximum_days = min(retention_days, MAX_TREND_DAYS)
        local_now = current_time.astimezone()
        bucket_seconds = max(
            1,
            math.ceil((until - since).total_seconds() / MAX_TREND_BUCKETS),
        )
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
                until=until,
                bucket_seconds=bucket_seconds,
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
        series, y_ticks, x_ticks = _build_chart(
            selected_options, aggregates, bucket_seconds
        )
        table_rows, actual_page, page_count = _table_page(series, page)
        comparison_delta, comparison_at = _latest_delta(series)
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
            range_key=range_key,
            range_label=range_option.label,
            range_options=range_options,
            custom_start_date=custom_start_date or "",
            custom_end_date=custom_end_date or "",
            minimum_date=(
                local_now.date() - timedelta(days=maximum_days - 1)
            ).isoformat(),
            maximum_date=local_now.date().isoformat(),
            comparison_delta=comparison_delta,
            comparison_at=comparison_at,
            y_ticks=y_ticks,
            x_ticks=x_ticks,
            chart_description=_chart_description(series, range_option.label),
            selection_error=selection_error,
            range_error=range_error,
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


def _range_options(retention_days: int) -> tuple[TrendRangeOption, ...]:
    maximum_days = min(retention_days, MAX_TREND_DAYS)
    presets = tuple(
        TrendRangeOption(value, label)
        for value, label, days in RANGE_PRESETS
        if days <= maximum_days
    )
    return (*presets, TrendRangeOption("custom", "Custom dates"))


def _resolve_range(
    range_key: str | None,
    custom_start_date: str | None,
    custom_end_date: str | None,
    retention_days: int,
    now: datetime,
) -> tuple[str, datetime, datetime, str | None]:
    maximum_days = min(retention_days, MAX_TREND_DAYS)
    options = _range_options(retention_days)
    available_ranges = {option.value for option in options}
    default_key = next(value for value, _, days in RANGE_PRESETS if days <= maximum_days)
    selected_range = range_key or default_key
    if selected_range in {"24h", "7d", "30d"} and selected_range in available_ranges:
        days = _preset_days(selected_range)
        return (
            selected_range,
            now - timedelta(days=days),
            now,
            None,
        )
    if selected_range != "custom":
        return (
            default_key,
            now - timedelta(days=_preset_days(default_key)),
            now,
            "Choose a range within the configured observation retention.",
        )

    try:
        start = date.fromisoformat(custom_start_date or "")
        end = date.fromisoformat(custom_end_date or "")
    except ValueError:
        return (
            default_key,
            now - timedelta(days=_preset_days(default_key)),
            now,
            "Enter a valid start and end date.",
        )
    local_now = now.astimezone()
    if start > end:
        error = "Start date must be on or before end date."
    elif end > local_now.date():
        error = "End date cannot be in the future."
    elif (end - start).days + 1 > maximum_days:
        error = f"Custom range cannot exceed {maximum_days} days of retained history."
    else:
        requested_since = datetime.combine(start, time.min).astimezone(timezone.utc)
        until = min(
            datetime.combine(end + timedelta(days=1), time.min).astimezone(
                timezone.utc
            ),
            now,
        )
        since = max(requested_since, now - timedelta(days=maximum_days))
        if since >= until:
            error = f"Custom range cannot exceed {maximum_days} days of retained history."
        else:
            return "custom", since, until, None
    return (
        default_key,
        now - timedelta(days=_preset_days(default_key)),
        now,
        error,
    )


def _preset_days(range_key: str) -> int:
    return next(days for value, _, days in RANGE_PRESETS if value == range_key)


def _y_scale(minimum: float, maximum: float) -> tuple[list[float], int]:
    """Picks the smallest 1, 2 or 5 x 10^n step giving at most MAX_Y_TICKS ticks, widening the
    range outward to tick values. When the step leaves fewer than MIN_Y_TICKS ticks, extra ticks
    pad alternately below and above the range."""
    if maximum == minimum:
        span = max(abs(maximum) * 0.05, 1.0)
        minimum, maximum = minimum - span / 2, maximum + span / 2
    exponent = math.floor(math.log10((maximum - minimum) / MAX_Y_TICKS)) - 1
    while True:
        for multiplier in (1, 2, 5):
            step = multiplier * 10.0**exponent
            first = math.floor(minimum / step + 1e-9)
            last = math.ceil(maximum / step - 1e-9)
            if last - first + 1 <= MAX_Y_TICKS:
                while last - first + 1 < MIN_Y_TICKS:
                    if (last - first) % 2 == 0:
                        first -= 1
                    else:
                        last += 1
                decimals = max(0, -exponent)
                values = [round(index * step, decimals) for index in range(first, last + 1)]
                return values, decimals
        exponent += 1


def _x_tick_step(start: datetime, end: datetime) -> timedelta:
    """Smallest step in X_TICK_STEPS giving at most MAX_X_TICKS ticks between start and end."""
    return next(
        (step for step in X_TICK_STEPS if len(_aligned_ticks(start, end, step)) <= MAX_X_TICKS),
        X_TICK_STEPS[-1],
    )


def _aligned_ticks(start: datetime, end: datetime, step: timedelta) -> list[datetime]:
    """Ticks use local minute/hour marks or local midnights, aligned through DST changes."""
    if step < HOUR:
        hours = range(24)
        minutes = range(0, 60, step // MINUTE)
    elif step < DAY:
        hours = range(0, 24, step // HOUR)
        minutes = (0,)
    else:
        hours = (0,)
        minutes = (0,)
    days_between = max(step // DAY, 1)
    ticks: set[datetime] = set()
    day = start.astimezone().date()
    last_day = end.astimezone().date()
    while day <= last_day:
        if day.toordinal() % days_between == 0:
            for hour in hours:
                for minute in minutes:
                    moment = datetime.combine(day, time(hour, minute)).astimezone()
                    if start <= moment <= end:
                        ticks.add(moment)
        day += DAY
    return sorted(ticks)


def _x_tick_labels(ticks: list[datetime], step: timedelta) -> list[str]:
    if step >= DAY:
        return [tick.strftime("%b %d") for tick in ticks]
    labels = []
    previous_day = None
    for tick in ticks:
        label = tick.strftime("%H:%M")
        if tick.date() != previous_day:
            label += tick.strftime(" %b %d")
            previous_day = tick.date()
        labels.append(label)
    return labels


def _build_chart(
    options: tuple[TrendOption, ...],
    aggregates: dict[str, list[ObservationAggregate]],
    bucket_seconds: int,
) -> tuple[tuple[TrendSeries, ...], tuple[YTick, ...], tuple[XTick, ...]]:
    all_points = [point for values in aggregates.values() for point in values]
    if not all_points:
        empty_series = tuple(
            TrendSeries(
                label=option.label,
                unit=option.unit,
                is_comparison=index == 1,
                color=COMPARISON_COLOR,
                points=(),
                area=(),
                segments=(),
                isolated_points=(),
                sample_count=0,
            )
            for index, option in enumerate(options)
        )
        return empty_series, (), ()

    raw_minimum = min(point.value for point in all_points)
    raw_maximum = max(point.value for point in all_points)
    tick_values, decimals = _y_scale(raw_minimum, raw_maximum)
    minimum, maximum = tick_values[0], tick_values[-1]

    plot_width = CHART_WIDTH - PLOT_LEFT - PLOT_RIGHT
    plot_height = CHART_HEIGHT - PLOT_TOP - PLOT_BOTTOM
    padding = timedelta(seconds=max(bucket_seconds / 2, 1))
    plot_start = min(point.observed_at for point in all_points) - padding
    plot_end = max(point.observed_at for point in all_points) + padding
    time_span = max((plot_end - plot_start).total_seconds(), 1)
    baseline = CHART_HEIGHT - PLOT_BOTTOM

    def x(moment: datetime) -> float:
        return PLOT_LEFT + ((moment - plot_start).total_seconds() / time_span) * plot_width

    def y(value: float) -> float:
        return PLOT_TOP + ((maximum - value) / (maximum - minimum)) * plot_height

    result: list[TrendSeries] = []
    for index, option in enumerate(options):
        points = tuple(aggregates[option.value])
        coordinates = tuple((x(point.observed_at), y(point.value)) for point in points)
        groups: list[list[tuple[float, float]]] = []
        previous_at: datetime | None = None
        for point, coordinate in zip(points, coordinates):
            if (
                previous_at is not None
                and (point.observed_at - previous_at).total_seconds()
                > bucket_seconds * 1.5
            ):
                groups.append([])
            if not groups:
                groups.append([])
            groups[-1].append(coordinate)
            previous_at = point.observed_at

        is_comparison = index == 1
        multi_point_groups = [group for group in groups if len(group) > 1]
        result.append(
            TrendSeries(
                label=option.label,
                unit=option.unit,
                is_comparison=is_comparison,
                color=COMPARISON_COLOR,
                points=points,
                area=(
                    ()
                    if is_comparison
                    else tuple(
                        f"{group[0][0]:.1f},{baseline:.1f} "
                        + " ".join(f"{px:.1f},{py:.1f}" for px, py in group)
                        + f" {group[-1][0]:.1f},{baseline:.1f}"
                        for group in multi_point_groups
                    )
                ),
                segments=tuple(
                    " ".join(f"{px:.1f},{py:.1f}" for px, py in group)
                    for group in multi_point_groups
                ),
                isolated_points=tuple(
                    group[0] for group in groups if len(group) == 1
                ),
                sample_count=sum(point.count for point in points),
            )
        )

    y_ticks = tuple(
        YTick(label=f"{value:.{decimals}f}", y=round(y(value), 2)) for value in tick_values
    )
    step = _x_tick_step(plot_start, plot_end)
    ticks = _aligned_ticks(plot_start, plot_end, step)
    labels = _x_tick_labels(ticks, step)
    hide_alternate = len(ticks) > MAX_X_LABELS_ON_NARROW
    x_ticks = tuple(
        XTick(label=label, x=round(x(tick), 2), hidden_on_narrow=hide_alternate and index % 2 == 1)
        for index, (tick, label) in enumerate(zip(ticks, labels))
    )
    return tuple(result), y_ticks, x_ticks


def _chart_description(series: tuple[TrendSeries, ...], range_label: str) -> str:
    if not series or not any(item.points for item in series):
        return "No numeric observations were stored in this range."
    parts = ", ".join(
        f"{item.label} ({item.unit})" if item.unit else item.label for item in series
    )
    return f"{parts} over {range_label.lower()}."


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
    has_comparison = len(series) == 2
    rows = sorted(
        (
            TrendTableRow(
                observed_at=observed_at,
                values=tuple(values),
                delta=(
                    values[1] - values[0]
                    if has_comparison
                    and values[0] is not None
                    and values[1] is not None
                    else None
                ),
            )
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
