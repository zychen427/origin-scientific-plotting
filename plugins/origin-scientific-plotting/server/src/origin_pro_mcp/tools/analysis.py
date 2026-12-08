import json
import math
from itertools import count, zip_longest

from ..app import mcp
from ..missing import is_origin_missing
from ..worksheet_block import read_worksheet_block, read_worksheet_column
from ..origin_connection import (
    activate_window,
    execute_labtalk,
    get_lt_str,
    get_lt_var,
    get_origin,
    require_worksheet,
    sheet_names,
    workbook_names,
)
from ..labtalk_safe import labtalk_choice, labtalk_name, positive_column, positive_int

_SMOOTH_METHODS = {"sg": 1, "savitzky_golay": 1, "adjacent": 2, "average": 2, "binomial": 3}


def _activate_sheet(book: str, sheet: str) -> None:
    require_worksheet(book, sheet)
    activate_window(book, "data_book")
    execute_labtalk(f'page.active$ = "{sheet}";')


def _ncols() -> int:
    return int(get_lt_var("wks.ncols"))


def _read_column(book: str, sheet: str, col: int) -> list:
    """Read one column's real (non-missing) numeric values."""
    data = read_worksheet_column(get_origin(), f"[{book}]{sheet}", col)
    return [float(value) for value in data
            if isinstance(value, (int, float)) and math.isfinite(value) and not is_origin_missing(value)]


def _prepare_curve_result(data_book, data_sheet, x_col, y_col, prefix, minimum_pairs):
    """Copy aligned numeric inputs before any native operation can modify a sheet."""
    book = labtalk_name(data_book, "data_book")
    sheet = labtalk_name(data_sheet, "data_sheet")
    sx = positive_column(x_col, "x_col")
    sy = positive_column(y_col, "y_col")
    origin = get_origin()
    source = require_worksheet(book, sheet)
    x = read_worksheet_column(origin, source, sx)
    y = read_worksheet_column(origin, source, sy)
    pairs = list(zip_longest(x, y))
    for row, pair in enumerate(pairs, 1):
        if any(value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
        ) for value in pair):
            raise ValueError(f"Expected numeric X/Y data at row {row} in {source}.")
    paired = sum(xval is not None and yval is not None for xval, yval in pairs)
    if paired < minimum_pairs:
        raise ValueError(f"{source} has {paired} numeric X/Y pairs; at least {minimum_pairs} are required.")

    result_book, result_sheet = _create_result_sheet(book, prefix)
    from .worksheet import _write_worksheet_columns
    x_aligned, y_aligned = (list(column) for column in zip(*pairs))
    _write_worksheet_columns(result_book, result_sheet, [x_aligned, y_aligned], "X,Y")
    _activate_sheet(result_book, result_sheet)
    target = f"[{result_book}]{result_sheet}"
    if get_lt_str("wks.name$") != result_sheet:
        raise RuntimeError(f"Origin did not activate result sheet {target}.")
    if not execute_labtalk("wks.col1.type = 4; wks.col2.type = 1;"):
        raise RuntimeError(f"Origin could not set X/Y designations on {target}.")
    return target, x_aligned


