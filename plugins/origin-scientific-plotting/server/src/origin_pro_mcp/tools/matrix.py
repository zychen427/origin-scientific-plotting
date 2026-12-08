import json
import math

from ..app import mcp
from ..missing import is_origin_missing
from ..originpro_native import NativeOrigin
from ..origin_connection import (
    execute_labtalk,
    get_lt_str,
    get_origin,
    graph_names,
    matrix_names,
    require_matrix,
    require_worksheet,
)
from ..labtalk_safe import (
    labtalk_choice,
    labtalk_name,
    labtalk_text,
    positive_column,
    positive_int,
)

# matrix plot type -> Origin plot ID (verified live on Origin 2020)
_MATRIX_PLOT_TYPES = {
    "surface": 103,   # OpenGL 3D colormap surface
    "contour": 226,   # filled contour
    "heatmap": 105,
    "image": 220,
}
# Surface is OpenGL and must own its graph window.
_MATRIX_OWN_GRAPH = {"surface"}
# The colormapped types (surface/contour/heatmap) come from an Origin system
# template that carries a data-linked color scale (colorbar) by default. The
# "image" plot (type 220) is the exception: it renders a CONTINUOUS per-cell map
# (layer.cmap.numColors == 256) but has NO color scale, and one cannot be
# scripted onto it (every layer.colorscale.* / Colorscale.visible path no-ops —
# live-probed 2026-07-11). For a continuous map that STILL keeps a colorbar, use
# a heatmap + colormap(levels=64) — NOT an image plot. Verified live (Origin 2020).
_MATRIX_TEMPLATES = {
    "surface": "glcmap",   # OpenGL Z-colored surface + color scale
    "contour": "CONTOUR",  # filled contour + color scale
    "heatmap": "HeatMap",  # cell heatmap + color scale
    "image": "image",      # image plot — continuous, NO color scale
}

def _create_matrix_book(name: str) -> str:
    """Create a matrix book and return its actual (uniquified) name."""
    # newbook auto-uniquifies the name on collision; read it back.
    execute_labtalk(f'newbook mat:=1 name:="{name}" option:=1;')
    return get_lt_str("page.name$")


@mcp.tool()
def create_matrix(book_name: str, rows: int = 10, cols: int = 10) -> str:
    """Create a new matrix book in Origin.

    Matrices back 3D surface, contour, heatmap, and image plots.

    Args:
        book_name: Name for the new matrix book
        rows: Initial number of rows (default 10)
        cols: Initial number of columns (default 10)

    Returns:
        JSON object: {"name": <actual matrix book name>, "requested_name":
        <book_name>, "renamed": <bool, true if Origin uniquified the name>,
        "rows": <rows>, "cols": <cols>}
    """
    safe_book = labtalk_name(book_name, "book_name")
    safe_rows = positive_int(rows, "rows")
    safe_cols = positive_int(cols, "cols")
    name = _create_matrix_book(safe_book)
    if not execute_labtalk(f"win -a {name}; mdim cols:={safe_cols} rows:={safe_rows};"):
        msg = f"Origin could not size matrix '{name}' to {safe_cols}x{safe_rows}."
        raise ValueError(msg)
    # Verify mdim took by reading the dims back (wks.nrows/ncols on the active
    # matrix — live-confirmed the correct read). Best-effort: skip when the
    # read is unavailable (0, e.g. test doubles) so this never false-alarms.
    o = get_origin()
    o.Execute(f"win -a {name};")
    got_rows = o.LTVar("wks.nrows")
    got_cols = o.LTVar("wks.ncols")
    if (got_rows and int(round(got_rows)) != safe_rows) or (
        got_cols and int(round(got_cols)) != safe_cols
    ):
        msg = (
            f"Matrix '{name}' size did not take: requested {safe_cols}x{safe_rows}, "
            f"read back {int(round(got_cols))}x{int(round(got_rows))}."
        )
        raise ValueError(msg)
    return json.dumps({
        "name": name,
        "requested_name": safe_book,
        "renamed": name != safe_book,
        "rows": safe_rows,
        "cols": safe_cols,
    })


