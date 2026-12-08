"""Process selected spectra through Origin's native X-Functions."""

import json
import math

from ..app import mcp
from ..labtalk_safe import labtalk_name, positive_column
from ..missing import is_origin_missing
from ..origin_connection import execute_labtalk
from ..originpro_backend import get_api


_OUTPUT_NAMES = ('背景扣除', '归一化')
_WORK_NAMES = ('BackgroundCorrected', 'NormalizedSpectra')


def _finite(value):
    return isinstance(value, (int, float)) and not is_origin_missing(value) and math.isfinite(value)


def _read_spectrum(sheet, x_col, y_col, label):
    if x_col == y_col or max(x_col, y_col) > sheet.cols:
        raise ValueError(f'{label}: specify two distinct columns within the source sheet.')
    x = sheet.to_list(x_col - 1)
    y = sheet.to_list(y_col - 1)
    if len(x) < 2 or len(x) != len(y) or any(not _finite(v) for col in (x, y) for v in col):
        raise ValueError(f'{label}: m/z and intensity must be equal-length finite columns with at least two points.')
    if any(left >= right for left, right in zip(x, x[1:])):
        raise ValueError(f'{label}: m/z must be strictly increasing with no duplicates.')
    return x[0], x[-1]


def _run_native(command, label):
    if not execute_labtalk(command):
        raise RuntimeError(f'{label}: Origin did not complete {command.split()[0]}.')