def _verify_curve_result(target, column, expected_x):
    origin = get_origin()
    got_x = read_worksheet_column(origin, target, 1)
    for expected, actual in zip_longest(expected_x, got_x):
        if expected is None and actual is None:
            continue
        if not isinstance(actual, (int, float)) or expected is None or not math.isclose(expected, actual, rel_tol=1e-13):
            raise RuntimeError(f"Origin did not retain the aligned X data in {target}.")
    values = read_worksheet_column(origin, target, column)
    if len(values) > len(expected_x):
        raise RuntimeError(f"Origin returned more result rows than source rows in {target}.")
    if not any(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
        raise RuntimeError(f"Origin returned no finite result in column {column} of {target}.")


def _integrate_impl(data_book: str, data_sheet: str, x_col: int, y_col: int) -> str:
    """Integrate Y over X (area under the curve).

    Returns:
        JSON with the integrated area and its result sheet
    """
    target, x = _prepare_curve_result(data_book, data_sheet, x_col, y_col, "Integral", 2)
    out = _ncols() + 1
    if not execute_labtalk(f"integ1 iy:={target}!(1,2) type:=math;"):
        raise ValueError(f"Origin integration failed. Inspect result sheet {target}.")
    area = get_lt_var("integ1.area")
    if not math.isfinite(area) or is_origin_missing(area):
        raise RuntimeError(f"Origin did not return a finite integral for {target}.")
    _verify_curve_result(target, out, x)
    return json.dumps({"area": area, "sheet": target, "result_column": out, "rows": len(x)}, allow_nan=False)


def _differentiate_impl(data_book: str, data_sheet: str, x_col: int, y_col: int) -> str:
    """Compute the derivative dY/dX into a new column.

    Returns:
        Success message naming the new derivative column
    """
    target, x = _prepare_curve_result(data_book, data_sheet, x_col, y_col, "Derivative", 2)
    out = _ncols() + 1
    if not execute_labtalk("wks.addCol();"):
        raise RuntimeError(f"Origin could not create the derivative column in {target}.")
    if not execute_labtalk(f"differentiate iy:={target}!(1,2) oy:={target}!(1,{out});"):
        raise ValueError(f"Origin differentiation failed. Inspect result sheet {target}.")
    _verify_curve_result(target, out, x)
    execute_labtalk(f'wks.col{out}.lname$ = "dY/dX";')
    return f"Derivative written to column {out} of {target}"


def _smooth_impl(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    method: str = "savitzky_golay",
    window: int = 5
) -> str:
    """Smooth a curve into a new column.

    Args:
        method: savitzky_golay (sg), adjacent (moving average), or binomial
        window: number of points in the smoothing window (odd, default 5)

    Returns:
        Success message naming the new smoothed column
    """
    safe_method = labtalk_choice(method.lower(), _SMOOTH_METHODS, "method")
    safe_window = positive_int(window, "window")
    if safe_window < 3 or safe_window % 2 == 0:
        raise ValueError("Smoothing window must be an odd integer of at least 3 points.")
    target, x = _prepare_curve_result(data_book, data_sheet, x_col, y_col, "Smoothed", safe_window)
    out = _ncols() + 1
    if not execute_labtalk("wks.addCol();"):
        raise RuntimeError(f"Origin could not create the smoothed column in {target}.")
    mid = _SMOOTH_METHODS[safe_method]
    if not execute_labtalk(
        f"smooth iy:={target}!(1,2) method:={mid} npts:={safe_window} oy:={target}!(1,{out});"
    ):
        raise ValueError(f"Origin smoothing failed. Inspect result sheet {target}.")
    _verify_curve_result(target, out, x)
    execute_labtalk(f'wks.col{out}.lname$ = "Smoothed";')
    return f"Smoothed curve ({safe_method}, {safe_window} pts) written to column {out} of {target}"


def _interpolate_impl(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    num_points: int = 100,
    method: str = "linear"
) -> str:
    """Resample an XY curve onto evenly spaced X values.

    Args:
        num_points: number of output points across the X range
        method: linear, spline, bspline, or akima

    Returns:
        JSON: output sheet plus the resampled X and Y
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    sx = positive_column(x_col, "x_col")
    sy = positive_column(y_col, "y_col")
    safe_n = positive_int(num_points, "num_points")
    safe_method = labtalk_choice(
        method.lower(), {"linear", "spline", "bspline", "akima"}, "method"
    )
    require_worksheet(safe_book, safe_sheet)
    xvals = _read_column(safe_book, safe_sheet, sx)
    if len(xvals) < 2:
        msg = f"Column {sx} of [{safe_book}]{safe_sheet} has too few X values."
        raise ValueError(msg)
    x_min, x_max = min(xvals), max(xvals)
    if not x_max > x_min:
        raise ValueError(f"Column {sx} of [{safe_book}]{safe_sheet} has only one distinct X value.")
    if safe_n == 1:
        grid = [x_min]
    else:
        grid = [x_min * (1 - index / (safe_n - 1)) + x_max * index / (safe_n - 1)
                for index in range(safe_n - 1)] + [x_max]
    o = get_origin()
    from .worksheet import _write_worksheet_columns, create_worksheet

    created = json.loads(create_worksheet("Interp"))
    out_name, out_sheet = created["name"], created["sheet"]
    result_target = f"[{out_name}]{out_sheet}"
    _write_worksheet_columns(out_name, out_sheet, [grid], "X")
    cmd = (
        f"interp1 ix:={result_target}!col(1) "
        f"iy:=[{safe_book}]{safe_sheet}!({sx},{sy}) "
        f"ox:={result_target}!col(2) method:={safe_method};"
    )
    if not execute_labtalk(cmd):
        raise ValueError(f"Interpolation failed on [{safe_book}]{safe_sheet} ({sx},{sy}). Inspect {result_target}.")
    new_x, new_y = read_worksheet_block(o, result_target, 0, safe_n - 1, 0, 1)
    if any(actual is None or not math.isclose(expected, actual, rel_tol=1e-13)
           for expected, actual in zip(grid, new_x)):
        raise RuntimeError(f"Origin did not retain the interpolation X grid in {result_target}.")
    if not any(isinstance(value, (int, float)) and math.isfinite(value) for value in new_y):
        raise RuntimeError(f"Origin returned no numeric interpolation results in {result_target}.")
    return json.dumps({"sheet": result_target, "x": new_x, "y": new_y}, allow_nan=False)


def _fft_impl(data_book: str, data_sheet: str, x_col: int, y_col: int) -> str:
    """Forward FFT of a signal; outputs a spectrum sheet.

    Uses the X column spacing as the sampling interval, so the Frequency
    column is in real units (1 / X-unit).

    Returns:
        JSON: spectrum sheet and the dominant (peak-amplitude) frequency
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    sx = positive_column(x_col, "x_col")
    sy = positive_column(y_col, "y_col")
    source = require_worksheet(safe_book, safe_sheet)
    origin = get_origin()
    xs = read_worksheet_column(origin, source, sx)
    ys = read_worksheet_column(origin, source, sy)
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError(f"FFT needs at least two aligned X/Y rows in {source}.")
    if any(not isinstance(value, (int, float)) or not math.isfinite(value)
           for column in (xs, ys) for value in column):
        raise ValueError(f"FFT needs finite numeric values without gaps in {source}.")
    interval = (xs[-1] - xs[0]) / (len(xs) - 1)
    # Account for floating-point resolution when X uses a large absolute timestamp.
    tolerance = max(math.ulp(xs[0]), math.ulp(xs[-1])) * 4
    if not math.isfinite(interval) or interval <= 0 or any(
        right <= left or not math.isclose(right - left, interval, rel_tol=1e-8, abs_tol=tolerance)
        for left, right in zip(xs, xs[1:])
    ):
        raise ValueError(f"FFT needs increasing, equally spaced X values in column {sx} of {source}.")

    book, sheet = _create_result_sheet(safe_book, "FFTResult")
    target = f"[{book}]{sheet}"
    if not execute_labtalk(f"fft1 ix:={source}!col({sy}) interval:={interval} rd:={target}!;"):
        raise ValueError(f"FFT failed on {source} column {sy}. Inspect {target}.")
    freq = _find_named_column(book, sheet, "freq", "频率")
    amp = _find_named_column(book, sheet, "amplitude", "振幅") or _find_named_column(book, sheet, "magnitude", "幅度")
    if freq is None or amp is None:
        raise RuntimeError(f"Origin did not return readable frequency and amplitude columns in {target}.")
    fvals = read_worksheet_column(origin, target, freq)
    avals = read_worksheet_column(origin, target, amp)
    if not fvals or len(fvals) != len(avals):
        raise RuntimeError(f"Origin did not return aligned FFT frequency and amplitude in {target}.")
    positive = [(f, amplitude) for f, amplitude in zip(fvals, avals)
                if isinstance(f, (int, float)) and f > 0 and math.isfinite(f)
                and isinstance(amplitude, (int, float)) and math.isfinite(amplitude)]
    dominant = max(positive, key=lambda point: point[1])[0] if positive else None
    return json.dumps({"spectrum_sheet": target, "dominant_frequency": dominant}, allow_nan=False)


def _find_named_column(book: str, sheet: str, *keywords: str):
    """1-based index of the first column whose long name contains keyword."""
    execute_labtalk(f'win -a {book}; page.active$ = "{sheet}";')
    n = _ncols()
    for i in range(1, n + 1):
        lname = get_lt_str(f"wks.col{i}.lname$").lower()
        if any(keyword in lname for keyword in keywords):
            return i
    return None


def _create_result_sheet(book, prefix):
    from .worksheet import create_worksheet
    existing = {name.casefold() for name in sheet_names(book)}
    candidates = (prefix if index == 1 else f"{prefix}{index}" for index in count(1))
    name = next(candidate for candidate in candidates if candidate.casefold() not in existing)
    created = json.loads(create_worksheet(book, name))
    return created["name"], created["sheet"]


def _find_peaks_impl(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    direction: str = "positive",
    local_points: int = 10
) -> str:
    """Find peaks in an XY curve (local-maximum method).

    Args:
        direction: positive, negative, or both
        local_points: neighborhood size for the local-maximum search

    Returns:
        JSON peak positions and the new worksheet containing the native result
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    sx = positive_column(x_col, "x_col")
    sy = positive_column(y_col, "y_col")
    dir_map = {"positive": "p", "negative": "n", "both": "b"}
    safe_dir = labtalk_choice(direction.lower(), dir_map, "direction")
    safe_npts = positive_int(local_points, "local_points")
    origin = get_origin()
    source = require_worksheet(safe_book, safe_sheet)
    x_data = read_worksheet_column(origin, source, sx)
    y_data = read_worksheet_column(origin, source, sy)
    pairs = list(zip_longest(x_data, y_data))
    for row, pair in enumerate(pairs, 1):
        if any(value is not None and (not isinstance(value, (int, float)) or not math.isfinite(value))
               for value in pair):
            raise ValueError(f"Peak finding needs numeric X and Y in {source}; invalid value at row {row}.")
    n_points = sum(x is not None and y is not None for x, y in pairs)
    if n_points < 3:
        raise ValueError(f"Peak finding needs at least three finite X/Y pairs in {source}; found {n_points}.")
    npts_used = min(safe_npts, max(1, (n_points - 2) // 2))

    # pkfind may append an index column by default. Run against a result-sheet
    # copy, so the source data, column labels and designations are preserved.
    book, sheet = _create_result_sheet(safe_book, "Peaks")
    target = f"[{book}]{sheet}"
    from .worksheet import _write_worksheet_columns
    _write_worksheet_columns(book, sheet, [list(column) for column in zip(*pairs)], "X,Y")
    _activate_sheet(book, sheet)
    if get_lt_str("wks.name$") != sheet:
        raise RuntimeError(f"Origin did not activate peak result sheet {target}.")
    cx = _ncols() + 1
    cy = cx + 1
    if not execute_labtalk("wks.col1.type = 4; wks.col2.type = 1; wks.addCol(); wks.addCol();"):
        raise RuntimeError(f"Origin could not prepare peak output columns in {target}.")
    cmd = (
        f"pkfind iy:=(1,2) dir:={dir_map[safe_dir]} method:=max npts:={npts_used} "
        f"ocenter_x:=col({cx}) ocenter_y:=col({cy}) oleft:=<none> oright:=<none>;"
    )
    if not execute_labtalk(cmd):
        raise ValueError(f"Peak finding failed for {source}. Inspect {target}.")
    execute_labtalk(f'wks.col{cx}.lname$ = "Peak X"; wks.col{cy}.lname$ = "Peak Y";')
    xs = read_worksheet_column(origin, target, cx)
    ys = read_worksheet_column(origin, target, cy)
    if (len(xs) != len(ys) or any(not isinstance(value, (int, float)) or not math.isfinite(value)
                                 for series in (xs, ys) for value in series)):
        raise RuntimeError(f"Origin returned unaligned or nonnumeric peak coordinates in {target}.")
    peaks = [{"x": x, "y": y} for x, y in zip(xs, ys)]
    return json.dumps({"peaks": peaks, "count": len(peaks), "local_points_used": npts_used,
                       "sheet": target}, allow_nan=False)


def _column_statistics_impl(data_book: str, data_sheet: str, col: int) -> str:
    """Descriptive statistics for one worksheet column.

    Returns:
        JSON: mean, sd, se, variance, median, min, max, sum, n
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    safe_col = positive_column(col, "col")
    _activate_sheet(safe_book, safe_sheet)
    if not execute_labtalk(f"stats col({safe_col});"):
        msg = f"Statistics failed on [{safe_book}]{safe_sheet} col {safe_col}."
        raise ValueError(msg)
    mean = get_lt_var("stats.mean")
    sd = get_lt_var("stats.sd")
    n = get_lt_var("stats.n")
    execute_labtalk(f"__mcp_med = median(col({safe_col}));")
    median = get_lt_var("__mcp_med")
    se = sd / math.sqrt(n) if n > 0 else 0.0
    return json.dumps({
        "mean": mean,
        "sd": sd,
        "se": se,
        "variance": sd * sd,
        "median": median,
        "min": get_lt_var("stats.min"),
        "max": get_lt_var("stats.max"),
        "sum": get_lt_var("stats.sum"),
        "n": n,
    })


def _compare_means_impl(
    data_book: str,
    data_sheet: str,
    col1: int,
    col2: int,
    equal_variance: bool = False
) -> str:
    """Two-sample t-test between two columns.

    Returns:
        JSON: t, df, p_value, mean1, mean2, equal_variance
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    c1 = positive_column(col1, "col1")
    c2 = positive_column(col2, "col2")
    _activate_sheet(safe_book, safe_sheet)
    equal = 1 if equal_variance else 0
    if not execute_labtalk(
        f"ttest2 irng:=(col({c1}),col({c2})) tail:=two equal:={equal};"
    ):
        msg = f"t-test failed on [{safe_book}]{safe_sheet} cols {c1},{c2}."
        raise ValueError(msg)
    execute_labtalk(f"__m1 = mean(col({c1})); __m2 = mean(col({c2}));")
    return json.dumps({
        "t": get_lt_var("ttest2.stat"),
        "df": get_lt_var("ttest2.df"),
        "p_value": get_lt_var("ttest2.prob"),
        "mean1": get_lt_var("__m1"),
        "mean2": get_lt_var("__m2"),
        "equal_variance": bool(equal_variance),
    })


def _frequency_count_impl(
    data_book: str,
    data_sheet: str,
    col: int,
    bin_min: float,
    bin_max: float,
    bin_size: float
) -> str:
    """Histogram-style frequency counts for one column.

    Args:
        bin_min: lowest bin start
        bin_max: highest bin end
        bin_size: bin width (increment)

    Returns:
        JSON list of {center, end, count, cumulative}
    """
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    safe_col = positive_column(col, "col")
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
               for value in (bin_min, bin_max, bin_size)):
        raise ValueError("Frequency bin bounds and width must be finite numbers.")
    if bin_size <= 0:
        raise ValueError("bin_size must be positive.")
    if bin_max <= bin_min:
        raise ValueError("bin_max must be greater than bin_min.")
    source = require_worksheet(safe_book, safe_sheet)
    sample_count = len(_read_column(safe_book, safe_sheet, safe_col))
    if not sample_count:
        raise ValueError(f"Column {safe_col} of {source} contains no finite observations.")

    book, sheet = _create_result_sheet(safe_book, "FreqCount")
    target = f"[{book}]{sheet}"
    cmd = (
        f"freqcounts irng:={source}!col({safe_col}) min:={bin_min} max:={bin_max} "
        f"stepby:=0 inc:={bin_size} outleft:=1 outright:=1 "
        f"center:=1 end:=1 count:=1 cumulcount:=1 freq:=0 cumulfreq:=0 rd:={target}!;"
    )
    if not execute_labtalk(cmd):
        raise ValueError(f"Frequency count failed for {source} column {safe_col}. Inspect {target}.")
    origin = get_origin()
    columns = [read_worksheet_column(origin, target, index) for index in range(1, 5)]
    if len({len(column) for column in columns}) != 1 or not columns[0]:
        raise RuntimeError(f"Origin did not return aligned frequency columns in {target}.")
    bins = []
    total = 0
    for row in zip(*columns):
        if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in row):
            raise RuntimeError(f"Origin returned an unreadable bin in {target}.")
        center, end, n, cumulative = row
        total += n
        if n < 0 or n % 1 or cumulative != total:
            raise RuntimeError(f"Frequency counts or cumulative counts do not agree in {target}.")
        bins.append({"center": center, "end": end, "count": n, "cumulative": cumulative})
    if total != sample_count:
        raise RuntimeError(f"Frequency counts in {target} sum to {total}; expected {sample_count}.")
    return json.dumps({"sheet": target, "bins": bins}, allow_nan=False)


# --- Consolidated dispatchers (Phase 2) ---------------------------------------

_TRANSFORM_METHODS = {
    "integrate", "differentiate", "smooth", "interpolate", "fft", "find_peaks"
}


@mcp.tool()
def transform(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    method: str,
    window_size: int | None = None,
    smooth_method: str | None = None,
    num_points: int | None = None,
    interp_method: str | None = None,
    direction: str | None = None,
    local_points: int | None = None,
) -> str:
    """Run a numerical transform on an XY curve.

    Args:
        data_book, data_sheet: source workbook and sheet.
        x_col, y_col: 1-based columns.
        method: "integrate" (area and cumulative output), "differentiate" (dY/dX),
            or "smooth" create fresh result sheets with aligned X/Y copies.
            "interpolate" (evenly spaced X ->
            {sheet,x,y}), "fft" (uniformly sampled real XY -> spectrum sheet),
            "find_peaks" (maxima -> {peaks,count,sheet}).
        window_size: smoothing window in points, odd (smooth; default 5);
            smooth_method: savitzky_golay (default), adjacent or binomial.
        num_points: output points (interpolate; default 100); interp_method:
            linear (default), spline, bspline or akima.
        direction: positive (default), negative or both (find_peaks);
            local_points: local-maximum neighbourhood (default 10).
    Returns the result (see method)."""
    safe_method = labtalk_choice(method.lower(), _TRANSFORM_METHODS, "method")
    if safe_method == "integrate":
        return _integrate_impl(data_book, data_sheet, x_col, y_col)
    if safe_method == "differentiate":
        return _differentiate_impl(data_book, data_sheet, x_col, y_col)
    if safe_method == "smooth":
        return _smooth_impl(
            data_book, data_sheet, x_col, y_col,
            method=smooth_method if smooth_method is not None else "savitzky_golay",
            window=window_size if window_size is not None else 5,
        )
    if safe_method == "interpolate":
        return _interpolate_impl(
            data_book, data_sheet, x_col, y_col,
            num_points=num_points if num_points is not None else 100,
            method=interp_method if interp_method is not None else "linear",
        )
    if safe_method == "fft":
        return _fft_impl(data_book, data_sheet, x_col, y_col)
    return _find_peaks_impl(
        data_book, data_sheet, x_col, y_col,
        direction=direction if direction is not None else "positive",
        local_points=local_points if local_points is not None else 10,
    )


_STATS_OPS = {"column", "compare_means", "frequency"}


@mcp.tool()
def stats(
    data_book: str,
    data_sheet: str,
    op: str,
    col: int,
    col2: int | None = None,
    bin_min: float | None = None,
    bin_max: float | None = None,
    bin_size: float | None = None,
    equal_variance: bool | None = None,
) -> str:
    """Column stats: describe/compare/bin

    Args:
        data_book, data_sheet: source. op: "column" -> mean/sd/se/variance/
            median/min/max/sum/n, "compare_means" -> t/df/p_value/mean1/mean2/
            equal_variance (t-test), "frequency" -> sheet/bins.
        col: primary (1-based); col2: compare_means.
        bin_min, bin_max, bin_size: range/width (frequency).
        equal_variance: assume equal variance (compare_means, False)."""
    safe_op = labtalk_choice(op.lower(), _STATS_OPS, "op")
    if safe_op == "column":
        return _column_statistics_impl(data_book, data_sheet, col)
    if safe_op == "compare_means":
        if col2 is None:
            msg = "stats op 'compare_means' requires col2."
            raise ValueError(msg)
        return _compare_means_impl(
            data_book, data_sheet, col, col2,
            equal_variance if equal_variance is not None else False,
        )
    if bin_min is None or bin_max is None or bin_size is None:
        msg = "stats op 'frequency' requires bin_min, bin_max, and bin_size."
        raise ValueError(msg)
    return _frequency_count_impl(data_book, data_sheet, col, bin_min, bin_max, bin_size)
