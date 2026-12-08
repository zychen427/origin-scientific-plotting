"""Native, file-backed mass-spectrometry workflow with verified checkpoints."""
import json
import math
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..app import mcp
from ..origin_connection import get_origin, get_remembered_project_path, graph_names, workbook_names
from ..originpro_backend import create_xy_graph, get_api, write_columns
from ..spectrum_plan import file_digest, plan
from .batch_workflows import batch_export_checked
from .graph import axis
from .plot_bindings import read_plot_bindings
from .project import load_project, new_project
from .research_workflows import merge_graphs_grid, save_project_checkpoint
from .resumable import _digest, _write_journal
from .style import _apply_publication_style, set_legend
from .text_annotations import put_annotation
from .worksheet import create_worksheet


def _columns(points, sticks=False):
    """Return the worksheet columns for one spectrum.

    A stick plot is baseline / peak / baseline per point; building ``xs`` and
    ``ys`` directly avoids the 3N temporary point pairs a zip-transpose needs.
    ``points`` are ``(source_row, mz, intensity)``; the non-stick branch keeps
    m/z, intensity and source row so Raw/Processed provenance is unchanged.
    """
    if sticks:
        if not points:
            return []  # historical internal contract; callers require >= 1 peak
        xs, ys = [], []
        for _, mz, y in points:
            xs.extend((mz, mz, mz))
            ys.extend((0.0, y, 0.0))
        return [xs, ys]
    return [[item[index] for item in points] for index in (1, 2, 0)]


def _table(book, sheet, data, *, create):
    if create:
        response = json.loads(create_worksheet(book, sheet))
        if (response["name"], response["sheet"]) != (book, sheet):
            raise RuntimeError(f"Unexpected native worksheet name: {response}")
        write_columns(book, sheet, data, ["质荷比", "强度", "来源行"][:len(data)])
        return

    actual = get_api().find_sheet("w", f"[{book}]{sheet}")
    if actual is None or actual.cols != len(data):
        raise RuntimeError(f"Worksheet dimensions differ for [{book}]{sheet}.")
    for index, values in enumerate(data):
        column = actual.to_list(index)
        if len(column) != len(values) or any(not math.isclose(x, y, rel_tol=1e-13, abs_tol=0)
                                             for x, y in zip(column, values)):
            raise RuntimeError(f"Readback mismatch for [{book}]{sheet}, column {index + 1}.")


def _check_bindings(graph, expected):
    result = read_plot_bindings(graph)
    if not result["all_verified"] or len(result["layers"]) != len(expected):
        raise RuntimeError(f"Unverified plot bindings in {graph}: {result}")
    for layer, (book, sheet) in zip(result["layers"], expected):
        plots = layer["plots"]
        if len(plots) != 1 or plots[0].get("role") != "data":
            raise RuntimeError(f"Unexpected plot type or number of plots in {graph} layer {layer['index']}.")
        for component, column in (("x", 1), ("y", 2)):
            src = plots[0][component]
            if (src["book"], src["sheet"], src["column"]) != (book, sheet, column):
                raise RuntimeError(f"{graph} layer {layer['index']} points to the wrong {component.upper()} column.")
    return result


def _group(index, entry, plot, graph_settings, *, create, saved=None):
    name, raw, processed = entry
    book = f"MSData{index + 1:03d}"
    _table(book, "Raw", _columns(raw), create=create)
    sheet = "Raw"
    if processed is not raw:
        sheet = "Processed"
        _table(book, sheet, _columns(processed), create=create)
    if plot == "sticks":
        sheet = "Sticks"
        _table(book, sheet, _columns(processed, sticks=True), create=create)
    if create:
        graph = create_xy_graph(f"MSSpec{index + 1:03d}", book, sheet, 1, 2, "line",
                                template=graph_settings["template"] or "")
        settings = dict(graph_settings["shared_limits"])
        ylabel = graph_settings["ylabel"]
        if not graph_settings["template"]:
            _apply_publication_style(graph, x_label="m/z", y_label=ylabel,
                                     show_legend=False, **settings)
        else:
            axis(graph, "labels", "x", label="m/z")
            axis(graph, "labels", "y", label=ylabel)
            for axis_name in ("x", "y"):
                if f"{axis_name}_min" in settings:
                    axis(graph, "range", axis_name, range_min=settings[f"{axis_name}_min"],
                         range_max=settings[f"{axis_name}_max"])
            set_legend(graph, visible=False)
        put_annotation(graph, "mcpSample", name, 2, 3, percent=True)
    else:
        graph = saved["graph"]
    binding = _check_bindings(graph, [(book, sheet)])
    return {"index": index, "label": name, "graph": graph, "book": book, "sheet": sheet,
            "binding": binding}