@mcp.tool()
def set_matrix_data(book_name: str, data: str) -> str:
    """Write a 2D numeric grid into a matrix.

    Args:
        book_name: Matrix book name
        data: JSON array of equal-length rows, e.g. [[1,2,3],[4,5,6]]. A cell
              may be JSON null (or NaN) to write an Origin missing value —
              rendered as a hole in the colormap (heatmaps with missing cells
              are a real materials-science case). Round-trips back to null via
              get_matrix_data.

    Returns:
        Success message
    """
    safe_book = labtalk_name(book_name, "book_name")
    target = require_matrix(safe_book)
    try:
        grid = json.loads(data)
    except json.JSONDecodeError as exc:
        msg = (
            "data must be a JSON array of arrays, e.g. [[1,2,3],[4,5,6]]. "
            f"Parse error: {exc}"
        )
        raise ValueError(msg) from exc
    if (
        not isinstance(grid, list)
        or not grid
        or not all(isinstance(r, list) and r for r in grid)
    ):
        msg = "data must be a non-empty JSON array of non-empty rows."
        raise ValueError(msg)
    width = len(grid[0])
    if any(len(r) != width for r in grid):
        msg = "all rows must have the same length (a rectangular grid)."
        raise ValueError(msg)
    # null / NaN -> float('nan'): live-confirmed that PutMatrix accepts NaN and
    # stores Origin's missing sentinel (reads back as -1.23456789e-300, which
    # get_matrix_data maps to null). No per-cell LabTalk fallback is needed.
    float_grid = []
    for i, row in enumerate(grid):
        frow = []
        for j, value in enumerate(row):
            if value is None or isinstance(value, float) and math.isnan(value):
                frow.append(float("nan"))
                continue
            if isinstance(value, bool):
                raise ValueError(f"Matrix row {i + 1}, column {j + 1} is boolean.")
            try:
                numeric = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Matrix row {i + 1}, column {j + 1} must contain a number.") from exc
            if not math.isfinite(numeric) or is_origin_missing(numeric):
                raise ValueError(f"Matrix row {i + 1}, column {j + 1} needs a finite number or null.")
            frow.append(numeric)
        float_grid.append(frow)
    origin = get_origin()
    # OriginExt marshals matrices as columns, while traditional COM uses rows.
    payload = [list(column) for column in zip(*float_grid)] if isinstance(origin, NativeOrigin) else float_grid
    if not origin.PutMatrix(target, payload):
        raise ValueError(f"Origin rejected the matrix data for {target}.")
    actual = list(_read_matrix_rows(origin, target))
    if len(actual) != len(float_grid) or any(len(row) != width for row in actual):
        raise RuntimeError(f"Matrix {target} did not retain the requested dimensions after writing.")
    for i, (expected_row, actual_row) in enumerate(zip(float_grid, actual), 1):
        for j, (expected, value) in enumerate(zip(expected_row, actual_row), 1):
            if math.isnan(expected):
                matches = is_origin_missing(value)
            else:
                matches = not is_origin_missing(value) and math.isclose(expected, value, rel_tol=1e-13)
            if not matches:
                raise RuntimeError(f"Matrix {target} readback mismatch at row {i}, column {j}. Check for partial writes.")
    return f"Set {len(float_grid)}x{width} matrix in {target} (readback verified)"


def _read_matrix_rows(origin, target):
    data = origin.GetMatrix(target)
    if not isinstance(data, (list, tuple)):
        mats = ", ".join(matrix_names()) or "(none)"
        raise ValueError(f"Matrix {target} not found. Open matrices: {mats}.")
    if any(not isinstance(vector, (list, tuple)) or len(vector) != len(data[0]) for vector in data):
        raise RuntimeError(f"Origin reported an invalid rectangular matrix for {target}.")
    return zip(*data) if isinstance(origin, NativeOrigin) else data


@mcp.tool()
def get_matrix_data(book_name: str) -> str:
    """Read a matrix back as JSON.

    Args:
        book_name: Matrix book name

    Returns:
        JSON object {"rows": [[...], ...]}; empty cells are null

    Raises:
        ValueError: if the matrix is not found.
    """
    safe_book = labtalk_name(book_name, "book_name")
    target = require_matrix(safe_book)
    data = _read_matrix_rows(get_origin(), target)
    rows = [[None if is_origin_missing(value) else value for value in row] for row in data]
    return json.dumps({"rows": rows}, allow_nan=False)