@mcp.tool()
def process_mass_spectra_background(book_name: str, sheet_name: str,
                                    background_mz_col: int, background_intensity_col: int,
                                    groups: list[dict]) -> str:
    """Subtract one reference spectrum, zero negative results, and normalize each sample in Origin.

    Select a source workbook and worksheet with ASCII short names. Specify one-based
    background columns and groups of {label, mz_col, intensity_col} from that sheet.
    Uses Origin's Subtract Reference Data (only overlapping m/z, native linear
    interpolation), numeric Replace (<0 to 0), and Normalize (Divided by Max).
    Adds exactly two worksheets, 背景扣除 and 归一化, with one X/Y pair per group.
    Preserves the source worksheet. Existing result sheets are never overwritten.
    Requires the originpro backend and positive maximum after subtraction for each group.
    Returns the output worksheet names, point counts, m/z bounds and maxima. Save the
    project separately. If Origin fails mid-operation, inspect the new sheets before retrying.
    """
    book_name = labtalk_name(book_name, 'book_name')
    sheet_name = labtalk_name(sheet_name, 'sheet_name')
    bg_x = positive_column(background_mz_col, 'background_mz_col')
    bg_y = positive_column(background_intensity_col, 'background_intensity_col')
    if not groups:
        raise ValueError('Provide at least one sample group.')

    api = get_api()
    book = api.find_book('w', book_name)
    source_range = f'[{book_name}]{sheet_name}'
    source = api.find_sheet('w', source_range)
    if book is None or source is None:
        raise ValueError(f'Origin worksheet {source_range} was not found.')
    names = {sheet.name.casefold() for sheet in book}
    for name in (*_OUTPUT_NAMES, *_WORK_NAMES):
        if name.casefold() in names:
            raise ValueError(f'Output worksheet {name!r} already exists in [{book_name}].')

    bg_min, bg_max = _read_spectrum(source, bg_x, bg_y, 'Background')
    selected = []
    labels = set()
    pairs = {(bg_x, bg_y)}
    for group in groups:
        if set(group) != {'label', 'mz_col', 'intensity_col'}:
            raise ValueError('Each group must supply label, mz_col and intensity_col.')
        label = group['label']
        if not isinstance(label, str) or not label.strip() or not label.isprintable():
            raise ValueError('Each group needs a nonempty printable label.')
        label = label.strip()
        x_col = positive_column(group['mz_col'], f'{label} mz_col')
        y_col = positive_column(group['intensity_col'], f'{label} intensity_col')
        if label.casefold() in labels or (x_col, y_col) in pairs:
            raise ValueError(f'{label}: duplicate label or column pair, including the background pair.')
        sample_min, sample_max = _read_spectrum(source, x_col, y_col, label)
        low, high = max(sample_min, bg_min), min(sample_max, bg_max)
        if low >= high:
            raise ValueError(f'{label}: sample and background have no overlapping m/z interval.')
        selected.append((label, x_col, y_col, low, high))
        labels.add(label.casefold())
        pairs.add((x_col, y_col))

    result = []
    try:
        corrected, normalized = (book.add_sheet(name) for name in _WORK_NAMES)
        for sheet, expected in zip((corrected, normalized), _WORK_NAMES):
            if sheet.name != expected:
                raise RuntimeError(f'Origin returned an unexpected worksheet name: {sheet.name!r}.')
            sheet.cols = 2 * len(selected)
            sheet.cols_axis('xy' * len(selected))

        corrected_range = f'[{book_name}]{corrected.name}'
        normalized_range = f'[{book_name}]{normalized.name}'
        for index, (label, source_x, source_y, low, high) in enumerate(selected):
            x_col, y_col = 2 * index + 1, 2 * index + 2
            output_pair = f'{corrected_range}!({x_col},{y_col})'
            _run_native(f'subtract_ref -r 0 iy1:={source_range}!({source_x},{source_y}) '
                        f'iy2:={source_range}!({bg_x},{bg_y}) common:=1 oy:={output_pair};', label)
            mz = corrected.to_list(x_col - 1)
            signed = corrected.to_list(y_col - 1)
            if (len(mz) < 2 or len(signed) != len(mz)
                    or any(not _finite(v) for col in (mz, signed) for v in col)
                    or any(left >= right for left, right in zip(mz, mz[1:]))
                    or mz[0] < low or mz[-1] > high):
                raise RuntimeError(f'{label}: invalid native subtraction output for the common m/z range.')

            _run_native(f'wreplace rng:={corrected_range}!col({y_col}) type:=num '
                        'find_value:=0 cond_value:=lt replace_value:=0 tolerance:=0;', label)
            clean = corrected.to_list(y_col - 1)
            if len(clean) != len(signed) or any(value != max(before, 0) for before, value in zip(signed, clean)):
                raise RuntimeError(f'{label}: Origin did not replace only the negative intensities.')
            peak = max(clean)
            if peak <= 0:
                raise RuntimeError(f'{label}: no positive intensity remains for normalization.')

            _run_native(f'normalize -r 0 iy:={output_pair} method:=max '
                        f'oy:={normalized_range}!({x_col},{y_col});', label)
            relative = normalized.to_list(y_col - 1)
            if (normalized.to_list(x_col - 1) != mz or len(relative) != len(clean)
                    or not math.isclose(max(relative), 1, rel_tol=1e-12)
                    or any(not _finite(value) or not math.isclose(value, net / peak, rel_tol=1e-12)
                           for net, value in zip(clean, relative))):
                raise RuntimeError(f'{label}: Origin normalization failed the m/z or intensity readback.')

            corrected.set_labels([f'{label} m/z', f'{label} 扣背景强度'], 'L', offset=x_col - 1)
            normalized.set_labels([f'{label} m/z', f'{label} 归一化强度'], 'L', offset=x_col - 1)
            corrected.set_labels(['公共 m/z 范围，Origin 线性插值',
                                  f'背景 {source_range} 第 {bg_x}、{bg_y} 列，负值归零'], 'C', offset=x_col - 1)
            normalized.set_labels(['沿用扣背景结果的 m/z', '本组扣背景强度除以本组最大值'], 'C', offset=x_col - 1)
            result.append({'label': label, 'points': len(mz), 'mz_min': mz[0], 'mz_max': mz[-1],
                           'negative_values_zeroed': sum(value < 0 for value in signed),
                           'corrected_max': peak, 'normalized_max': max(relative)})

        for sheet, name in zip((corrected, normalized), _OUTPUT_NAMES):
            sheet.name = name
            if sheet.name != name:
                raise RuntimeError(f'Origin did not retain the requested worksheet name {name!r}.')
        corrected.activate()
    except Exception as exc:
        raise RuntimeError(f'Spectral processing may have left partial result sheets. Inspect the same Origin session before retrying. {exc}') from exc

    return json.dumps({'status': 'ok', 'book': book_name, 'source_sheet': sheet_name,
                       'background_columns': [bg_x, bg_y], 'output_sheets': list(_OUTPUT_NAMES),
                       'groups': result}, ensure_ascii=False, allow_nan=False)
