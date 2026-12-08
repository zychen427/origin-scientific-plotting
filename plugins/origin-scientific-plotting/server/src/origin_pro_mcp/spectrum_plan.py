"""Validate and compute mass-spectrum jobs before starting Origin."""
import bisect
from contextlib import ExitStack, closing
import csv
import math


import hashlib
import json
from pathlib import Path


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input(path, parent=None):
    item = Path(path)
    if parent is not None:
        item = parent / item
    item = item.resolve()
    if not item.is_file():
        raise FileNotFoundError(item)
    return item


FORMATS = {"png", "jpg", "tif", "bmp", "pdf", "eps", "emf"}


def options(value, allowed, required, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object.")
    unexpected = value.keys() - allowed
    missing = required - value.keys()
    if unexpected or missing:
        raise ValueError(f"{label}: unexpected {sorted(unexpected)}, missing {sorted(missing)}.")
    return value


def integer(value, name):
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def label(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable() or any(
            char in value for char in '";,\\%$'):
        raise ValueError("Use a nonempty spectrum label without quotes, commas, semicolons or backslashes.")
    return value.strip()


def pair_spec(obj, group=False):
    required = {"mz_col", "intensity_col", "label"} if group else {"mz_col", "intensity_col"}
    obj = options(obj, required | (set() if group else {"negative", "grid"}), required, "Column pair")
    cols = (integer(obj["mz_col"], "mz_col"), integer(obj["intensity_col"], "intensity_col"))
    if cols[0] == cols[1] or max(cols) > 16384:
        raise ValueError("Use two distinct columns within 1–16384.")
    return cols


def source_rows(job, source, max_col):
    start, end = job["start_row"], job.get("end_row")
    if source.suffix.lower() in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        if not isinstance(job.get("sheet"), str) or not job["sheet"]:
            raise ValueError("Excel input requires an explicit sheet name.")
        with ExitStack() as resources:
            values = resources.enter_context(closing(load_workbook(source, read_only=True, data_only=True)))[job["sheet"]]
            formula = resources.enter_context(closing(load_workbook(source, read_only=True, data_only=False)))[job["sheet"]]
            if max_col > (values.max_column or max_col):
                raise ValueError("A selected column is beyond the Excel worksheet dimensions.")
            if start > (values.max_row or start) or end is not None and end > (values.max_row or end):
                raise ValueError("The selected rows are beyond the Excel worksheet dimensions.")
            row_args = dict(min_row=start, max_row=end, max_col=max_col)
            for index, (row, expressions) in enumerate(zip(values.iter_rows(**row_args, values_only=True),
                                                           formula.iter_rows(**row_args), strict=True), start):
                missing_cache = {i for i, cell in enumerate(expressions) if cell.data_type == "f" and row[i] is None}
                yield index, row, missing_cache
    elif source.suffix.lower() in {".csv", ".tsv"}:
        if "sheet" in job:
            raise ValueError("The sheet option is only for Excel files.")
        delimiter = "\t" if source.suffix.lower() == ".tsv" else ","
        with source.open(encoding="utf-8-sig", newline="") as text:
            index = 0
            for index, row in enumerate(csv.reader(text, delimiter=delimiter), 1):
                if index >= start:
                    yield index, row, set()
                if index == end:
                    break
            if not index or index < (end or start):
                raise ValueError("The selected records are beyond the CSV/TSV file.")
    else:
        raise ValueError("Use .xlsx, .xlsm, .csv or .tsv input.")


def number(value, row, col):
    if isinstance(value, bool):
        raise ValueError(f"Boolean at row {row}, column {col}.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"Expected a number at row {row}, column {col}: {value!r}.") from None
    if not math.isfinite(result) or abs(result) >= 1e307:
        raise ValueError(f"Value is nonfinite or out of Origin range at row {row}, column {col}.")
    return result


def read_pairs(job, source, pairs):
    values = {pair: [] for pair in pairs}
    for row, cells, missing in source_rows(job, source, max(max(pair) for pair in pairs)):
        for pair in values:
            if any(col - 1 in missing for col in pair):
                raise ValueError(f"Missing Excel formula cache at row {row}, columns {pair}.")
            data = [cells[col - 1] if col <= len(cells) else None for col in pair]
            if all(value is None or isinstance(value, str) and not value.strip() for value in data):
                continue
            mz, intensity = (number(value, row, col) for value, col in zip(data, pair))
            if mz < 0:
                raise ValueError(f"Negative m/z at row {row}, column {pair[0]}.")
            values[pair].append((row, mz, intensity))
    for pair, points in values.items():
        if not points:
            raise ValueError(f"No numeric data in columns {pair}.")
    return values


def check_profile(points, name):
    if len(points) < 2 or any(right[0] != left[0] + 1 or right[1] <= left[1]
                              for left, right in zip(points, points[1:])):
        raise ValueError(f"{name} needs at least two contiguous rows with strictly increasing m/z.")


def _interpolate(points, masses, mz):
    index = bisect.bisect_left(masses, mz)
    upper = points[index]
    if upper[1] == mz:
        return upper[2]
    lower = points[index - 1]
    fraction = (mz - lower[1]) / (upper[1] - lower[1])
    return (1 - fraction) * lower[2] + fraction * upper[2]


def remove_background(points, reference, negative, grid="sample"):
    masses = [value[1] for value in reference]
    if grid == "union":
        sample_masses = [value[1] for value in points]
        lo = max(sample_masses[0], masses[0])
        hi = min(sample_masses[-1], masses[-1])
        rows = {point[1]: point for point in points if lo <= point[1] <= hi}
        for mz in masses:
            if lo <= mz <= hi and mz not in rows:
                rows[mz] = (0, mz, _interpolate(points, sample_masses, mz))
        overlap = [rows[mz] for mz in sorted(rows)]
    else:
        overlap = [point for point in points if masses[0] <= point[1] <= masses[-1]]
    if not overlap:
        raise ValueError("Sample and reference do not share sampled m/z values.")
    corrected = []
    for row, mz, original in overlap:
        net = original - _interpolate(reference, masses, mz)
        if not math.isfinite(net) or abs(net) >= 1e307:
            raise ValueError(f"Background correction overflow at m/z {mz}.")
        corrected.append((row, mz, max(net, 0.0) if negative == "zero" else net))
    return corrected


def plan(manifest, *, resume=False):
    manifest = _input(manifest)
    required = {"source", "start_row", "groups", "plot", "output_dir"}
    job = options(json.loads(manifest.read_text(encoding="utf-8-sig")), required | {"sheet", "end_row", "formats", "width", "normalization", "background", "template", "panel", "checkpoint_every"},
                  required, "Origin manifest")
    source = _input(job["source"], manifest.parent)
    out = (manifest.parent / job["output_dir"]).resolve()
    if resume and not out.is_dir():
        raise FileNotFoundError(f"No batch directory to resume: {out}")
    if not resume and out.exists():
        raise FileExistsError(f"Output directory already exists: {out}")
    template = _input(job["template"], manifest.parent) if "template" in job else None
    if template is not None and template.suffix.lower() not in {".otp", ".otpu"}:
        raise ValueError("The template must be an Origin .otp or .otpu.")
    checkpoint_every = integer(job.get("checkpoint_every", 1), "checkpoint_every")
    panel = job.get("panel")
    if panel is not None:
        allowed = {"rows", "columns", "share_x", "share_y"}
        panel = options(panel, allowed, {"rows", "columns"}, "Panel")
        rows, columns = integer(panel["rows"], "rows"), integer(panel["columns"], "columns")
        if rows > 25 or columns > 25 or any(type(panel.get(flag, False)) is not bool for flag in ("share_x","share_y")):
            raise ValueError("Panel dimensions must be <= 25 and share_x/share_y must be booleans.")
    integer(job["start_row"], "start_row")
    if "end_row" in job and integer(job["end_row"], "end_row") < job["start_row"]:
        raise ValueError("end_row precedes start_row.")
    if job["plot"] not in {"sticks", "line"}:
        raise ValueError("plot must be sticks or line.")
    normal = job.get("normalization", "none")
    if normal not in {"none", "max"}:
        raise ValueError("normalization must be none or max.")
    width = integer(job.get("width", 1600), "width")
    if width > 10000:
        raise ValueError("Width must be at most 10000 pixels.")
    formats = job.get("formats", ["png"])
    if (not isinstance(formats, list) or not formats or any(fmt not in FORMATS for fmt in formats)
            or len(set(formats)) != len(formats)):
        raise ValueError(f"Specify unique export formats selected from {sorted(FORMATS)}.")
    groups = job["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= 99:
        raise ValueError("Specify 1–99 sample groups.")
    if panel is not None and (not 2 <= len(groups) <= 25 or rows * columns < len(groups)):
        raise ValueError("A panel requires two to twenty-five spectra and enough cells.")
    pairs = [pair_spec(group, group=True) for group in groups]
    labels = [label(group["label"]) for group in groups]
    if len(set(pairs)) != len(pairs) or len({name.casefold() for name in labels}) != len(labels):
        raise ValueError("Sample labels and column pairs must be unique.")
    background = job.get("background")
    if background is not None:
        bg_pair = pair_spec(background)
        negative = background.get("negative")
        grid = background.get("grid", "sample")
        if grid not in {"sample", "union"}:
            raise ValueError("background.grid must be sample or union.")
        if grid == "union" and job["plot"] != "line":
            raise ValueError("The union grid interpolates the sample and requires profile data (plot: line).")
        if negative not in {"keep", "zero"} or bg_pair in pairs:
            raise ValueError("Specify background.negative as keep or zero and a distinct reference column pair.")
    else:
        bg_pair, negative, grid = None, None, "sample"

    fingerprint = file_digest(source)
    data = read_pairs(job, source, pairs + ([bg_pair] if bg_pair else []))
    if file_digest(source) != fingerprint:
        raise RuntimeError("The source changed during reading.")
    reference = data.get(bg_pair)
    if reference:
        check_profile(reference, "Background profile")
    entries = []
    summary = []
    for name, pair in zip(labels, pairs):
        raw = data[pair]
        if job["plot"] == "line":
            check_profile(raw, name)
        data_for_plot = remove_background(raw, reference, negative, grid) if reference else raw
        if job["plot"] == "line" and len(data_for_plot) < 2:
            raise ValueError(f"{name} has fewer than two points in the processed profile.")
        denominator = max(point[2] for point in data_for_plot) if normal == "max" else None
        if denominator is not None:
            if denominator <= 0:
                raise ValueError(f"{name} needs a positive maximum for normalization.")
            data_for_plot = [(row, mz, value / denominator) for row, mz, value in data_for_plot]
            if any(not math.isfinite(value) or abs(value) >= 1e307 for _, _, value in data_for_plot):
                raise ValueError(f"{name} normalization exceeds Origin's numeric range.")
        entries.append((name, raw, data_for_plot))
        summary.append({"label": name, "source_columns": pair, "source_points": len(raw),
                        "plotted_points": len(data_for_plot), "interpolated_sample_points": sum(row == 0 for row, _, _ in data_for_plot),
                        "normalization_denominator": denominator,
                        "intensity_min": min(row[2] for row in data_for_plot),
                        "intensity_max": max(row[2] for row in data_for_plot)})
    return {"job": job, "manifest": str(manifest), "source": str(source), "source_sha256": fingerprint, "background_grid": grid if reference else None,
            "formats": formats, "width": width, "groups": summary,
            "template": str(template) if template else None,
            "template_sha256": file_digest(template) if template else None,
            "checkpoint_every": checkpoint_every}, entries, reference, out