@mcp.tool()
def worksheet_to_matrix(
    data_book: str,
    data_sheet: str,
    x_col: int,
    y_col: int,
    z_col: int,
    rows: int = 20,
    cols: int = 20,
    matrix_book: str = ""
) -> str:
    """Grid XYZ worksheet columns into a matrix (xyz2mat) for 3D
    surface/contour/heatmap.

    Args:
        data_book, data_sheet: source workbook and sheet.
        x_col, y_col, z_col: column numbers (1-based).
        rows: output matrix rows (default 20). cols: columns (default 20).
        matrix_book: optional output matrix book name.
    Returns {name,requested_name,renamed,source,rows,cols} where "source" is
    "[data_book]data_sheet"."""
    safe_book = labtalk_name(data_book, "data_book")
    safe_sheet = labtalk_name(data_sheet, "data_sheet")
    safe_x = positive_column(x_col, "x_col")
    safe_y = positive_column(y_col, "y_col")
    safe_z = positive_column(z_col, "z_col")
    safe_rows = positive_int(rows, "rows")
    safe_cols = positive_int(cols, "cols")
    require_worksheet(safe_book, safe_sheet)

    # xyz2mat needs the Z column designated as Z (type 6) on the active sheet.
    execute_labtalk(f'win -a {safe_book}; page.active$ = "{safe_sheet}"; wks.col{safe_z}.type = 6;')

    requested_name = labtalk_name(matrix_book, "matrix_book") if matrix_book else None
    name = _create_matrix_book(requested_name or "Matrix")
    cmd = (
        f"xyz2mat iz:=[{safe_book}]{safe_sheet}!({safe_x},{safe_y},{safe_z}) "
        f"settings.ConvertToMatrix.columns:={safe_cols} "
        f"settings.ConvertToMatrix.rows:={safe_rows} "
        f"om:=[{name}]MSheet1!;"
    )
    if not execute_labtalk(cmd):
        execute_labtalk(f"win -cd {name};")
        msg = (
            f"XYZ gridding failed for [{safe_book}]{safe_sheet}!"
            f"({safe_x},{safe_y},{safe_z}). Check that the columns contain data."
        )
        raise ValueError(msg)
    return json.dumps({
        "name": name,
        "requested_name": requested_name,
        "renamed": bool(requested_name) and name != requested_name,
        "source": f"[{safe_book}]{safe_sheet}",
        "rows": safe_rows,
        "cols": safe_cols,
    })


@mcp.tool()
def create_matrix_plot(
    matrix_book: str,
    plot_type: str = "heatmap",
    graph_name: str = "",
    z_label: str = ""
) -> str:
    """Plot a matrix book as a surface, contour, heatmap or image.

    Args:
        matrix_book: matrix book name (see create_matrix/worksheet_to_matrix).
        plot_type: "surface" (3D), "contour" or "heatmap" (each with a color
            scale) versus "image" (per-cell map, NO colorbar). For a smooth map
            with a colorbar use heatmap + colormap(levels=64).
        graph_name: new graph name.
        z_label: optional Z label ("Intensity (a.u.)"); sets the matrix long
            name, driving the Z and colorbar titles.
    Returns {name,requested_name,renamed,plot_type}."""
    safe_book = labtalk_name(matrix_book, "matrix_book")
    safe_type = labtalk_choice(plot_type, _MATRIX_PLOT_TYPES, "plot_type")
    pid = _MATRIX_PLOT_TYPES[safe_type]
    target = require_matrix(safe_book)
    requested = labtalk_name(graph_name, "graph_name") if graph_name else None
    # The matrix long name flows into %(?Z) → Z-axis title + color scale.
    if z_label:
        execute_labtalk(
            f'win -a {safe_book}; wks.col1.lname$ = {labtalk_text(z_label, "z_label")};'
        )

    tmpl = _MATRIX_TEMPLATES[safe_type]
    # Surface is an OpenGL Z-colored mesh (no 2D plot id); its colormap comes
    # from the glcmap template. The 2D types take their plot id plus the matching
    # template; contour/heatmap supply a data-linked color scale, but "image"
    # does not (continuous map, no colorbar — see _MATRIX_TEMPLATES). Activate
    # the matrix first so plotm spawns a fresh graph window.
    plot_clause = "" if safe_type in _MATRIX_OWN_GRAPH else f"plot:={pid} "
    execute_labtalk(f"win -a {safe_book};")
    before = set(graph_names())
    if not execute_labtalk(
        f"plotm im:={target}! {plot_clause}ogl:=<new template:={tmpl}>;"
    ):
        msg = f"Could not plot matrix {target} as {safe_type}."
        raise ValueError(msg)
    new = set(graph_names()) - before
    name = new.pop() if new else get_lt_str("page.name$")
    if requested and name != requested and execute_labtalk(
        f"win -r {name} {requested};"
    ):
        name = requested
    return json.dumps({
        "name": name,
        "requested_name": requested,
        "renamed": bool(requested) and name != requested,
        "plot_type": safe_type,
    })
