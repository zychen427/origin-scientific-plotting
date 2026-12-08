"""Shared pre-write static validation for graph workflows.

The checks here run for the WHOLE task list (and the common style dict) before
the first Origin write. ``create_graph``'s own native parameter checks are
reused through :func:`graph.validate_create_graph_params`, so the batch entry
points cannot drift from the single-graph tool's PLOT_TYPES table or its
column/name rules. Nothing here opens Origin, reads a file or a worksheet:
template existence, worksheet existence and data ranges stay with the
executing entry point.
"""
import math
import numbers

from ..labtalk_safe import labtalk_text
from .graph import validate_create_graph_params

GRAPH_TASK_REQUIRED = frozenset({
    "graph_name", "data_book", "data_sheet", "x_col", "y_col",
})

GRAPH_TASK_ALLOWED = GRAPH_TASK_REQUIRED | {
    "plot_type", "y_error_col", "z_col", "title", "template", "start_row", "end_row",
}

GRAPH_STYLE_KEYS = frozenset({
    "x_label", "y_label", "x_min", "x_max", "y_min", "y_max", "legend_position",
})

_STYLE_LABEL_KEYS = frozenset({"x_label", "y_label"})
_STYLE_RANGE_KEYS = frozenset({"x_min", "x_max", "y_min", "y_max"})
# Mirrors the labtalk_choice() call in style._apply_publication_style, which is
# the authority; keep the two in sync (that module owns the positioning code
# and is not imported here to keep this check Origin-free and cycle-free).
LEGEND_POSITIONS = frozenset({
    "top-left", "top-right", "bottom-left", "bottom-right",
})


def validate_graph_tasks(tasks, *, message: str = "Provide 1 to 100 graph tasks."):
    """Validate every graph task shape and native parameters; return ``tasks``.

    ``tasks`` must be a non-empty list/tuple of at most 100 dicts with the
    required ``create_graph`` fields and no unknown ones. Each task's static
    parameters (names, 1-based columns and rows, plot_type, y_error_col/z_col, title and
    template shape) are then checked with ``create_graph``'s own helper, so a
    bad second task raises here — before the first graph exists.
    """
    if not isinstance(tasks, (list, tuple)) or not tasks or len(tasks) > 100:
        raise ValueError(message)
    for index, task in enumerate(tasks, 1):
        if (not isinstance(task, dict)
                or not GRAPH_TASK_REQUIRED <= set(task)
                or set(task) - GRAPH_TASK_ALLOWED):
            raise ValueError(
                f"{message} Task {index} must have graph_name, data_book, "
                "data_sheet, x_col and y_col, and no unknown fields; "
                "nothing was created.")
        try:
            validate_create_graph_params(**task)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{message} Task {index} is invalid: {exc} Nothing was created."
            ) from exc
    return tasks


def validate_graph_style(style, *, message: str = "Invalid common style fields."):
    """Validate the common style dict before any Origin write.

    ``None`` skips styling and ``{}`` applies the default publication style,
    both unchanged. A known key must hold what ``apply_publication_style`` can
    use: x/y labels are strings with safe Origin text markup (no quotes, line
    breaks or ``\\q()``/unknown escapes), axis bounds are finite numbers, and
    legend_position is one of the four supported corners.
    """
    if style is None:
        return None
    if not isinstance(style, dict) or set(style) - GRAPH_STYLE_KEYS:
        raise ValueError(message)
    for key, value in style.items():
        if key in _STYLE_LABEL_KEYS:
            if value is None or value == "":
                continue
            if not isinstance(value, str):
                raise ValueError(f"{message} {key} must be a string.")
            try:
                labtalk_text(value, key)
            except ValueError as exc:
                raise ValueError(f"{message} {exc}") from exc
        elif key in _STYLE_RANGE_KEYS:
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, numbers.Real):
                raise ValueError(
                    f"{message} {key} must be a finite number or None.")
            if not math.isfinite(value):
                raise ValueError(
                    f"{message} {key} must be a finite number or None.")
        elif key == "legend_position":
            if not isinstance(value, str) or value not in LEGEND_POSITIONS:
                raise ValueError(
                    f"{message} legend_position must be one of: "
                    f"{', '.join(sorted(LEGEND_POSITIONS))}.")
    return style
