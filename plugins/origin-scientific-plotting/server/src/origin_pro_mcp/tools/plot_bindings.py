"""Read dataset bindings from Origin's DataPlot::GetDataRange."""
import json
import math
from pathlib import Path
from threading import local

from ..app import mcp
from ..labtalk_safe import labtalk_name, labtalk_path
from ..origin_connection import activate_window, execute_labtalk, get_lt_str, get_lt_var, get_origin
from ..originpro_backend import get_api, is_available
from .style_helpers import get_plot_info, resolve_plot_column, _COM_COLTYPE_X_ERROR, _COM_COLTYPE_Y_ERROR

_loaded = local()


def _binding_reader():
    if getattr(_loaded, "ready", False):
        return
    source = Path(__file__).resolve().parent / "plot_bindings.c"
    literal = labtalk_path(str(source), "built-in Origin C binding reader")
    if not execute_labtalk(f"opmBindingLoad=run.LoadOC({literal},0);") or get_lt_var("opmBindingLoad") != 0:
        raise RuntimeError("Origin could not load the built-in plot binding reader.")
    _loaded.ready = True



def _plot_queries(graph_name, function, params):
    """Yield native query results for the first layer's non-error plots."""
    name = labtalk_name(graph_name, "graph_name")
    plots = get_plot_info(name, strict=False)
    if not plots or any(plot["is_error"] is None for plot in plots):
        raise ValueError("The graph has no verified data plot list.")
    _binding_reader()
    variable = f"{function}$"
    arguments = ",".join(map(str, params))
    for index, plot in enumerate(plots):
        if plot["is_error"]:
            continue
        if not execute_labtalk(f'{variable}=""; run -oc {function}("{name}",{index},{arguments});'):
            raise RuntimeError(f"Could not query native plot {index + 1}.")
        yield get_lt_str(variable) or "unavailable"


def legend_overlap_counts(graph_name, bounds):
    """Count native points inside four legend rectangles without transferring arrays."""
    if not all(math.isfinite(value) for value in bounds):
        return None
    totals = [0, 0, 0, 0]
    try:
        for result in _plot_queries(graph_name, "opmLegendPoints", map(float, bounds)):
            parts = result.split("|")
            if len(parts) != 4 or any(not item.isascii() or not item.isdecimal() for item in parts):
                return None
            totals = [total + int(count) for total, count in zip(totals, parts)]
    except (RuntimeError, ValueError, AttributeError, TypeError):
        return None
    return totals


def plotted_axis_limits(graph_name, axis, positive_only):
    """Read the real plotted limits after excluding missing or nonpositive points."""
    extremes = []
    try:
        for result in _plot_queries(graph_name, "opmAxisExtent", (int(axis == "y"), int(positive_only))):
            if result == "empty":
                continue
            low, high = map(float, result.split("|"))
            if not all(map(math.isfinite, (low, high))) or low > high:
                return None
            extremes.append((low, high))
    except (RuntimeError, ValueError, AttributeError, TypeError):
        return None
    return (min(low for low, _ in extremes), max(high for _, high in extremes)) if extremes else None


def _source(reference):
    if not reference:
        return None
    value = resolve_plot_column(reference)
    if value is None:
        raise RuntimeError(f"Origin dataset {reference!r} could not be resolved to a worksheet column.")
    return value


def _data_plot_binding(graph_name, layer_index, plot_index, dataset):
    cmd = (f'opmBindingResult$=""; '
           f'run -oc opmReadPlotBinding("{graph_name}",{layer_index},{plot_index});')
    if not execute_labtalk(cmd):
        raise RuntimeError("Origin rejected the DataPlot range query.")
    values = (get_lt_str("opmBindingResult$") or "").split("|")
    if len(values) not in (4, 5) or not values[0] or values[1] != dataset:
        raise RuntimeError("Origin did not return a consistent X/Y dataset range.")
    x, y = _source(values[0])[0], _source(values[1])[0]
    error = _source(values[2])
    result = {"x": x, "y": y, "y_error": error[0] if error else None}
    if len(values) == 5:
        start, end = map(int, values[3:])
        result.update(start_row=start, end_row=end, row_count=end - start + 1)
    return result


def verify_new_plot_rows(graph_name, plot_index, book, sheet, x, y, error, start, end):
    plots = get_plot_info(graph_name, strict=False)
    if plot_index >= len(plots):
        raise RuntimeError(f"Origin did not report the new plot on {graph_name!r}.")
    _binding_reader()
    result = _data_plot_binding(graph_name, 0, plot_index, plots[plot_index]["name"])
    expected_sources = {"x": x, "y": y, "y_error": error}
    for role, column in expected_sources.items():
        observed = result[role]
        actual = (observed["book"].casefold(), observed["sheet"].casefold(), observed["column"]) if observed else None
        expected = (book.casefold(), sheet.casefold(), column) if column else None
        if actual != expected:
            raise RuntimeError(f"Origin bound unexpected {role} data on {graph_name!r}: {actual!r}.")
    if (result.get("start_row"), result.get("end_row")) != (start, end):
        raise RuntimeError(f"Origin did not retain rows {start}–{end} on {graph_name!r}.")
    return result


def _graph_layer_datasets(graph_name):
    if is_available():
        graph = get_api().find_graph(graph_name)
        if graph is not None:
            for layer in graph:
                yield layer.name, [plot.obj.GetDatasetName() for plot in layer.plot_list()]
            return
    else:
        pages = get_origin().GraphPages
        for index in range(pages.Count):
            page = pages.Item(index)
            if page.Name != graph_name:
                continue
            for item in range(page.Layers.Count):
                layer = page.Layers.Item(item)
                plots = layer.DataPlots
                yield layer.Name, [plots.Item(k).Name for k in range(plots.Count)]
            return
    raise ValueError(f"Origin graph {graph_name!r} was not found.")


def read_plot_bindings(graph_name):
    graph_name = labtalk_name(graph_name, "graph_name")
    activate_window(graph_name, "graph_name")
    _binding_reader()
    layers = []
    for layer_index, (layer_name, datasets) in enumerate(_graph_layer_datasets(graph_name)):
        plots = []
        for plot_index, dataset in enumerate(datasets):
            item = {"index": plot_index + 1, "dataset": dataset}
            try:
                found = _source(dataset)
                if found is None:
                    raise ValueError("Origin did not report a worksheet dataset name.")
                column, native = found
                designation = native.Type
                if designation in (_COM_COLTYPE_X_ERROR, _COM_COLTYPE_Y_ERROR):
                    item.update(role="x_error" if designation == _COM_COLTYPE_X_ERROR else "y_error",
                                column=column, verified=True)
                else:
                    item.update(_data_plot_binding(graph_name, layer_index, plot_index, dataset),
                                role="data", verified=True)
            except (RuntimeError, ValueError, AttributeError, TypeError) as error:
                item.update(verified=False, error=str(error))
            plots.append(item)
        layers.append({"index": layer_index + 1, "name": layer_name, "plots": plots})
    return {"graph": graph_name, "layers": layers,
            "all_verified": bool(layers) and all(layer["plots"] and all(p["verified"] for p in layer["plots"])
                                                  for layer in layers)}


@mcp.tool()
def inspect_plot_bindings(graph_name: str) -> str:
    """Read actual worksheet X/Y and error-column bindings for a native XY graph.

    Uses Origin's data range for each plot, not column titles or index guesses.
    Non-worksheet, matrix, implicit-X or unsupported plot types can be reported
    as unverified. Column, layer and available inclusive row numbers are one-based.
    """
    return json.dumps(read_plot_bindings(graph_name), ensure_ascii=False)