def _range(values):
    lo, hi = min(values), max(values)
    return (lo, hi) if hi > lo else (lo - max(abs(lo)*0.05, 0.05), hi + max(abs(hi)*0.05, 0.05))


def _settings(report, entries):
    job = report["job"]
    ylabel = "归一化强度" if job.get("normalization") == "max" else "扣背景强度" if job.get("background") else "强度"
    limits = {}
    for index, key in ((1, "x"), (2, "y")):
        if (job.get("panel") or {}).get(f"share_{key}"):
            individual = [_range([value[index] for value in data])
                          for _, _, data in entries]
            lo = min(item[0] for item in individual)
            hi = max(item[1] for item in individual)
            if key == "y" and job["plot"] == "sticks":
                lo, hi = min(lo, 0.0), max(hi, 0.0)
            padding = (hi - lo) * 0.035
            bottom = lo if key == "y" and lo == 0 else lo - padding
            limits.update({f"{key}_min":bottom, f"{key}_max":hi + padding})
    return {"ylabel": ylabel, "template": report["template"], "shared_limits": limits}


def _check_panel(graph, groups, settings):
    result = _check_bindings(graph, [(row["book"], row["sheet"]) for row in groups])
    active = get_api().find_graph(graph)
    for key in ("x", "y"):
        limits = settings["shared_limits"]
        if f"{key}_min" not in limits:
            continue
        expected = (limits[f"{key}_min"], limits[f"{key}_max"])
        for layer in active:
            actual = layer.axis(key).limits[:2]
            if any(not math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12) for a,b in zip(actual,expected)):
                raise RuntimeError(f"Merged panel did not preserve the shared {key.upper()} range.")
    return result


def _verified_project(report, entries, reference, state, settings):
    if reference is not None:
        _table("MSRef", "Reference", _columns(reference), create=False)
    for record in state["groups"]:
        _group(record["index"], entries[record["index"]], report["job"]["plot"],
               settings, create=False, saved=record)
    if state["panel"] is not None:
        _check_panel(state["panel"]["graph"], state["groups"], settings)


def _require_clean_project(allowed_path, allow_replace):
    current = get_remembered_project_path()
    allowed = current and allowed_path and Path(current).resolve() == allowed_path
    if not allow_replace and (get_origin().IsModified or (not allowed and (current or graph_names() or workbook_names()))):
        raise ValueError("Save any existing work and use a fresh Origin session, or explicitly pass replace_current=true.")
    if allow_replace and not allowed:
        new_project(replace_current=True)


def _save_state(path, state):
    _write_journal(str(path), state)


def _project_file(out, name):
    if not re.fullmatch(r"(?:spectra|checkpoint-[0-9]{3}(?:-[a-f0-9]{32})?|candidate-[a-f0-9]{32})[.]opju", name):
        raise ValueError(f"Unexpected batch project filename: {name!r}.")
    item = out / name
    if item.is_symlink():
        raise ValueError(f"A batch project cannot be a symbolic link: {item}")
    return item


