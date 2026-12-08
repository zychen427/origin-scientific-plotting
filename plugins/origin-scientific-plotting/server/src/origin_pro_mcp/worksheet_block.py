"""Read worksheet ranges and columns with consistent row and missing-value semantics."""
from .missing import is_origin_missing
from .originpro_native import NativeOrigin


def _cell_value(value):
    return None if value == "" or is_origin_missing(value) else value


def _column_cells(sheet, index, first_row, last_row):
    # Origin's mixed format preserves both text and numeric values.
    raw = sheet.Columns.Item(index).GetData(9999, first_row, last_row)
    if not isinstance(raw, (list, tuple)):
        raise RuntimeError(f"Origin could not read worksheet column {index + 1}.")
    return [_cell_value(value) for value in raw]


def read_worksheet_block(origin, target, first_row, last_row, first_column, last_column,
                         *, allow_blank_tail=False):
    """Return columns for a zero-based inclusive rectangle; blank cells become None."""
    n_rows = last_row - first_row + 1
    n_columns = last_column - first_column + 1
    raw = origin.GetWorksheet(target, first_row, first_column, last_row, last_column)
    native = isinstance(origin, NativeOrigin)
    outer, inner = (n_columns, n_rows) if native else (n_rows, n_columns)
    if (isinstance(raw, (list, tuple)) and len(raw) == outer
            and all(isinstance(vector, (list, tuple)) and len(vector) == inner for vector in raw)):
        columns = raw if native else zip(*raw)
        return [[_cell_value(value) for value in column] for column in columns]
    if allow_blank_tail:
        # GetWorksheet can clip to populated rows or return an HRESULT for an
        # existing but completely blank range. Only pad after the independent
        # column API confirms the shortened or empty data.
        sheet = origin.FindWorksheet(target)
        if sheet is not None and last_row < sheet.Rows and last_column < sheet.Cols:
            columns = [_column_cells(sheet, index, first_row, last_row)
                       for index in range(first_column, last_column + 1)]
            if all(len(column) <= n_rows for column in columns):
                for column in columns:
                    column.extend([None] * (n_rows - len(column)))
                return columns
    raise RuntimeError(
        f"Origin returned an unexpected block for {target}, "
        f"rows {first_row + 1}–{last_row + 1}, columns {first_column + 1}–{last_column + 1}."
    )


def read_worksheet_column(origin, target, column):
    """Read one 1-based column in row order without transferring the rest of the sheet."""
    sheet = origin.FindWorksheet(target)
    if sheet is None:
        raise ValueError(f"Worksheet {target} was not found.")
    if not 1 <= column <= sheet.Cols:
        raise ValueError(f"Column {column} is outside worksheet {target}.")
    return _column_cells(sheet, column - 1, 0, -1)