def _commit_pending(path, state, report, entries, reference, settings):
    pending = state["pending_project"]
    out = path.parent
    candidate = _project_file(out, pending["file"])
    final = pending["final"]
    groups = pending["groups"]
    if (state["groups"] != groups[:len(state["groups"])]
            or not len(state["groups"]) < len(groups) <= len(entries)
            or [group["index"] for group in groups] != list(range(len(groups)))
            or final != (len(groups) == len(entries))
            or not candidate.name.startswith("candidate-" if final else "checkpoint-")):
        raise ValueError("Pending project records do not match the batch.")
    dest = out / "spectra.opju" if final else candidate
    digest = pending["sha256"]
    if final and os.path.lexists(dest):
        if dest.is_symlink() or os.path.lexists(candidate) or not dest.is_file() or file_digest(dest) != digest:
            raise FileExistsError(f"Unverified project at {dest}; the candidate and prior checkpoint were preserved.")
    else:
        if not candidate.is_file() or file_digest(candidate) != digest:
            raise RuntimeError(f"Pending project does not match its journal: {candidate}")
        if final:
            # Origin keeps the active OPJU open on Windows without permission to rename it.
            current = get_remembered_project_path()
            if current and Path(current).resolve() == candidate:
                new_project(replace_current=True)
            # On Windows, rename refuses an existing destination.
            os.rename(candidate, dest)

    updated = {**state, "project": {"file": dest.name, "sha256": digest},
               "final_project": final, "groups": groups, "panel": pending["panel"]}
    updated.pop("pending_project")
    load_project(str(dest), replace_current=True)
    _verified_project(report, entries, reference, updated, settings)
    _save_state(path, updated)

    old = state["project"]
    state.clear()
    state.update(updated)
    if old is not None and old["file"].startswith("checkpoint-"):
        # Only remove the exact previous intermediate after atomically committing the new one.
        try:
            previous = _project_file(out, old["file"])
            if previous.is_file() and file_digest(previous) == old["sha256"]:
                previous.unlink()
        except (OSError, ValueError):
            pass


def _save_verified(path, state, report, entries, reference, settings, final):
    out = path.parent
    if final and os.path.lexists(out / "spectra.opju"):
        committed = state.get("project")
        last = committed["file"] if committed else "none"
        raise FileExistsError(f"Unverified project at {out / 'spectra.opju'}; last committed checkpoint: {last}.")
    index = len(state["groups"])
    prefix = "candidate" if final else f"checkpoint-{index:03d}"
    candidate = out / f"{prefix}-{uuid4().hex}.opju"
    save_project_checkpoint(str(candidate))
    # Keep the last verified state authoritative until the candidate reopens and passes readback.
    committed = json.loads(path.read_text(encoding="utf-8"))
    committed["pending_project"] = {
        "file": candidate.name, "sha256": file_digest(candidate), "final": final,
        "groups": state["groups"], "panel": state["panel"],
    }
    _save_state(path, committed)
    _commit_pending(path, committed, report, entries, reference, settings)
    state.clear()
    state.update(committed)


def _publish_exports(path, state, graphs, report):
    target_dir = path.parent
    for graph in graphs:
        for fmt in report["formats"]:
            key = f"{graph}.{fmt}"
            target = target_dir / key
            known = state["exports"].get(key)
            if target.exists():
                if not known or file_digest(target) != known["sha256"]:
                    raise FileExistsError(f"Export exists with unverified contents: {target}")
                if known["status"] != "verified":
                    known["status"] = "verified"
                    _save_state(path, state)
                continue
            with TemporaryDirectory(prefix=".origin-export-", dir=target_dir) as temp:
                result = json.loads(batch_export_checked([graph], temp, [fmt], report["width"]))
                if result["status"] != "success" or len(result["results"]) != 1:
                    raise RuntimeError(f"Origin export {key} failed: {result['results']}")
                item = result["results"][0]
                source = Path(item["path"])
                item.update(status="publishing", path=str(target), sha256=file_digest(source))
                state["exports"][key] = item
                _save_state(path, state)
                # Windows rename refuses an existing destination and stays on the same volume.
                os.rename(source, target)
                item["status"] = "verified"
                _save_state(path, state)


@mcp.tool()
def plan_spectrum_batch(manifest_path: str, resume: bool = False) -> str:
    """Validate an Origin spectrum JSON manifest and summarize numeric preprocessing.

    Checks source cells, roles, template, common axes and output path. Writes no
    files. Supports the same manifest as run_spectrum_batch and the research CLI.
    """
    report, _, _, out = plan(manifest_path, resume=resume)
    return json.dumps({**report,"output":str(out),"status":"validated"},ensure_ascii=False)


@mcp.tool()
def run_spectrum_batch(manifest_path: str, resume: bool = False, replace_current: bool = False,
                       timeout: float = 300.0) -> str:
    """Process a spectrum manifest in one Origin session and verify the editable project.

    Shared MCP/CLI implementation. Optional graph template and panel grid.
    Reads files in the Origin worker and returns summaries instead of peak arrays.
    Writes batch.json, verified checkpoints, spectra.opju, and requested exports.
    For resume, use the same manifest and a clean session; previously committed
    project contents and export hashes are checked before continuing. An uncertain
    write is never replayed into the project where the write may have happened.
    """
    if not 1 <= timeout <= 1800:
        raise ValueError("timeout must be between 1 and 1800 seconds.")
    report, entries, reference, out = plan(manifest_path, resume=resume)
    settings = _settings(report, entries)
    identity = _digest({"job":report["job"],"source":report["source"],"source_sha256":report["source_sha256"],
                        "template":report["template"],"template_sha256":report["template_sha256"]})
    if not resume:
        _require_clean_project(None, replace_current)
        out.mkdir(parents=True, exist_ok=False)
    path = out / "batch.json"
    lock = out / "batch.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise RuntimeError(f"Batch is active or ended unexpectedly. Inspect {lock} before continuing.") from error
    try:
        with os.fdopen(fd,"w",encoding="ascii") as stream:
            stream.write(f"pid={os.getpid()}\n")
        if resume:
            state = json.loads(path.read_text(encoding="utf-8"))
            if state.get("schema") != 1 or state.get("identity") != identity:
                raise ValueError("Batch inputs or template differ from the verified journal.")
        else:
            state = {"schema":1,"identity":identity,"groups":[],"panel":None,"exports":{},
                     "project":None,"final_project":False,"status":"started","input":report}
            _save_state(path, state)
        checkpoint = state["project"]
        checkpoint_path = _project_file(out, checkpoint["file"]) if checkpoint else None
        if resume:
            _require_clean_project(checkpoint_path, replace_current)
            if checkpoint_path is not None:
                if not checkpoint_path.is_file() or file_digest(checkpoint_path) != checkpoint["sha256"]:
                    raise RuntimeError(f"The last saved project does not match its journal: {checkpoint_path}")
            if "pending_project" in state:
                _commit_pending(path, state, report, entries, reference, settings)
                checkpoint = state["project"]
            elif checkpoint_path is not None:
                load_project(str(checkpoint_path), replace_current=True)
                _verified_project(report, entries, reference, state, settings)

        if not state["final_project"]:
            if not checkpoint and reference is not None:
                _table("MSRef","Reference",_columns(reference),create=True)
            for index in range(len(state["groups"]), len(entries)):
                record = _group(index, entries[index], report["job"]["plot"], settings, create=True)
                state["groups"].append(record)
                if (index + 1) % report["checkpoint_every"] == 0 and index + 1 < len(entries):
                    _save_verified(path, state, report, entries, reference, settings, False)
            panel = report["job"].get("panel")
            if panel is not None:
                graph = json.loads(merge_graphs_grid([g["graph"] for g in state["groups"]],
                                                     panel["rows"],panel["columns"]))["name"]
                state["panel"] = {"graph": graph, "binding": _check_panel(graph,state["groups"],settings)}
            if file_digest(report["source"]) != report["source_sha256"] or (
                    report["template"] and file_digest(report["template"]) != report["template_sha256"]):
                raise RuntimeError("The source or template changed during the batch.")
            _save_verified(path, state, report, entries, reference, settings, True)

        graphs = [record["graph"] for record in state["groups"]]
        if state["panel"] is not None:
            graphs.append(state["panel"]["graph"])
        _publish_exports(path, state, graphs, report)
        state["status"] = "complete"
        state.pop("last_error", None)
        _save_state(path, state)
    except Exception as error:
        # Re-read only committed journal state. In-memory entries past the last
        # verified project must not be promoted after a partial Origin write.
        if path.is_file():
            try:
                committed = json.loads(path.read_text(encoding="utf-8"))
                if committed.get("identity") == identity:
                    committed.update(status="stopped", last_error=str(error))
                    _save_state(path, committed)
            except (OSError, ValueError):
                # Preserve the original error when the journal itself is unavailable.
                pass
        raise
    finally:
        lock.unlink()
    return json.dumps({"status":"complete","journal":str(path),"project":str(out/"spectra.opju"),
                       "graphs":graphs,"exports":len(state["exports"]),"reopened_and_verified":True},
                      ensure_ascii=False)
